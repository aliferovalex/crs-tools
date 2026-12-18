"""Current metadata/snapshots bind partial artifacts without reading opaque streams."""
import base64,copy,json,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_baseline as fixture
from test_repository_cache import context,snapshot
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as s
from crs_tools.build import partial_preparation as preparation
from crs_tools.cache import repository_cache
from crs_tools.changes import commit_artifacts
from crs_tools.repository import external_data
from crs_tools.changes import packet_builder


class PartialPreparationTests(unittest.TestCase):
    def test_reconciled_relations_reach_object_metadata_service_graph_and_readback_proof(self):
        # The reader itself is checked against native-body fixtures separately.
        # Here a known result exercises both packet representations and review.
        from crs_tools.changes import partial_dependencies
        other=self.case.missing;image=cf_records.read_cf(self.directory/'compiled.cf')
        image[self.oid]=self.target[:-1]+b','+other.encode()+b'}';cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review['compiled_cf_sha256']=repository_cache.digest((self.directory/'compiled.cf').read_bytes());self.save()
        relations=s.metadata_relations(self.objects[self.oid][0][14]);relations[other]=0
        row=[s.atom(len(relations))]+[s.atom(value) for value in relations]+[s.atom(flag) for flag in relations.values()]
        with mock.patch.object(partial_dependencies,'reconcile',return_value=({self.oid:row},[other])) as reconcile:
            result=preparation.prepare(dict(self.request,repository='isolated'))
        reconcile.assert_called_once();graph,(payloads,manifest)=self.packet_storage(result)
        docs=s.Parser(payloads[s.val(manifest[3])].decode('utf-8-sig')).documents()
        self.assertEqual(s.metadata_relations(docs[0][14]),relations)
        self.assertEqual(s.render(graph[2][1]),s.render(s.graph_relations(self.oid,row)))
        self.assertEqual(result['verification'][0]['relations'],relations)
        self.assertFalse(result['review']['reference_graph_unchanged']);self.assertEqual(result['review']['dependency_ids'],[other])

    def test_readback_relation_proof_detects_a_wrong_graph_even_with_the_right_body(self):
        oid=self.oid;metadata=self.objects[oid][0];streams={oid+'.0':self.module_source}
        raw=base64.b64decode(snapshot(oid,self.objects[oid],self.source,streams))
        proof=dict(body_sha256=repository_cache.digest(self.source),streams=[dict(name=name,sha256=repository_cache.digest(value)) for name,value in streams.items()],
                   relations=s.metadata_relations(metadata[14]))
        commit_artifacts.verify_contents(raw,oid,proof)
        wrong=dict(proof,relations={})
        with self.assertRaisesRegex(commit_artifacts.CommitError,'native contents differ'):commit_artifacts.verify_contents(raw,oid,wrong)
        wrong=dict(proof,relations={oid:True})
        with self.assertRaisesRegex(commit_artifacts.CommitError,'relation proof'):commit_artifacts.verify_contents(raw,oid,wrong)

    def setUp(self):
        self.case=fixture.PartialBaselineTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        case=self.case;self.oid=case.selected
        self.source=('{3,{1,0,'+self.oid+'},"CRSAPI_TestDocument","old"}').encode()
        self.target=self.source.replace(b'"old"',b'"new"')
        self.module_source=b'\xef\xbb\xbf// old module\n'
        image=cf_records.read_cf(case.cf);image[self.oid]=self.source;image[self.oid+'.0']=self.module_source;cf_records.write_cf(case.cf,image)
        case.state['cf_sha256']=repository_cache.digest(case.cf.read_bytes());self.basis=case.initialize()
        (case.cf.parent/'repository-state.json').write_text(json.dumps(case.state),encoding='utf-8')
        self.directory=case.work/'artifact';self.directory.mkdir();image[self.oid]=self.target
        cf_records.write_cf(self.directory/'compiled.cf',image);(self.directory/'changes.diff').write_bytes(b'whole XML diff')
        self.review=dict(schema=1,kind='partial-compilation',compilation_only=True,has_changes=True,
            repository_id=case.state['repository_id'],platform=case.state['platform'],baseline_id=self.basis['baseline_id'],
            cache_generation=case.state['generation'],source_cf_sha256=case.state['cf_sha256'],
            source_state_sha256=repository_cache.digest((case.cf.parent/'repository-state.json').read_bytes()),
            compiled_cf_sha256=repository_cache.digest((self.directory/'compiled.cf').read_bytes()),
            diff_sha256=repository_cache.digest(b'whole XML diff'),object_ids=[self.oid],changed_records=[self.oid],
            source_objects={self.oid:copy.deepcopy(case.state['objects'][self.oid])})
        original=json.loads(Path(__file__).parent.joinpath('fixtures/ibcmd_document/request.json').read_text(encoding='utf-8'))['request']
        self.objects=metadata_context.context_objects(original['context'])
        row=self.objects[self.oid][0];versions=case.state['objects'][self.oid]['externals']
        row[11]=[s.atom(len(versions))]+[v for name,version in versions.items() for v in (s.atom(name,True),s.atom(version))]
        self.request=dict(mode='bind_partial',cache_directory=str(case.cache),compilation_directory=str(self.directory),
            repository_id=case.state['repository_id'],platform=case.state['platform'],repository_version=case.state['repository_version'],
            repository_version_after=case.state['repository_version'],context=context(self.objects),
            snapshots={self.oid:snapshot(self.oid,self.objects[self.oid],self.source)})
        self.save()

    def packet_storage(self,result):
        packet=base64.b64decode(result['data']);envelope=s.inflate(packet[len(s.SERIALIZER):])
        graph,pos=s.read_record(envelope,0);storage,end=s.read_record(envelope,pos+4)
        self.assertEqual(end,len(envelope))
        return s.Parser(graph.decode('utf-8-sig')).documents()[0],external_data.records(storage)

    def test_keyed_sqlite_and_full_read_produce_the_same_packet(self):
        from crs_tools.storage import workspace_index

        raw=workspace_index.store(self.case.cf.parent/workspace_index.NATIVE,self.case.state)
        self.review['source_state_sha256']=repository_cache.digest(raw)
        self.save()
        request=dict(self.request,repository='isolated')
        resolve=workspace_index.resolve_reference

        def run():
            ids=(uuid.UUID(int=i,version=4) for i in range(1,100))
            with mock.patch.object(uuid,'uuid4',side_effect=ids):
                return preparation.prepare(request)

        def full(path,ref,**options):
            return resolve(path,ref)

        with mock.patch.object(workspace_index,'resolve_reference',side_effect=full), \
                mock.patch.object(workspace_index,'_unpack',wraps=workspace_index._unpack) as eager:
            expected=run()
        with mock.patch.object(workspace_index,'_unpack',wraps=workspace_index._unpack) as keyed:
            actual=run()
        self.assertLess(keyed.call_count,eager.call_count)
        for field in ('data','review','verification','changed_ids','externals'):
            self.assertEqual(actual[field],expected[field],field)

    def test_dispatch_reads_review_once_and_detects_a_replacement_after_selection(self):
        request=dict(self.request,repository='isolated')
        path=self.directory/'review.json'
        with mock.patch.object(commit_artifacts,'read_document',wraps=commit_artifacts.read_document) as documents:
            self.assertTrue(preparation.prepare(request)['review']['packet_ready'])
        self.assertEqual(sum(call.args[0]==path.resolve() for call in documents.call_args_list),1)

        read=commit_artifacts.read_document
        def substitute(name,*args,**kwargs):
            result=read(name,*args,**kwargs)
            if name==path.resolve():
                path.write_bytes(path.read_bytes()+b' ')
            return result
        with mock.patch.object(commit_artifacts,'read_document',side_effect=substitute):
            with self.assertRaisesRegex(ValueError,'Partial artifacts changed during source binding'):
                preparation.prepare(request)

    def test_dispatch_authenticates_the_review_before_selecting_a_route(self):
        from crs_tools.build import partial_structure_preparation
        path=self.directory/'review.json'
        path.write_text(json.dumps(dict(self.review,kind='partial-structure-compilation')),encoding='utf-8')
        with mock.patch.object(partial_structure_preparation,'prepare') as structural:
            with self.assertRaisesRegex(ValueError,'review changed'):
                preparation.prepare(self.request)
        structural.assert_not_called()
        self.review['kind']='unknown'
        self.save()
        with self.assertRaisesRegex(ValueError,'Expected a changed local partial compilation artifact'):
            preparation.prepare(self.request)

    def test_body_only_packet_preserves_every_stream_version_without_payload_reads(self):
        request=dict(self.request,repository='isolated')
        original=s.inflate;opaque=s.compress(self.module_source)
        def inflate(value):
            if value==opaque:raise AssertionError('Preserved stream was decoded')
            return original(value)
        with mock.patch.object(s,'inflate',side_effect=inflate),mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result=preparation.prepare(request)
        self.assertEqual(assemble.call_count,1)
        self.assertTrue(result['review']['packet_ready']);self.assertFalse(result['review']['captured'] or result['review']['committed'])
        graph,(payloads,manifest)=self.packet_storage(result)
        self.assertEqual(s.val(graph[1][0]),'1');self.assertEqual(s.val(manifest[1]),'1');self.assertEqual(s.val(manifest[5]),'0')
        self.assertEqual(s.inflate(payloads[s.val(manifest[4])]),self.target)
        emitted=s.Parser(payloads[s.val(manifest[3])].decode('utf-8-sig')).documents()[0]
        source=self.objects[self.oid][0]
        for index in (1,2,3,4,9,10,12,13,14,15,16):self.assertEqual(s.render(emitted[index]),s.render(source[index]))
        self.assertEqual({row['name'] for row in result['externals']},set(self.case.state['objects'][self.oid]['externals']))
        self.assertTrue(all(row['action']==0 for row in result['externals']))
        self.assertTrue(all(set(row)=={'name','version'} for row in result['verification'][0]['streams']))

    def test_changed_stream_packet_contains_only_delta_and_uses_mixed_readback_proof(self):
        name=self.oid+'.0';image=cf_records.read_cf(self.case.cf);target=b'\xef\xbb\xbf// new module\n';image[name]=target
        cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review.update(changed_records=[name],compiled_cf_sha256=repository_cache.digest((self.directory/'compiled.cf').read_bytes()));self.save()
        self.request['snapshots'][self.oid]=snapshot(self.oid,self.objects[self.oid],self.source,{name:self.module_source})
        result=preparation.prepare(dict(self.request,repository='isolated'))
        _,(payloads,manifest)=self.packet_storage(result)
        self.assertEqual(s.val(manifest[5]),'1');self.assertEqual(s.val(manifest[6]),name)
        self.assertEqual(s.inflate(payloads[s.val(manifest[7])]),target)
        proof=result['verification'][0]
        self.assertEqual(next(row for row in proof['streams'] if row['name']==name),dict(name=name,sha256=repository_cache.digest(target)))
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[name])

    def test_partial_preparation_keeps_binding_failures_before_packet_assembly(self):
        self.request['snapshots']={}
        with mock.patch.object(packet_builder,'assemble') as assemble:
            with self.assertRaisesRegex(ValueError,'Missing current'):preparation.prepare(dict(self.request,repository='isolated'))
            assemble.assert_not_called()

    def test_preserved_readback_proof_cannot_cover_a_changed_or_unlisted_stream(self):
        result=preparation.prepare(dict(self.request,repository='isolated'))
        m=self.objects[self.oid][0]
        source=dict(id=self.oid,original=uuid.UUID(s.val(m[7])).bytes_le.hex()+'00000000',
                    local=uuid.UUID(s.val(m[8])).bytes_le.hex()+'00000000',version=1,own_version=1)
        data=dict(schema=1,binding=dict(repository_id=self.request['repository_id'],repository='isolated',platform=self.request['platform']),
                  packet=result,sources=[source],packet_sha256=repository_cache.digest(base64.b64decode(result['data'])))
        commit_artifacts.validate(data)
        changed=copy.deepcopy(data);changed['packet']['externals'][0]['action']=1
        with self.assertRaisesRegex(commit_artifacts.CommitError,'preserved stream'):commit_artifacts.validate(changed)
        changed=copy.deepcopy(data);changed['packet']['verification'][0]['streams'].pop()
        with self.assertRaisesRegex(commit_artifacts.CommitError,'incomplete stream coverage'):commit_artifacts.validate(changed)

    def save(self):
        path=self.directory/'review.json';path.write_text(json.dumps(self.review),encoding='utf-8')
        self.request['review_sha256']=repository_cache.digest(path.read_bytes())

    def test_body_only_current_snapshot_binds_without_decoding_opaque_stream(self):
        raw=base64.b64decode(self.request['snapshots'][self.oid]);self.assertTrue(raw)
        original=s.inflate;opaque=s.compress(self.module_source)
        def inflate(value):
            if value==opaque:raise AssertionError('Unchanged stream was decoded')
            return original(value)
        with mock.patch.object(s,'inflate',side_effect=inflate),mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Full CF decoded')):
            bound=preparation.bind(self.request)
        self.assertTrue(bound.receipt['source_verified']);self.assertTrue(bound.receipt['reference_graph_unchanged'])
        self.assertFalse(bound.receipt['packet_ready']);self.assertFalse(bound.receipt['committed'])
        self.assertEqual(set(bound.before),{self.oid});self.assertEqual(bound.after[self.oid],self.target)

    def test_unrelated_object_change_does_not_make_selected_snapshot_stale(self):
        other=self.case.missing;self.objects[other][0][8]=s.atom(str(uuid.uuid4()))
        self.request.update(context=context(self.objects),repository_version=str(uuid.uuid4()))
        self.request['repository_version_after']=self.request['repository_version']
        self.assertTrue(preparation.validate(self.request)['source_verified'])

    def test_snapshot_body_and_selected_versions_must_match_source(self):
        self.request['snapshots'][self.oid]=snapshot(self.oid,self.objects[self.oid],b'{0}')
        with self.assertRaisesRegex(ValueError,'snapshot body differs'):preparation.bind(self.request)
        self.objects[self.oid][0][8]=s.atom(str(uuid.uuid4()));self.request['context']=context(self.objects)
        with self.assertRaisesRegex(ValueError,'source object version changed'):preparation.bind(self.request)

    def test_context_snapshot_graph_mismatch_is_not_accepted(self):
        changed=copy.deepcopy(self.objects[self.oid]);changed[0][14]=[s.atom(0)]
        self.request['snapshots'][self.oid]=snapshot(self.oid,changed,self.source)
        with self.assertRaisesRegex(ValueError,'relations differ'):preparation.bind(self.request)

    def test_changed_repository_and_foreign_identity_are_rejected(self):
        self.request['repository_version_after']=str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError,'Repository changed'):preparation.bind(self.request)
        self.request['repository_version_after']=self.request['repository_version'];self.request['repository_id']=str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError,'another repository'):preparation.bind(self.request)

    def test_modified_compilation_artifacts_are_rejected(self):
        path=self.directory/'changes.diff';path.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError,'artifact changed'):preparation.bind(self.request)

    def test_new_native_reference_and_renamed_native_identity_are_rejected(self):
        image=cf_records.read_cf(self.directory/'compiled.cf')
        image[self.oid]=self.target[:-1]+b',77777777-7777-4777-8777-777777777777}'
        cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review['compiled_cf_sha256']=repository_cache.digest((self.directory/'compiled.cf').read_bytes());self.save()
        with self.assertRaisesRegex(ValueError,'reference changes require graph'):preparation.bind(self.request)
        image[self.oid]=self.target.replace(b'CRSAPI_TestDocument',b'RenamedDocument');cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review['compiled_cf_sha256']=repository_cache.digest((self.directory/'compiled.cf').read_bytes());self.save()
        with self.assertRaisesRegex(ValueError,'name differs'):preparation.bind(self.request)

    def test_missing_current_snapshots_and_review_hash_are_rejected(self):
        self.request['snapshots']={}
        with self.assertRaisesRegex(ValueError,'Missing current'):preparation.bind(self.request)
        self.request['review_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'review changed'):preparation.bind(self.request)

    def test_changed_stream_requires_matching_payload_and_preserves_body(self):
        name=self.oid+'.0';image=cf_records.read_cf(self.case.cf);image[name]=b'\xef\xbb\xbf// new module\n'
        cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review.update(changed_records=[name],compiled_cf_sha256=repository_cache.digest((self.directory/'compiled.cf').read_bytes()));self.save()
        with self.assertRaisesRegex(ValueError,'explicit current snapshot payloads'):preparation.bind(self.request)
        self.request['snapshots'][self.oid]=snapshot(self.oid,self.objects[self.oid],self.source,{name:self.module_source})
        bound=preparation.bind(self.request)
        self.assertEqual(bound.before[self.oid],bound.after[self.oid]);self.assertNotEqual(bound.before[name],bound.after[name])
        self.request['snapshots'][self.oid]=snapshot(self.oid,self.objects[self.oid],self.source,{name:b'wrong source'})
        with self.assertRaisesRegex(ValueError,'snapshot stream differs'):preparation.bind(self.request)

    def test_rehashed_artifact_cannot_hide_an_unreviewed_record_change(self):
        image=cf_records.read_cf(self.directory/'compiled.cf');image[self.case.missing]=b'unreviewed'
        cf_records.write_cf(self.directory/'compiled.cf',image)
        self.review['compiled_cf_sha256']=repository_cache.digest((self.directory/'compiled.cf').read_bytes());self.save()
        with self.assertRaisesRegex(ValueError,'outside reviewed records'):preparation.bind(self.request)

    def test_compilation_source_state_is_bound_independently_of_cf_bytes(self):
        path=self.case.cf.parent/'repository-state.json';path.write_bytes(path.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'source state was modified'):preparation.bind(self.request)


if __name__=='__main__':unittest.main()
