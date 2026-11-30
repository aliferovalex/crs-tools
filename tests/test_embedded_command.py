"""Native ibcmd-rs 0.4.1 fixture: new inline command survives the CRS packet."""
import base64
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/Сериализация'))
import compiled_graph
import compiled_image
import compiled_metadata
import configuration_commit
import configuration_export as export
import export_coverage
import external_data
import ibcmd_backend
import native_metadata as s
import packet_builder as packets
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
        packet=packets.assemble(configuration_commit.final_graph(self.objects,kept,[self.owner],set()),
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

    def test_bootstrap_retention_keeps_the_new_command_stream_of_changed_owner(self):
        baseline_files=export.inventory(self.source)[1];target_files=export.inventory(self.target)[1]
        kept=ibcmd_backend.retain_unchanged_objects(self.before,self.after,self.source_records,self.target_records,self.objects,
                                                   baseline_files,target_files,target_index=self.index)
        self.assertEqual(kept[self.stream],self.after[self.stream])
        self.assertEqual(kept[self.owner],self.after[self.owner])
