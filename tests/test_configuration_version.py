"""Commit history uses the actual root Version, including an intentional empty value."""
import base64
import copy
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid
import zlib
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import configuration_version as version
from crs_tools.changes import commit_inspection
from crs_tools.direct import commit as direct_commit
from crs_tools.formats import native_metadata as s
from crs_tools.changes import packet_builder
from test_configuration_root import OID,OTHER,body,frame
from test_repository_cache import snapshot


def root_body(code):return s.text_bytes(body(version=code))


def extension_root_documents(object_id=OID, *, count=9, legacy_envelope=True):
    documents=body(version='1')
    root=documents[0]
    root[1]=[s.atom(object_id)]
    props=root[3][1][1]
    if legacy_envelope:
        props[:]=props[:61]
        props[0]=s.atom(68)
    common=props[1][1]
    common[2]=s.atom('RegisteredExtension',True)
    registrations=[item for i in range(count) for item in (s.atom(uuid.UUID(int=i+1)),s.atom(2+i%2))]
    common[5:]=[s.atom(1),s.atom(count),*registrations,s.atom(s.ZERO),s.atom(0)]
    return documents


def root_packet(code):
    context,_=frame();docs=copy.deepcopy(context.docs);docs[0][0]=s.atom(6)
    return packet_builder.assemble([[s.atom(0)] for _ in range(15)],
                                  [packet_builder.ObjectRecord(OID,s.text_bytes(docs),s.compress(root_body(code)))])


class ConfigurationVersionTests(unittest.TestCase):
    def request(self,code='',mode='snapshot'):
        context,_=frame()
        data=snapshot(OID,context.docs,root_body(code)) if mode=='snapshot' else base64.b64encode(root_packet(code)).decode()
        value=uuid.UUID(OTHER).bytes_le.hex()+'00000000'
        return dict(mode=mode,object_id=OID,data=data,platform='8.5.1.1529',original=value,local=value)

    def test_current_root_and_changed_root_both_supply_exact_version(self):
        for mode in ('snapshot','packet'):
            for code in ('2.5.22.149/3.2.45.12','','2.0 & "тест"'):
                for platform in ('8.3.27.1936','8.5.1.1529'):
                    with self.subTest(mode=mode,code=code,platform=platform):
                        self.assertEqual(version.read(dict(self.request(code,mode),platform=platform))['version_code'],code)

    def test_onescript_entry_point_matches_package_for_snapshot_and_packet(self):
        script = Path(__file__).resolve().parents[1] / 'tools' / 'crs_onescript.py'
        with TemporaryDirectory() as tmp:
            source, result = Path(tmp) / 'request.json', Path(tmp) / 'result.json'
            for mode in ('snapshot', 'packet'):
                with self.subTest(mode=mode):
                    request = self.request('2.0 Тест', mode)
                    source.write_text(json.dumps(request), encoding='utf-8-sig')
                    subprocess.run([sys.executable, '-E', '-s', '-B', str(script), 'configuration_version', str(source), str(result)],
                                   cwd=tmp, check=True)
                    self.assertEqual(json.loads(result.read_text(encoding='utf-8')),
                                     dict(ok=True, **version.read(request)))

    def test_foreign_or_corrupt_source_is_rejected(self):
        for field,value in [('object_id',OTHER),('local','f'*40),('original','f'*40),('data','invalid')]:
            with self.subTest(field=field),self.assertRaises((ValueError,KeyError)):
                version.read(dict(self.request(),**{field:value}))
        for mode in ('snapshot','packet'):
            request=self.request('1.0',mode);request['data']=request['data'][:-5]
            with self.assertRaises(ValueError):version.read(request)

    def test_outer_storage_uses_storage_budget_not_single_record_budget(self):
        context,_=frame();docs=context.docs;docs[0][0]=s.atom(6)
        blob=s.compress(os.urandom(1024*1024))
        packet=packet_builder.assemble([[s.atom(0)] for _ in range(15)],
            [packet_builder.ObjectRecord(OID,s.text_bytes(docs),s.compress(root_body('large')),
                tuple((OID+'.'+str(i),blob) for i in range(17)))])
        request=self.request(mode='packet');request['data']=base64.b64encode(packet).decode()
        self.assertEqual(version.read(request)['version_code'],'large')

    def test_file_backed_reader_reads_only_the_requested_root(self):
        context,_=frame();docs=context.docs;docs[0][0]=s.atom(6)
        externals = tuple((OID+'.'+str(i), os.urandom(96*1024)) for i in range(3))
        with TemporaryDirectory() as work:
            path = Path(work) / 'packet.bin'
            for code in ('2.0 & "тест"', ''):
                packet = packet_builder.assemble([[s.atom(0)] for _ in range(15)], [
                    packet_builder.ObjectRecord(OID,s.text_bytes(docs),s.compress(root_body(code)),externals),
                ])
                path.write_bytes(packet)
                with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('whole-file read')), mock.patch.object(version, 'BLOCK_SIZE', 32768):
                    self.assertEqual(version.from_packet_file(path,OID,'8.5.1.1529',work),code)
                    with self.assertRaisesRegex(ValueError, 'root is absent'):
                        version.from_packet_file(path,OTHER,'8.5.1.1529',work)
                self.assertEqual(list(Path(work).iterdir()),[path])

    def test_file_backed_reader_validates_compression_framing_and_storage(self):
        packet = root_packet('version')
        raw = zlib.decompress(packet[len(s.SERIALIZER):], -15)
        graph_size, = struct.unpack_from('<Q', raw)
        separator = graph_size + 8
        storage_size, = struct.unpack_from('<Q', raw, separator + 4)
        invalid_storage = bytearray(raw)
        invalid_storage[separator+12+18] ^= 0x01
        invalid_storage_size = raw[:separator+4] + struct.pack('<Q',storage_size+1) + raw[separator+12:]
        failures = (
            (packet[:-1], 'Truncated'),
            (packet+b'extra', 'Trailing compressed'),
            (s.SERIALIZER+s.compress(raw+b'extra'), 'Trailing commit packet'),
            (s.SERIALIZER+s.compress(raw[:separator]+b'fail'+raw[separator+4:]), 'separator'),
            (s.SERIALIZER+s.compress(invalid_storage), 'checksum mismatch'),
            (s.SERIALIZER+s.compress(invalid_storage_size), 'Truncated commit packet'),
        )
        with TemporaryDirectory() as work:
            path = Path(work) / 'packet.bin'
            for malformed, error in failures:
                path.write_bytes(malformed)
                with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                    version.from_packet_file(path,OID,'8.5.1.1529',work)
                self.assertEqual(list(Path(work).iterdir()),[path])

    def test_file_backed_reader_respects_explicit_limits_and_disk_space(self):
        packet = root_packet('version')
        with TemporaryDirectory() as work:
            path = Path(work) / 'packet.bin'
            path.write_bytes(packet)
            with version.limits.scope({'packet_bytes':len(packet)}):
                self.assertEqual(version.from_packet_file(path,OID,'8.5.1.1529',work),'version')
            for policy, error in (({'packet_bytes':len(packet)-1}, 'Oversized commit packet'),
                                  ({'storage_bytes':128}, 'Invalid commit storage size')):
                with self.subTest(policy=policy), version.limits.scope(policy), self.assertRaisesRegex(ValueError,error):
                    version.from_packet_file(path,OID,'8.5.1.1529',work)
            with mock.patch.object(version.limits.OutputSpace, 'require', side_effect=ValueError('disk full')):
                with self.assertRaisesRegex(ValueError, 'disk full'):
                    version.from_packet_file(path,OID,'8.5.1.1529',work)
            self.assertEqual(list(Path(work).iterdir()),[path])

    def test_both_commit_paths_resolve_changed_root_from_the_packet_file(self):
        root = dict(id=OID,class_id=version.metadata_identifiers.class_id('Configuration'))
        with TemporaryDirectory() as work:
            path = Path(work) / 'packet.bin'
            path.write_bytes(root_packet('Target version'))
            repository = SimpleNamespace(session=SimpleNamespace(platform='8.5.1.1529'),work=work)
            direct = dict(code_resolved=False,changes=[root])
            approved = dict(packet=dict(descriptions=[root]))
            with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('whole-file read')):
                self.assertEqual(direct_commit.version_code(repository,direct,path),'Target version')
                self.assertEqual(commit_inspection._configuration_version(repository,approved,{},None,work),'Target version')

    def test_retained_8327_root_uses_verified_prefix_and_leaves_tail_opaque(self):
        documents=body(version='2.5.22.149/3.2.45.12');props=documents[0][3][1][1]
        props[:]=props[:61];props[0]=s.atom(68)
        documents[0][3][1].append([s.atom(0)])
        self.assertEqual(version.from_body(s.text_bytes(documents),OID,'8.3.27.1936'),'2.5.22.149/3.2.45.12')
        props[15]=s.atom(123)
        with self.assertRaisesRegex(ValueError,'not a string'):version.from_body(s.text_bytes(documents),OID,'8.3.27.1936')

    def test_retained_main_67_checks_identity_and_separates_extension_registration(self):
        platform='8.3.25.1445'
        documents=body(children=(OTHER,),version='11.5')
        props=documents[0][3][1][1]
        props[:]=props[:60]
        props[0]=s.atom(67)
        props[1][1][2]=s.atom('Config',True)
        catalog=version.metadata_identifiers.class_id('Catalog')
        reader=version.reader
        self.assertEqual(reader.stored_collections(documents,OID,platform)[catalog],[OTHER])
        self.assertEqual(version.from_body(s.text_bytes(documents),OID,platform),'11.5')
        with self.assertRaisesRegex(ValueError,'UUID mismatch'):
            reader.stored_collections(documents,OTHER,platform)
        with self.assertRaisesRegex(ValueError,'Unsupported Configuration property layout'):
            reader.configuration_properties(documents,platform)
        props[1][1][5:]=[s.atom(1),s.atom(0),s.atom(s.ZERO),s.atom(0)]
        with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
            reader.stored_collections(documents,OID,platform)
        self.assertEqual(reader.configuration_version(documents,OID,platform),'11.5')

    def test_retained_extension_root_supplies_version_from_verified_layout(self):
        documents=body(version='4.1.0.8')
        props=documents[0][3][1][1]
        props[:]=props[:60]
        props[0]=s.atom(67)
        common=props[1][1]
        common.extend(s.atom(0) for _ in range(31-len(common)))
        self.assertEqual(version.from_body(s.text_bytes(documents),OID,'8.3.27.1936'),'4.1.0.8')
        common.pop()
        with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
            version.from_body(s.text_bytes(documents),OID,'8.3.27.1936')

    def test_registered_extension_uses_count_and_verified_identity(self):
        for count, legacy in ((9,True),(5,False),(11,True)):
            with self.subTest(count=count,legacy=legacy):
                documents=extension_root_documents(count=count,legacy_envelope=legacy)
                self.assertEqual(version.from_body(s.text_bytes(documents),OID,'8.3.27.1936'),'1')
        documents=extension_root_documents()
        with self.assertRaisesRegex(ValueError,'Configuration root UUID mismatch'):
            version.from_body(s.text_bytes(documents),OTHER,'8.3.27.1936')
        with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
            version.reader.retained_properties(documents,OID)
        for index,value in ((0,4),(1,[s.atom(1),s.atom(0),s.atom(s.ZERO)]),(2,0),(6,8),
                            (7,'not-a-uuid'),(8,'flag'),(-2,OTHER),(-1,1)):
            with self.subTest(index=index):
                invalid=copy.deepcopy(documents)
                invalid[0][3][1][1][1][1][index]=value if isinstance(value,list) else s.atom(value)
                with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
                    version.from_body(s.text_bytes(invalid),OID,'8.3.27.1936')
        documents[0][3][1][1][15]=s.atom(1)
        with self.assertRaisesRegex(ValueError,'Configuration Version is not a string'):
            version.from_body(s.text_bytes(documents),OID,'8.3.27.1936')

    def test_old_registered_extension_root_requires_exact_layout_and_designer_for_split_modes(self):
        from crs_tools.changes import extension_image
        platform='8.3.25.1445'
        for marker,length,count in ((62,55,3),(63,56,7)):
            with self.subTest(marker=marker):
                docs=extension_root_documents(count=count)
                props=docs[0][3][1][1]
                props[:]=props[:length]
                props[0]=s.atom(marker)
                props[26]=props[43]=s.atom(80312)
                self.assertIsNone(version.reader.retained_properties(docs,OID))
                read=extension_image.root_storage_format
                self.assertEqual(read(docs,OID,platform),80312)
                props[26]=s.atom(80310)
                with self.assertRaisesRegex(ValueError,'compatibility fields disagree'):
                    read(docs,OID,platform)
                self.assertEqual(read(docs,OID,platform,designer_export=True),80312)
                with self.assertRaisesRegex(ValueError,'UUID mismatch'):
                    read(docs,OTHER,platform,designer_export=True)
                props[1][1][6]=s.atom(count+1)
                with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
                    read(docs,OID,platform,designer_export=True)
                props.pop()
                with self.assertRaisesRegex(ValueError,'Unsupported Configuration property layout'):
                    read(docs,OID,platform,designer_export=True)

    def test_retained_67_extension_uses_registration_count(self):
        for count in (6,11):
            documents=extension_root_documents(count=count,legacy_envelope=True)
            props=documents[0][3][1][1]
            props[:]=props[:60]
            props[0]=s.atom(67)
            self.assertEqual(version.from_body(s.text_bytes(documents),OID,'8.3.27.1936'),'1')
            props[1][1][6]=s.atom(count+1)
            with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
                version.from_body(s.text_bytes(documents),OID,'8.3.27.1936')

    def test_short_registered_extension_checks_the_count_and_terminator(self):
        for legacy, platform in ((True,'8.3.27.1936'),(False,'8.5.1.1529')):
            with self.subTest(platform=platform):
                documents=extension_root_documents(count=0,legacy_envelope=legacy)
                self.assertEqual(version.from_body(s.text_bytes(documents),OID,platform),'1')
                for index,value in ((6,9),(-2,OTHER),(-1,1)):
                    with self.subTest(index=index):
                        invalid=copy.deepcopy(documents)
                        invalid[0][3][1][1][1][1][index]=s.atom(value)
                        with self.assertRaisesRegex(ValueError,'Configuration identity|common properties layout'):
                            version.from_body(s.text_bytes(invalid),OID,platform)


if __name__=='__main__':unittest.main()
