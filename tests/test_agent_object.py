"""Public addressed dispatch and concurrent-version checks, without transport."""
import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/native_metadata.py')).parent))
import agent_cli as cli,agent_object


class AgentObjectTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.directory=self.root/'xml';self.directory.mkdir();(self.directory/'Form.xml').write_bytes(b'<Form/>')
        self.params=dict(directory=str(self.directory),output_directory=str(self.root/'out'),object_id='11111111-1111-4111-8111-111111111111',expected_version=3)
        self.request=dict(schema=1,action='changes.prepare',profile='test',params=self.params)

    def test_contract_requires_version_and_disallows_a_full_baseline(self):
        self.assertEqual(cli.validate(self.request)['params']['expected_version'],3)
        for value in (None,0,True,'3'):
            with self.assertRaises(cli.CLIError):cli.validate(dict(self.request,params=dict(self.params,expected_version=value)))
        with self.assertRaises(cli.CLIError):cli.validate(dict(self.request,params=dict(self.params,baseline_directory=str(self.directory))))

    def test_named_profile_without_cache_can_prepare_addressed_object(self):
        path=self.root/'config.json';runtime=dict(oscript=sys.executable,ibcmd=sys.executable)
        path.write_text(json.dumps(dict(schema=1,runtime=runtime,repositories=dict(test=dict(url='tcp://localhost/Repo',platform='8.5.1.1529',username='reader',password_env='CRS_TEST_OBJECT_PASSWORD')))))
        with mock.patch.dict(os.environ,CRS_TEST_OBJECT_PASSWORD='local test value'), \
                mock.patch('ibcmd_runtime.require',return_value='0.7.0') as require:
            config=cli.configuration(path,'test','changes.prepare',self.params)
        require.assert_called_once_with(sys.executable)
        self.assertNotIn('cache_directory',config)

    def test_dispatch_precedes_partial_workspace_and_full_bridge(self):
        with mock.patch.object(agent_object,'prepare',return_value=dict(addressed=True)) as prepare:
            result=cli.backend(self.request,{})
        self.assertTrue(result['addressed']);prepare.assert_called_once()

    def test_concurrent_repository_change_prevents_packet_publication(self):
        self.params['output_directory']=str(self.root/'out');Path(self.params['output_directory']).mkdir()
        current=dict(description=dict(version=3),repository='Repo',repository_version='before',repository_id='id')
        dto=dict(has_changes=False,review=dict(diff=''),source_files={},target_files={})
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto):
            with self.assertRaisesRegex(ValueError,'source changed'):
                agent_object.prepare(self.params,dict(platform='8.5.1.1529',ibcmd='compiler'),lambda _:current,
                    lambda _:dict(current,repository_version='after'))
        self.assertFalse((Path(self.params['output_directory'])/'prepared.json').exists())

    def test_large_form_uses_coherent_graph_instead_of_scoped_name_limit(self):
        text='<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config"><Attributes>'
        text+=''.join('<Attribute name="Reference%d" id="%d"><Type><v8:Type>cfg:CatalogRef.Catalog%d</v8:Type></Type></Attribute>'%(i,i,i) for i in range(256))
        (self.directory/'Form.xml').write_text(text+'</Attributes></Form>',encoding='utf-8')
        Path(self.params['output_directory']).mkdir()
        version='22222222-2222-4222-8222-222222222222'
        graph=dict(repository='Repo',repository_version=version,repository_version_after=version,
            repository_id='33333333-3333-4333-8333-333333333333',platform='8.5.1.1529',context='coherent graph')
        check=dict(description=dict(version=3),repository_version=version,repository_id=graph['repository_id'])
        reader=mock.Mock(return_value=graph);dto=dict(has_changes=False,review=dict(diff=''),source_files={},target_files={})
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto) as prepare:
            result=agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),reader,lambda _:check)
        reader.assert_called_once_with(dict(snapshot_ids=[],streams=[]))
        self.assertEqual(prepare.call_args[0][0]['sources']['context'],graph['context'])
        self.assertFalse(result['has_changes']);self.assertIsNone(result['packet_file'])

    def metadata_request(self,kind='CommonModule'):
        (self.directory/'Form.xml').unlink()
        (self.directory/'Owner.xml').write_text('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><'+kind+
            ' uuid="'+self.params['object_id']+'"><Properties><Name>Owner</Name><Comment>Changed</Comment></Properties></'+kind+'></MetaDataObject>',encoding='utf-8')
        Path(self.params['output_directory']).mkdir()
        version='22222222-2222-4222-8222-222222222222'
        graph=dict(repository='Repo',repository_version=version,repository_version_after=version,
            repository_id='33333333-3333-4333-8333-333333333333',platform='8.5.1.1529',context='coherent graph')
        check=dict(description=dict(version=3),repository_version=version,repository_id=graph['repository_id'])
        return graph,check,dict(has_changes=False,review=dict(diff=''),source_files={},target_files={})

    def test_single_metadata_file_does_not_request_unsubmitted_streams(self):
        graph,check,dto=self.metadata_request();reader=mock.Mock(return_value=graph);checker=mock.Mock(return_value=check)
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto) as prepare:
            agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),reader,checker)
        reader.assert_called_once_with(dict(snapshot_ids=[],streams=[]))
        self.assertEqual(prepare.call_args[0][0]['sources']['snapshots'],[])
        self.assertEqual(prepare.call_args[0][0]['sources']['description'],check['description'])
        self.assertEqual(checker.call_count,2)

    def test_metadata_only_input_keeps_the_final_concurrent_version_check(self):
        graph,check,dto=self.metadata_request();checker=mock.Mock(side_effect=[check,dict(check,repository_version='changed')])
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto):
            with self.assertRaisesRegex(ValueError,'source changed'):
                agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),mock.Mock(return_value=graph),checker)
        self.assertFalse((Path(self.params['output_directory'])/'prepared.json').exists())

    def test_metadata_graph_race_stops_before_compilation(self):
        graph,check,dto=self.metadata_request();checker=mock.Mock(return_value=dict(check,repository_version='changed'))
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto) as prepare:
            with self.assertRaisesRegex(ValueError,'before addressed lifecycle'):
                agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),mock.Mock(return_value=graph),checker)
        prepare.assert_not_called()

    def test_form_metadata_uses_graph_and_defers_interface_reads_to_the_planner(self):
        graph,check,dto=self.metadata_request('CommonForm');reader=mock.Mock(return_value=graph)
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto) as prepare:
            agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),reader,lambda _:check)
        reader.assert_called_once_with(dict(snapshot_ids=[],streams=[]))
        self.assertEqual(prepare.call_args[0][0]['sources']['snapshots'],[])

    def test_single_owner_with_bsl_uses_graph_without_scoped_all_asset_export(self):
        graph,check,dto=self.metadata_request();(self.directory/'Module.bsl').write_bytes(b'// fixture\n')
        reader=mock.Mock(return_value=graph)
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto) as prepare:
            agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),reader,lambda _:check)
        reader.assert_called_once_with(dict(snapshot_ids=[],streams=[]))
        self.assertEqual(prepare.call_args[0][0]['sources']['snapshots'],[])

    def test_graph_inputs_leave_target_reference_resolution_to_the_lifecycle_planner(self):
        graph,check,dto=self.metadata_request();reader=mock.Mock(return_value=graph)
        with mock.patch.object(agent_object.object_commit,'prepare',return_value=dto), \
                mock.patch.object(agent_object.metadata_references,'required',side_effect=AssertionError('No scoped-name projection for graph input')):
            agent_object.prepare(self.params,dict(platform=graph['platform'],ibcmd='compiler'),reader,lambda _:check)
        reader.assert_called_once_with(dict(snapshot_ids=[],streams=[]))


if __name__=='__main__':unittest.main()
