"""Common agent preparation dispatches sparse inputs without captures or writes.

Compiler/binding have their own tests. These checks use verified demo records
to exercise publication, source selection, readback proofs and baseline effects.
"""
import copy,json,sys,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.agent import cli
import test_partial_packet_native as fixture
from crs_tools.agent import partial as agent_partial
from crs_tools.changes import commit_artifacts
from crs_tools.metadata import metadata_identifiers
from crs_tools.cache import repository_cache
from crs_tools.formats import native_metadata as s


class AgentPartialTests(unittest.TestCase):
    def setUp(self):
        self.case=fixture.NativePartialPacketTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.work=self.case.work/'working';self.work.mkdir();(self.work/'Configuration.xml').write_bytes(b'<Configuration/>')
        self.output=self.case.work/'output';self.output.mkdir()
        self.basis=dict(kind='partial',baseline_id='a'*32,working_directory=str(self.work),baseline_directory=str(self.case.work/'frozen'),
                        manifest_file=str(self.case.work/'manifest.json'),platform='8.5.1.1529')
        self.config=dict(cache_directory=str(self.case.work/'cache'),platform='8.5.1.1529',ibcmd='compiler',python=sys.executable,url='tcp://127.0.0.1:1/fixture',repository='fixture')
        self.update=dict(kind='partial-baseline-update',cache_directory=self.config['cache_directory'],receipt_id='d'*32,
                         receipt_sha256='e'*64,executable='compiler',python=sys.executable,workspace_policy='update_clean_unselected_files')
        self.params=dict(directory=str(self.work),output_directory=str(self.output))
        changed=self.case.bound.changed
        self.coverage=dict(entries={name:dict(owner_id=oid) for oid,names in changed.items() for name in names},objects={},files={})
        labels=metadata_identifiers.class_labels()
        for oid,frame in self.case.bound.frames.items():
            self.coverage['objects'][oid]=dict(definition=dict(kind=labels[s.val(frame.metadata[2])]),parent_id=s.val(frame.metadata[3]))
        self.current=dict(repository='fixture',repository_id=self.case.fixture['repository_id'],platform='8.5.1.1529',repository_version=self.case.fixture['repository_version'])
        self.compiled=dict(self.case.review,review_sha256=repository_cache.digest((self.case.work/'review.json').read_bytes()))

    def compile(self,request):
        directory=Path(request['output_directory']);directory.mkdir()
        for name in ('review.json','compiled.cf','changes.diff'):(directory/name).write_bytes((self.case.work/name).read_bytes())
        return self.compiled

    def prepare(self,reader=None,compiled=None):
        with mock.patch.object(agent_partial.partial_compilation,'compile_xml',side_effect=self.compile if compiled is None else lambda _:compiled),\
             mock.patch.object(agent_partial.partial_baseline,'lookup',return_value=self.coverage),\
             mock.patch.object(agent_partial.partial_preparation,'_bind',return_value=self.case.bound),\
             mock.patch.object(agent_partial.partial_receipts,'register',return_value=self.update),\
             mock.patch.object(agent_partial.baseline_reader,'read',return_value=self.basis):
            return agent_partial.prepare(self.params,self.config,self.basis,reader or (lambda _:self.current))

    def test_common_artifact_is_reviewable_and_only_changed_external_payload_is_requested(self):
        reader=mock.Mock(return_value=self.current);result=self.prepare(reader)
        self.assertTrue(result['has_changes']);self.assertFalse(result['captured'] or result['committed'] or result['baseline_updated'])
        self.assertFalse(result['baseline_refresh_required']);self.assertTrue(result['baseline_update_planned']);self.assertEqual(result['baseline_kind'],'partial')
        request=reader.call_args.args[0]
        self.assertEqual(set(request['snapshot_ids']),set(self.case.bound.changed))
        self.assertEqual(len(request['streams']),1);self.assertTrue(request['streams'][0]['name'].endswith('.0'))
        data=commit_artifacts.artifact(self.output)
        self.assertEqual(len(data['sources']),3);self.assertNotIn('partial_basis',data)
        self.assertEqual(data['baseline_update'],self.update)
        self.assertEqual(result['baseline_workspace_policy'],self.update['workspace_policy'])
        review=json.loads((self.output/'review.json').read_text(encoding='utf-8'))
        self.assertTrue(review['has_changes']);self.assertEqual((self.output/'plan.diff').read_bytes(),(self.case.work/'changes.diff').read_bytes())
        self.assertEqual(len(review['files']),3)
        request=dict(action='changes.prepare',params=self.params)
        with mock.patch.object(cli,'backend',side_effect=AssertionError('No new RPC')):
            enriched=cli.enrich(request,result,self.config)
        self.assertEqual(enriched['prepared_directory'],str(self.output));self.assertTrue(enriched['prepared_sha256'])

    def test_review_exposes_both_actions_for_a_replaced_stream(self):
        name=self.compiled['changed_files'][0]
        self.compiled['replaced_paths']=[name]
        self.compiled['reoccupied_paths']=[name]
        result=self.prepare()
        self.assertEqual([item['action'] for item in result['files'] if item['path']==name],['delete','create'])

    def test_noop_does_not_read_sources_or_publish_a_packet(self):
        reader=mock.Mock(side_effect=AssertionError('No RPC for noop'))
        result=self.prepare(reader,dict(has_changes=False))
        self.assertIsNone(result['packet_file']);self.assertFalse(result['baseline_refresh_required'])
        self.assertFalse((self.output/'packet.bin').exists() or (self.output/'prepared.json').exists());reader.assert_not_called()

    def test_noop_exposes_unmaterialized_form_modules_without_rpc_or_packet(self):
        missing=['CommonForms/Main/Ext/Form/Module.bsl'];reader=mock.Mock(side_effect=AssertionError('No RPC for sparse absence'))
        result=self.prepare(reader,dict(has_changes=False,unmaterialized_form_modules=missing))
        self.assertEqual(result['unmaterialized_form_modules'],missing);self.assertIsNone(result['packet_file'])
        review=json.loads((self.output/'review.json').read_text(encoding='utf-8'))
        self.assertEqual(review['unmaterialized_form_modules'],missing);reader.assert_not_called()

    def test_local_race_and_foreign_alias_cannot_publish_approval_metadata(self):
        original=(self.work/'Configuration.xml').read_bytes()
        def racing(_):
            (self.work/'Configuration.xml').write_bytes(b'edited while sources were read');return self.current
        with self.assertRaisesRegex(ValueError,'files changed'):self.prepare(racing)
        self.assertFalse((self.output/'prepared.json').exists())
        (self.work/'Configuration.xml').write_bytes(original)
        # Start a separate empty result; failed preparation is never overwritten.
        self.output=self.case.work/'foreign';self.output.mkdir();self.params['output_directory']=str(self.output)
        with self.assertRaisesRegex(ValueError,'alias differs'):self.prepare(lambda _:dict(self.current,repository='another'))
        self.assertFalse((self.output/'review.json').exists())

    def test_directory_and_profile_must_belong_to_the_partial_basis(self):
        self.params['directory']=str(self.case.work)
        with self.assertRaisesRegex(ValueError,'bound working'):self.prepare()
        self.params['directory']=str(self.work);self.config['platform']='8.3.27.1'
        with self.assertRaisesRegex(ValueError,'platform differs'):self.prepare()

    def test_cli_never_implicitly_uses_a_previous_editable_directory(self):
        params = dict(self.params, baseline_directory='original')
        request = dict(schema=1, action='changes.prepare', profile='demo', params=params)
        with mock.patch.object(agent_partial, 'baseline', side_effect=AssertionError('legacy folder')), \
                mock.patch.object(cli, 'python_repository_backend', return_value={}) as prepare:
            cli.backend(request, self.config)
        prepare.assert_called_once_with(request, self.config)

    def test_whole_baseline_dispatch_does_not_add_an_xml_or_cf_audit(self):
        cache=Path(self.config['cache_directory']);folder=cache/'baselines'/('b'*32);folder.mkdir(parents=True)
        manifest=dict(schema=1,baseline_id='b'*32);raw=json.dumps(manifest).encode();(folder/'manifest.json').write_bytes(raw)
        (cache/'baseline.json').write_text(json.dumps(dict(baseline_id='b'*32,manifest_sha256=repository_cache.digest(raw))))
        with mock.patch.object(agent_partial.baseline_reader,'read',side_effect=AssertionError('Dispatch opened payloads')):
            self.assertIsNone(agent_partial.baseline(self.config))


if __name__=='__main__':unittest.main()
