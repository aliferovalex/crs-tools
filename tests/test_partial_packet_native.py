"""Assembler regression over a generated demo accepted by native 1C.

Binding/compilation have separate tests. Here the bind gate is replaced with
its verified native inputs, and packets are checked against server readback.
"""
import base64,copy,json,sys,tempfile,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_streams
from crs_tools.changes import packet_builder
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context as contexts


class NativePartialPacketTests(unittest.TestCase):
    def setUp(self):
        self.fixture=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text(encoding='utf-8'))
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        data=self.fixture;source=self.work/'source.cf';target=self.work/'compiled.cf'
        source.write_bytes(base64.b64decode(data['source_cf']));target.write_bytes(base64.b64decode(data['target_cf']))
        (self.work/'changes.diff').write_bytes(data['diff'].encode('utf-8'))
        self.review=copy.deepcopy(data['review']);raw=json.dumps(self.review).encode();(self.work/'review.json').write_bytes(raw)
        objects=metadata_context.context_objects(data['context']);selected=set(self.review['object_ids'])
        changed={oid:set() for oid in selected}
        for name in self.review['changed_records']:
            owners=[oid for oid in selected if name==oid or name in native_streams.select(objects[oid][0],{name})]
            self.assertEqual(len(owners),1);changed[owners[0]].add(name)
        names=selected|set(self.review['changed_records'])
        before=cf_records.read_records(source,names);after=cf_records.read_records(target,names)
        frames={oid:contexts.read(dict(context=data['context'],snapshot=data['snapshots'][oid]),oid) for oid in selected}
        for oid,frame in frames.items():self.assertEqual(s.inflate(frame.data),before[oid])
        receipt=dict(schema=1,kind='partial-source-binding',packet_ready=False,captured=False,committed=False,
                     source_verified=True,reference_graph_unchanged=True)
        self.bound=partial_preparation.BoundOverlay(self.review,objects,frames,before,after,changed,receipt)
        self.request=dict(platform=data['platform'],repository='generated-native-fixture',repository_version=data['repository_version'],
                          compilation_directory=str(self.work),review_sha256=repository_cache.digest(raw))

    def prepare(self):
        with mock.patch.object(partial_preparation,'_bind',return_value=self.bound):return partial_preparation.prepare(self.request)

    def test_three_object_packet_keeps_native_identities_and_matches_native_readback(self):
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:result=self.prepare()
        self.assertEqual(assemble.call_count,1);self.assertEqual(len(result['changed_ids']),3)
        self.assertEqual(result['version_code'],self.fixture['history_version_code']);self.assertTrue(result['version_code_resolved'])
        self.assertFalse(self.bound.receipt['packet_ready']);self.assertTrue(result['review']['packet_ready'])
        self.assertTrue(result['review']['has_changes']);self.assertFalse(result['new_ids'] or result['removed_ids'])
        packet=base64.b64decode(result['data']);envelope=s.inflate(packet[len(s.SERIALIZER):]);_,pos=s.read_record(envelope,0)
        storage,end=s.read_record(envelope,pos+4);self.assertEqual(end,len(envelope));payloads,manifest=external_data.records(storage)
        self.assertEqual(s.val(manifest[1]),'3');pos=2;sent=set()
        for _ in range(3):
            oid=s.val(manifest[pos]);metadata=s.Parser(payloads[s.val(manifest[pos+1])].decode('utf-8-sig')).documents()
            body=s.inflate(payloads[s.val(manifest[pos+2])]);count=int(s.val(manifest[pos+3]));pos+=4
            streams={s.val(manifest[i]):s.inflate(payloads[s.val(manifest[i+1])]) for i in range(pos,pos+2*count,2)};pos+=2*count
            self.assertEqual(body,self.bound.after[oid]);self.assertEqual(set(streams),self.bound.changed[oid]-{oid});sent.update(streams)
            for name,value in streams.items():self.assertEqual(value,self.bound.after[name])
            for index in (1,2,3,4,9,10,12,13,14,15,16):
                original=self.bound.frames[oid].saved[0] if index in (15,16) else self.bound.objects[oid][0]
                self.assertEqual(s.render(metadata[0][index]),s.render(original[index]))
        self.assertEqual(pos,len(manifest));self.assertEqual(len(sent),1)
        self.assertTrue(any(row['name'].endswith('.f') and row['action']==0 for row in result['externals']))
        for proof in result['verification']:
            commit_artifacts.verify_contents(base64.b64decode(self.fixture['native_readback'][proof['id']]),proof['id'],proof)

    def test_artifact_change_after_binding_still_prevents_returning_a_packet(self):
        (self.work/'changes.diff').write_bytes(b'changed after binding')
        with self.assertRaisesRegex(ValueError,'artifacts changed during packet assembly'):self.prepare()

    def test_actual_server_readback_can_omit_child_map_but_native_body_proves_it(self):
        from crs_tools.metadata import native_object_reader
        result=self.prepare();root=next(oid for oid,docs in self.bound.objects.items() if s.val(docs[0][3])==s.ZERO)
        proof=next(row for row in result['verification'] if row['id']==root)
        captured=base64.b64decode(self.fixture['native_readback'][root]);raw,_=s.read_record(captured,12)
        self.assertEqual(s.val(s.Parser(raw.decode('utf-8-sig')).documents()[0][12][0]),'0')
        body=self.bound.after[root];groups=native_object_reader.stored_collections(s.Parser(body.decode('utf-8-sig')).documents(),'Configuration')
        proof['children']={cls:ids for cls,ids in groups.items() if ids}
        self.assertTrue(proof['children']);commit_artifacts.verify_contents(captured,root,proof)


if __name__=='__main__':unittest.main()
