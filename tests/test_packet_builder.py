"""Commit storage preserves manifest order and independently named streams."""
import hashlib, sys, unittest, copy
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import packet_builder as p
from crs_tools.formats import native_metadata as s


class PacketBuilderTests(unittest.TestCase):
    def test_direct_import_keeps_packet_and_checks_both_descriptors(self):
        import base64
        from tempfile import TemporaryDirectory
        from crs_tools.direct import package as direct_package

        oid = '11111111-1111-4111-8111-111111111111'
        cls = '22222222-2222-4222-8222-222222222222'
        version = '33333333-3333-4333-8333-333333333333'
        packet = s.SERIALIZER + b'fixture'
        descriptor = (f'<_super><id value="{oid}"/><classID value="{cls}"/></_super>'
                      f'<version><original value="{"a"*40}"/><local value="{"b"*40}"/></version>')
        xml = (f'<call xmlns="http://v8.1c.ru/8.2/crs" name="DevDepot_commitObjects"><params>'
               f'<clientVerID value="{version}"/>'
               f'<requested><value><first value="{oid}"/><second>{descriptor}</second></value></requested>'
               f'<changes><value><first value="{oid}"/><second><_super>{descriptor}</_super></second></value></changes>'
               f'<data>{base64.b64encode(packet).decode()}</data></params></call>')
        with TemporaryDirectory() as work:
            source, output = Path(work)/'request.xml', Path(work)/'packet.bin'
            request = dict(mode='import-packet', owners=[], input_file=str(source), packet_file=str(output))
            source.write_text(xml, encoding='utf-8-sig')
            result = direct_package.run(request)
            self.assertEqual((oid, cls, version), (result['object_id'], result['class_id'], result['repository_version']))
            self.assertEqual(output.read_bytes(), packet)
            source.write_text(xml.replace(cls, oid, 1), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'changes и requested'):
                direct_package.run(request)
            self.assertEqual(output.read_bytes(), packet)

    def test_direct_and_compiled_paths_share_object_profiles(self):
        from crs_tools.metadata import native_object_profiles
        from crs_tools.changes import direct_packet_graph
        from crs_tools.metadata import metadata_structure
        self.assertIs(native_object_profiles.profiles, metadata_structure.object_profiles)
        self.assertIs(direct_packet_graph.object_profiles, metadata_structure.object_profiles)
        self.assertIn('Catalog', direct_packet_graph.object_profiles())

    def test_requested_context_is_not_a_write_and_written_fields_must_match(self):
        from crs_tools.changes import commit_graph_check as check
        oid = '11111111-1111-4111-8111-111111111111'
        context = dict(id='22222222-2222-4222-8222-222222222222')
        target = dict(id=oid, class_id=oid, parent_id=context['id'], owner_id=s.ZERO,
                      name='Example', pos=3, original='a'*40, local='b'*40)
        packet = dict(descriptions=[target], requested=[context, dict(target)])
        self.assertEqual(check.request_index(packet), {oid: target, context['id']: context})
        for requested, reason in (
                ([context], 'Missing requested descriptor'),
                ([target, target], 'Invalid or duplicate requested descriptor'),
                ([dict(target, name='Changed')], 'Requested name differs'),
                ([dict(target, pos=4)], 'Requested pos differs')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                check.request_index(dict(packet, requested=requested))

    def test_descriptor_versions_preserve_crc_and_reject_a_different_snapshot(self):
        import uuid
        from test_repository_cache import docs
        value='22222222-2222-4222-8222-222222222222'
        m=docs('11111111-1111-4111-8111-111111111111',s.ZERO,version=value)[0]
        prefix=uuid.UUID(value).bytes_le.hex()
        with self.assertRaisesRegex(ValueError,'metadata shape'):
            p.descriptor_version(m[:9],7)
        self.assertEqual(p.descriptor_version(m,7).hex(),prefix+'00000000')
        self.assertEqual(p.descriptor_version(m,7,prefix+'11223344').hex(),prefix+'11223344')
        for bad in ('','0'*40,prefix+'1122',prefix+'112233gg',42):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'descriptor version differs'):p.descriptor_version(m,7,bad)

    def test_preserved_streams_validate_names_and_cached_versions(self):
        oid='11111111-1111-4111-8111-111111111111';version='22222222-2222-4222-8222-222222222222'
        m=[s.atom(0) for _ in range(17)];m[11]=[s.atom(1),s.atom(oid+'.0',True),s.atom(version)]
        docs=[m,[s.atom(0)],[s.atom(1),[s.atom(oid+'.0',True),s.atom(version),s.atom(1)]]]
        broken=copy.deepcopy(docs);broken[2][1][1]=s.atom(oid)
        with self.assertRaisesRegex(ValueError,'external context'):p.preserve_external_versions(broken,oid)
        broken=copy.deepcopy(docs);broken[0][11][1]=s.atom(version+'.0',True)
        with self.assertRaisesRegex(ValueError,'external object map'):p.preserve_external_versions(broken,oid)
        broken=copy.deepcopy(docs);broken[0][11][0]=s.atom(2)
        with self.assertRaisesRegex(ValueError,'external object map'):p.preserve_external_versions(broken,oid)

    def graph(self):return [[s.atom(0)] for _ in range(15)]

    def test_multiple_objects_and_streams_share_physical_records(self):
        body=s.compress(b'same body');first='11111111-1111-4111-8111-111111111111';second='22222222-2222-4222-8222-222222222222'
        entries=[p.ObjectRecord(second,b'meta2',body,((second+'.0',body),(second+'.1',b'other'))),p.ObjectRecord(first,b'meta1',body)]
        payload=p.assemble(self.graph(),entries)
        self.assertEqual(payload[:18],s.SERIALIZER)
        transport=s.inflate(payload[18:]);_,pos=s.read_record(transport,0)
        self.assertEqual(transport[pos:pos+4],bytes(4))
        storage,end=s.read_record(transport,pos+4);self.assertEqual(end,len(transport));s.validate_storage(storage)
        # Extract all physical records and find the manifest by its own SHA1.
        records={};pos=12
        import struct
        count=struct.unpack_from('<I',storage,8)[0]
        for _ in range(count):
            record,pos=s.read_record(storage,pos);records[hashlib.sha1(record).digest()]=record
        manifest=s.Parser(records[storage[-56:-36]].decode('utf-8-sig')).documents()[0]
        self.assertEqual([s.val(v) for v in manifest[:3]],['0','2',second])
        self.assertEqual(s.val(manifest[5]),'2')
        self.assertEqual(s.val(manifest[6]),second+'.0');self.assertEqual(s.val(manifest[8]),second+'.1')
        self.assertEqual(s.val(manifest[10]),first)
        self.assertEqual(s.val(manifest[4]),s.val(manifest[7]))
        self.assertEqual(count,5)  # Two metadata records, two payloads, manifest.

    def test_invalid_object_or_stream_sets(self):
        oid='11111111-1111-4111-8111-111111111111';obj=p.ObjectRecord(oid,b'meta',b'body')
        for entries in ([],[obj,obj],[p.ObjectRecord(oid,b'meta',b'body',(('x',b'a'),('x',b'b')))]):
            with self.subTest(entries=entries),self.assertRaises(ValueError):p.assemble(self.graph(),entries)
        with self.assertRaises(ValueError):p.assemble(self.graph()[:-1],[obj])


if __name__=='__main__':unittest.main()
