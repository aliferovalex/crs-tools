"""Native ibcmd-rs 0.4.1 fixture: new inline command survives the CRS packet."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import uuid
import zlib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_image
from crs_tools.changes import compiled_metadata
from crs_tools.exports import configuration_export as export
from crs_tools.exports import export_coverage
from crs_tools.changes import extension_resource_relations
from crs_tools.repository import external_data
from crs_tools.build import ibcmd_backend
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as s
from crs_tools.changes import packet_builder as packets
from crs_tools.repository import repository_metadata
from test_repository_cache import context,snapshot


def source_metadata(index,image,versions=None):
    """Synthetic repository versions over independently verified native bodies."""
    objects={}
    for oid in index.inventory:
        facts=index.facts(oid);a=s.atom
        def version_for(name):return str(uuid.UUID(bytes_le=bytes.fromhex(versions[name])[:16])) if versions is not None else str(uuid.uuid4())
        version=version_for(oid)
        m=[a(5),a(oid),a(facts.class_id),a(facts.parent_id),a(s.ZERO),a(1),a(1),a(version),a(version),a(facts.name,True),a(0),
           [a(0)],[a(0)],[a(len(facts.features))]+[a(v) for v in facts.features],[a(0)],a('descriptor',True),a(0)]
        if facts.parent_id!=s.ZERO:m[14]=[a(1),a(facts.parent_id),a(1)]
        m[12]=[a(len(facts.children))]+[[a(cls),a(len(children))]+[a(v) for v in children] for cls,children in facts.children.items()]
        owned={oid,*facts.features};names=sorted(name for name in image if '.' in name and name.split('.',1)[0] in owned)
        m[11]=[a(len(names))]+[v for name in names for v in (a(name,True),a(version_for(name)))]
        objects[oid]=[m,[a(0)],[a(0)]]
    return objects


class EmbeddedCommandTests(unittest.TestCase):
    def setUp(self):
        self.case=json.loads((ROOT/'tests/fixtures/compiled_embedded_command.json').read_text(encoding='utf-8'))
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.source=ROOT/'tests/fixtures/ibcmd_document/baseline';self.target=Path(self.temporary.name)/'target'
        shutil.copytree(self.source,self.target)
        (self.target/'Catalogs/CRSAPI_TestCatalog.xml').write_bytes(self.case['catalog_xml'].encode('utf-8-sig'))
        module=self.target/'Catalogs/CRSAPI_TestCatalog/Commands/CRSAPI_EmbeddedCommand/Ext/CommandModule.bsl'
        module.parent.mkdir(parents=True);module.write_bytes(self.case['module_text'].encode('utf-8-sig'))
        self.before={k:base64.b64decode(v) for k,v in self.case['source_image'].items()}
        self.after=dict(self.before,**{k:base64.b64decode(v) for k,v in self.case['changed_records'].items()})
        self.owner=self.case['owner_id'];self.command=self.case['command_id'];self.stream=self.command+'.2'
        self.source_records=export.inventory(self.source)[2];self.target_records=export.inventory(self.target)[2]
        self.old_index=compiled_graph.TypeIndex(self.source_records,self.before)
        self.index=compiled_graph.TypeIndex(self.target_records,self.after)
        self.objects=source_metadata(self.old_index,self.before)

    def delta(self,index=None):
        return compiled_image.Delta(self.before,self.after,self.source_records,self.target_records,self.objects,
                                    target_index=self.index if index is None else index)

    def test_real_new_command_body_and_module_reach_one_packet_with_verified_owner(self):
        with self.assertRaisesRegex(ValueError,'Unclassified'):
            compiled_image.Delta(self.before,self.after,self.source_records,self.target_records,self.objects)
        delta=self.delta()
        self.assertEqual(set(delta.objects),{self.owner})
        self.assertEqual(delta.objects[self.owner].added_streams,(self.stream,))
        original=uuid.UUID(s.val(self.objects[self.owner][0][7])).bytes_le+bytes(4)
        owned={self.owner,*self.old_index.facts(self.owner).features}
        streams={name:raw for name,raw in self.before.items() if '.' in name and name.split('.',1)[0] in owned}
        request=dict(context=context(self.objects),snapshots={self.owner:snapshot(self.owner,self.objects[self.owner],self.before[self.owner],streams)},
                     originals={self.owner:original.hex()},platform=self.case['platform'],_source_types=self.old_index,_compiled_types=self.index)
        change=dict(object_id=self.owner,kind='Catalog',object_xml=self.target_records[self.owner]['xml'])
        entry=compiled_metadata.content(request,change,self.objects,self.before,self.after)
        self.assertIn(self.command,{s.val(v) for v in entry.docs[0][13][1:]})
        packets.commit_metadata(entry.docs[0],original,packets.content_version(entry.body))
        kept=dict(self.objects);kept[self.owner]=entry.docs
        packet=packets.assemble(packets.final_graph(self.objects,kept,[self.owner],set()),
                                [packets.ObjectRecord(self.owner,s.text_bytes(entry.docs),s.compress(entry.body),entry.streams)])
        envelope=s.inflate(packet[len(s.SERIALIZER):]);_,position=s.read_record(envelope,0)
        storage,end=s.read_record(envelope,position+4);self.assertEqual(end,len(envelope))
        payloads,manifest=external_data.records(storage)
        self.assertEqual(s.val(manifest[2]),self.owner)
        self.assertEqual(s.inflate(payloads[s.val(manifest[4])]),self.after[self.owner])
        decoded={s.val(manifest[i]):s.inflate(payloads[s.val(manifest[i+1])]) for i in range(6,len(manifest),2)}
        self.assertEqual(decoded[self.stream],self.after[self.stream])
        self.assertEqual(export_coverage._module(decoded[self.stream]).replace('\r\n','\n'),self.case['module_text'])

    def test_new_stream_is_not_admitted_when_native_command_identity_is_missing(self):
        self.after[self.owner]=self.after[self.owner].replace(self.command.encode(),b'77777777-7777-4777-8777-777777777777')
        with self.assertRaisesRegex(ValueError,'absent from compiled CF'):
            self.delta()

    def test_revision6_uses_the_standalone_profile_only_for_verified_command_features(self):
        from test_module_commit import long_module_text, native_module

        saved = source_metadata(self.index, self.after)[self.owner]
        header = saved[0]
        old_names = [s.val(key) for key in header[11][1::2]]
        old_versions = {name: hashlib.sha1(s.compress(self.after[name])).hexdigest() for name in old_names}
        header[0] = s.atom(6)
        header[11] = [s.atom(len(old_versions))]
        for name, version in old_versions.items():
            header[11].extend((s.atom(name, True), s.atom(base64.b64encode(bytes.fromhex(version)).decode())))
        unrelated_id = '75ab5381-aa50-44de-898b-e1867b266602'
        features = header[13][1:]
        header[13] = [s.atom(len(features)+1), *features, s.atom(unrelated_id)]
        unrelated = unrelated_id+'.2'
        module = native_module(long_module_text())
        encoder = zlib.compressobj(6, zlib.DEFLATED, -15, 9)
        standalone = encoder.compress(module)+encoder.flush()
        default = s.compress(module)
        self.assertNotEqual(standalone, default)

        # A supplied packed resource outside the command collection keeps its bytes.
        supplied = {self.stream: default, unrelated: s.compress(module, mem_level=5)}
        result = native_content.compiled_stream_updates(
            copy.deepcopy(saved), saved, self.after[self.owner], self.owner, dict.fromkeys(supplied, module),
            packed_updates=supplied, platform='8.3.27.2342')
        expected = {self.stream: standalone, unrelated: supplied[unrelated]}
        self.assertEqual(dict(result.streams), expected)
        versions = old_versions | {name: hashlib.sha1(data).hexdigest() for name, data in expected.items()}
        self.assertEqual(repository_metadata.stream_versions(result.docs[0]), versions)
        self.assertEqual({row['name']: row['version'] for row in result.externals}, versions)
        self.assertEqual(result.body, self.after[self.owner])

    def test_extension_interface_links_native_inline_command_to_its_owner(self):
        interface=json.loads((ROOT/'tests/fixtures/native_command_interface.json').read_text(encoding='utf-8'))
        original=base64.b64decode(interface['native'])
        raw=original.replace(interface['command_id'].encode(),self.command.encode())
        self.assertEqual(extension_resource_relations.command_interface_owners(self.index,raw),{self.owner})
        with self.assertRaisesRegex(ValueError,'Unresolved extension command selector'):
            extension_resource_relations.command_interface_owners(self.index,original)

    def test_bootstrap_retention_keeps_the_new_command_stream_of_changed_owner(self):
        baseline_files=export.inventory(self.source)[1];target_files=export.inventory(self.target)[1]
        kept=ibcmd_backend.retain_unchanged_objects(self.before,self.after,self.source_records,self.target_records,self.objects,
                                                   baseline_files,target_files,target_index=self.index)
        self.assertEqual(kept[self.stream],self.after[self.stream])
        self.assertEqual(kept[self.owner],self.after[self.owner])
