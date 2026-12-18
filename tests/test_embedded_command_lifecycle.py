"""Native-backed whole-owner changes preserve other embedded command streams."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest import mock

from test_embedded_command import ROOT,source_metadata
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_image
from crs_tools.changes import compiled_metadata
from crs_tools.build import configuration_commit
from crs_tools.exports import configuration_export as export
from crs_tools.repository import external_data
from crs_tools.exports import export_snapshot
from crs_tools.build import ibcmd_backend
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as s
from crs_tools.changes import packet_builder as packets
from crs_tools.changes import serialization_context
from test_repository_cache import context,snapshot,joined_snapshots


def decode(values):return {name:base64.b64decode(raw) if raw is not None else None for name,raw in values.items()}
def update(values,changes):
    result=dict(values)
    for name,raw in changes.items():
        if raw is None:result.pop(name,None)
        else:result[name]=raw
    return result


class EmbeddedCommandLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.case=json.loads((ROOT/'tests/fixtures/embedded_command_lifecycle.json').read_text(encoding='utf-8'))
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name)
        self.owner=self.case['owner_id'];self.command=self.case['command_id'];self.neighbor=self.case['neighbor_id']

    def stage(self,name):
        image=decode(self.case['image']);files=decode(self.case['files'])
        for phase in self.case['phases']:
            after=update(image,decode(phase['records']));target=update(files,decode(phase['files']))
            if phase['name']==name:return image,after,files,target
            image,files=after,target
        raise AssertionError('Unknown fixture phase')

    def directories(self,files,target):
        for name,values in [('before',files),('after',target)]:
            directory=self.work/name;directory.mkdir()
            for relative,raw in values.items():
                path=directory/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        return self.work/'before',self.work/'after'

    def content(self,phase):
        before,after,files,target=self.stage(phase);source,directory=self.directories(files,target)
        records=export.inventory(source)[2];target_records=export.inventory(directory)[2]
        old=compiled_graph.TypeIndex(records,before);new=compiled_graph.TypeIndex(target_records,after)
        objects=source_metadata(old,before)
        delta=compiled_image.Delta(before,after,records,target_records,objects,target_index=new)
        self.assertEqual(set(delta.objects),{self.owner})
        owned={self.owner,*old.facts(self.owner).features}
        streams={name:raw for name,raw in before.items() if '.' in name and name.split('.',1)[0] in owned}
        original=uuid.UUID(s.val(objects[self.owner][0][7])).bytes_le+bytes(4)
        request=dict(context=context(objects),snapshots={self.owner:snapshot(self.owner,objects[self.owner],before[self.owner],streams)},
                     originals={self.owner:original.hex()},platform='8.5.1.1529',_source_types=old,_compiled_types=new)
        change=dict(object_id=self.owner,kind='Catalog',object_xml=target_records[self.owner]['xml'])
        entry=compiled_metadata.content(request,change,objects,before,after)
        source_versions=serialization_context.external_versions(objects[self.owner][0][11])
        refs=entry.docs[0][11]
        target_versions={s.val(refs[i]):str(uuid.UUID(bytes_le=base64.b64decode(s.val(refs[i+1]))[:16])) for i in range(1,len(refs),2)}
        self.assertEqual(target_versions[self.neighbor+'.2'],source_versions[self.neighbor+'.2'])
        self.assertEqual(before[self.neighbor+'.2'],after[self.neighbor+'.2'])
        self.assertEqual(entry.body,after[self.owner])
        self.assertEqual({s.val(v) for v in entry.docs[0][13][1:]},set(new.facts(self.owner).features))
        return delta.objects[self.owner],entry,before,after,objects,original

    def test_module_only_change_writes_one_stream_and_preserves_neighbor_version(self):
        delta,entry,before,after,_,_=self.content('changed')
        self.assertFalse(delta.body_changed)
        self.assertEqual(delta.changed_streams,(self.command+'.2',))
        self.assertEqual([name for name,_ in entry.streams],[self.command+'.2'])
        self.assertEqual([v['name'] for v in entry.externals if v['action']==1],[self.command+'.2'])

    def test_deletion_removes_feature_and_stream_without_resending_neighbor(self):
        delta,entry,_,_,objects,original=self.content('deleted')
        self.assertTrue(delta.body_changed)
        self.assertEqual(delta.removed_streams,(self.command+'.2',))
        self.assertNotIn(self.command,{s.val(v) for v in entry.docs[0][13][1:]})
        self.assertEqual([v['name'] for v in entry.externals],[self.neighbor+'.2'])
        self.assertEqual(entry.streams,[])
        packets.commit_metadata(entry.docs[0],original,packets.content_version(entry.body))
        kept=dict(objects);kept[self.owner]=entry.docs
        packet=packets.assemble(packets.final_graph(objects,kept,[self.owner],set()),
                                [packets.ObjectRecord(self.owner,s.text_bytes(entry.docs),s.compress(entry.body),entry.streams)])
        envelope=s.inflate(packet[len(s.SERIALIZER):]);_,position=s.read_record(envelope,0)
        storage,_=s.read_record(envelope,position+4);payloads,manifest=external_data.records(storage)
        self.assertEqual(s.val(manifest[5]),'0')
        self.assertEqual(s.inflate(payloads[s.val(manifest[4])]),entry.body)

    def test_renaming_preserves_feature_uuid_and_native_module_without_resending_it(self):
        delta,entry,before,after,_,_=self.content('renamed')
        self.assertTrue(delta.body_changed);self.assertEqual(delta.changed_streams,())
        self.assertEqual(entry.streams,[])
        self.assertEqual({s.val(v) for v in entry.docs[0][13][1:]},{self.neighbor})
        self.assertIn(b'CRSAPI_RenamedCommand',entry.body)

    def compile_literal_deletion(self,unquoted=False,uppercase=False):
        before,_,files,_=self.stage('deleted')
        phase=self.case['literal_deletion']
        after=update(before,decode(phase['records']));target=update(files,decode(phase['files']))
        if unquoted:
            quoted=('"'+self.command+'"').encode()
            self.assertIn(quoted,after[self.owner])
            value=self.command.upper() if uppercase else self.command
            after[self.owner]=after[self.owner].replace(quoted,value.encode(),1)
        source,directory=self.directories(files,target)
        records=export.inventory(source)[2];wanted=export.inventory(directory)[2]
        index=compiled_graph.TypeIndex(records,before)
        versions=export_snapshot.version_map(files)
        objects=source_metadata(index,before,versions)
        snapshots={};originals={}
        for oid,docs in objects.items():
            owned={oid,*index.facts(oid).features}
            streams={name:raw for name,raw in before.items() if '.' in name and name.split('.',1)[0] in owned}
            snapshots[oid]=snapshot(oid,docs,before[oid],streams)
            originals[oid]=uuid.UUID(s.val(docs[0][7])).bytes_le.hex()+'00000000'
        placeholder=self.work/'compiler';placeholder.write_bytes(b'compiler test seam')
        base = self.work/'source.cf'
        cf_records.write_cf(base, before)
        request=dict(directory=str(directory),baseline_directory=str(source),context=context(objects),snapshots=snapshots,originals=originals,
                     storage=joined_snapshots(list(snapshots.values())),
                     platform='8.5.1.1529',repository='Synthetic',repository_version=str(uuid.uuid4()),
                     compiler=dict(backend='ibcmd',executable=str(placeholder),base_cf=str(base)))
        plan=export.plan(request)
        for key in ('target_fingerprint','baseline_fingerprint'):request[key]=plan[key]
        def prepare(compiler,request,plan,changes,objects,root):
            compiler.before=before;compiler.after=after
            compiler.delta=compiled_image.Delta(before,after,records,wanted,objects,target_index=compiled_graph.TypeIndex(wanted,after))
            compiler.object_ids=set(compiler.delta.objects)
        with mock.patch.object(ibcmd_backend.Compiler,'prepare',autospec=True,side_effect=prepare):
            return configuration_commit.serialize(request)

    def test_comment_containing_deleted_uuid_is_plain_text_not_a_reference(self):
        result=self.compile_literal_deletion()
        self.assertEqual(result['changed_ids'],[self.owner])
        self.assertEqual(result['removed_ids'],[])
        self.assertEqual(result['new_ids'],[])

    def test_unquoted_deleted_uuid_in_native_body_still_blocks_packet(self):
        with self.assertRaisesRegex(ValueError,'Deleted feature remains'):
            self.compile_literal_deletion(unquoted=True)

    def test_unquoted_reference_detection_is_not_sensitive_to_uuid_letter_case(self):
        with self.assertRaisesRegex(ValueError,'Deleted feature remains'):
            self.compile_literal_deletion(unquoted=True,uppercase=True)
