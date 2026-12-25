"""JSON CLI contracts: validation, read-only preparation and secret boundaries."""
import copy
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.agent import cli
from crs_tools.runtime import resource_limits

OID=str(uuid.uuid4()); ZERO=str(uuid.UUID(int=0))


class AgentCLITests(unittest.TestCase):
    def request(self, action, **params):return dict(schema=1,action=action,profile='lab',params=params)

    def test_addressed_dependency_statistics_are_verified_before_publication(self):
        from crs_tools.repository.repository_objects import RepositoryObjects
        session=mock.Mock(platform='8.3.27.1936',alias='lab')
        session.version.return_value=OID
        other=str(uuid.uuid4())
        before={OID:1,other:2}
        def prepare(params,config,reader,checker):
            for oid in (OID,other,OID):
                source=reader(dict(snapshot_ids=[oid],streams=[],include_context=False,expected_repository_version=OID))
                self.assertEqual(source['descriptions'][oid]['version'],before[oid])
            checker(OID)
            return 'published'
        for changed in (False,True):
            after={OID:1,other:3} if changed else before
            with self.subTest(changed=changed), mock.patch('crs_tools.agent.auth.open_session',return_value=session), \
                    mock.patch('crs_tools.agent.indexed.available',return_value=False), \
                    mock.patch('crs_tools.agent.objects.prepare',side_effect=prepare), \
                    mock.patch.object(RepositoryObjects,'_statistics',side_effect=[before,after]) as stats, \
                    mock.patch.object(RepositoryObjects,'_descriptor_rows',side_effect=lambda versions,**kw:
                        {key:dict(version=value) for key,value in versions.items()}), \
                    mock.patch.object(RepositoryObjects,'_source_groups',return_value=[]), \
                    mock.patch.object(RepositoryObjects,'repository_id',return_value=OID), \
                    mock.patch.object(RepositoryObjects,'describe') as anchor:
                request=self.request('changes.prepare',object_id=OID)
                if changed:
                    with self.assertRaisesRegex(cli.CLIError,'Object set or version changed'):
                        cli.backend(request,{})
                    anchor.assert_not_called()
                else:
                    self.assertEqual(cli.backend(request,{}),'published')
                    anchor.assert_called_once()
                self.assertEqual(stats.call_count,2)
                self.assertEqual(stats.call_args.args[0],set(before))

    def test_sync_defaults_to_preview_and_rejects_ambiguous_values_and_endpoints(self):
        self.assertIs(cli.validate(self.request('workspace.sync'))['params']['dry_run'], True)
        explicit = self.request('workspace.sync', dry_run=False, expected_commit='a' * 40)
        self.assertIs(cli.validate(explicit)['params']['dry_run'], False)
        for params in (dict(expected_commit='HEAD'), dict(dry_run=1), dict(dry_run='true'), dict(dry_run=0),
                       dict(url='tcp://localhost:1542/other'), dict(execute=True)):
            with self.assertRaises(cli.CLIError):
                cli.validate(self.request('workspace.sync', **params))

    def test_sync_reads_version_list_only_for_unknown_revision_and_detects_races(self):
        from crs_tools.workspace import sync as agent_sync
        from crs_tools.changes.native_history import HistoryStateError
        session = mock.Mock()
        newer = str(uuid.uuid4())
        prior = dict(repository_id=str(uuid.uuid4()), number=6, repository_version=OID)
        with mock.patch('crs_tools.changes.native_history.History') as history:
            h = history.return_value
            h.repository.repository_id.return_value = prior['repository_id']
            session.version.return_value = OID
            self.assertEqual(agent_sync.read_head(session, 'unused', prior), prior)
            h.versions.assert_not_called()
            session.version.return_value = newer
            h.versions.return_value = [dict(number=7, id=newer), dict(number=6, id=OID)]
            self.assertEqual(agent_sync.read_head(session, 'unused', prior)['number'], 7)
            h.versions.assert_called_once_with(include_file=False, since=6)
            h.versions.return_value.pop()
            with self.assertRaises(HistoryStateError):
                agent_sync.read_head(session, 'unused', prior)
            session.version.side_effect = [OID, newer]
            with self.assertRaises(HistoryStateError):
                agent_sync.read_head(session, 'unused', prior)

    def test_automatic_cfe_requires_internal_workspace_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root/'main.cf'
            main.touch()
            data = dict(directory=str(root/'xml'), output_directory=str(root/'out'))
            (root/'xml').mkdir()
            def request(**extra):
                return self.request('changes.prepare', **data, **extra)
            for params in ({}, dict(main_cf=str(main)), dict(workspace_extension=True)):
                with self.subTest(params=params), self.assertRaises(cli.CLIError):
                    cli.validate(request(**params))
            cli.validate(request(main_cf=str(main)), workspace_extension=True)
            cli.validate(self.request('workspace.prepare', task='test', expected_diff_sha256='1'*64,
                                      output_directory=data['output_directory'], main_cf=str(main)))
            with self.assertRaises(cli.CLIError):
                cli.validate(request(object_id=OID, expected_version=1), workspace_extension=True)

    def test_workspace_refresh_requires_a_new_cfe_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            source,output=folder/'source.cfe',folder/'target.cfe'
            source.touch()
            request=cli.validate(self.request('workspace.refresh',base_cfe=str(source),output_file=str(output)))
            self.assertEqual(request['params']['output_file'],str(output.resolve()))
            self.assertTrue(cli.python_repository_action(request['action']))
            with self.assertRaisesRegex(cli.CLIError,'new CFE file'):
                cli.validate(self.request('workspace.refresh',base_cfe=str(source),output_file=str(source)))
            with self.assertRaisesRegex(cli.CLIError,'existing native version archive'):
                cli.validate(self.request('workspace.refresh',base_cfe=str(source),output_file=str(output),
                                          source_archive=str(folder/'missing.bin')))

    def test_workspace_refresh_validates_cf_cache_request(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source/'current.json').touch()
            request = cli.validate(self.request('workspace.refresh', source_cache=str(source), plan_only=True))
            self.assertEqual(request['params'], dict(source_cache=str(source.resolve()), plan_only=True))
            with self.assertRaisesRegex(cli.CLIError, 'cannot be combined'):
                cli.validate(self.request('workspace.refresh', source_cache=str(source), base_cfe='source.cfe'))
            with self.assertRaisesRegex(cli.CLIError, 'must be boolean'):
                cli.validate(self.request('workspace.refresh', source_cache=str(source), plan_only='true'))

    def test_shared_native_refresh_profile_and_explicit_materialization(self):
        from crs_tools.cache import shared_native
        from crs_tools.repository.repository_connection import RepositorySession
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(RepositorySession,'authenticate'), \
                mock.patch.dict(os.environ, CRS_PREPARE_TEST_PASSWORD=''):
            path = Path(temporary)/'config.json'
            profile=dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529',
                         username='reader', password_env='CRS_PREPARE_TEST_PASSWORD',
                         cache_directory='test', shared_native_directory='pool')
            path.write_text(json.dumps(dict(schema=1,repositories=dict(demo=profile))))
            request=cli.validate(self.request('workspace.refresh',materialize_cf=True))
            config=cli.configuration(path,'demo','workspace.refresh',request['params'])
            with mock.patch.object(shared_native,'refresh',return_value={'assembled':True}) as refresh:
                self.assertTrue(cli.backend(request,config)['assembled'])
                refresh.assert_called_once_with(mock.ANY,str((path.parent/'test').resolve()),
                                                 str((path.parent/'pool').resolve()),plan_only=False,materialize=True)
            for params in (dict(materialize_cf=1),dict(materialize_cf=True,plan_only=True),
                           dict(materialize_cf=True,source_cache='another')):
                with self.assertRaises(cli.CLIError):
                    cli.validate(self.request('workspace.refresh',**params))

    def test_historical_object_restore_rejects_changes_outside_the_selected_object(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.agent.history_entries import HistoricalRestoreError

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output = root/'source', root/'output'
            source.mkdir()
            output.mkdir()
            (source/'Object.xml').write_text('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"/>',
                                           encoding='utf-8')
            params = dict(object_id=OID, expected_version=1, directory=str(source), output_directory=str(output))
            graph = dict(repository_id='repo', repository_version='head', repository_version_after='head',
                         repository='lab', platform='8.5.1.1529', context='graph')
            current = dict(repository_id='repo', repository_version='head', description={})
            config = dict(platform='8.5.1.1529', ibcmd='compiler')
            foreign = str(uuid.uuid4())
            for changes in (dict(changed_ids=[OID, foreign]), dict(new_ids=[foreign]), dict(removed_ids=[foreign])):
                with self.subTest(changes=changes), \
                        mock.patch.object(agent_object.object_commit, 'prepare',
                                          return_value=dict(changes, has_changes=True, review={})), \
                        self.assertRaisesRegex(HistoricalRestoreError, 'outside the selection'):
                    agent_object.prepare(params, config, lambda _: graph, lambda _: current,
                                         restored_from={'version': 1})
                self.assertEqual(list(output.iterdir()), [])
            mismatched = dict(has_changes=True, changed_ids=[OID], review={}, target_files={'Object.xml': b'<Other/>'})
            with mock.patch.object(agent_object.object_commit, 'prepare', return_value=mismatched), \
                    self.assertRaisesRegex(HistoricalRestoreError, r'differs from the verified historical file: Object\.xml'):
                agent_object.prepare(params, config, lambda _: graph, lambda _: current,
                                     restored_from={'version': 1, 'files': {'Object.xml': 'digest'}})
            self.assertEqual(list(output.iterdir()), [])

    def test_search_resolves_xml_and_repository_class_names(self):
        for xml_name, storage_name, class_id in (
                ('Sequence', 'Sequences', 'bc587f20-35d9-11d6-a3c7-0050bae0a776'),
                ('DocumentNumerator', 'DocumentNumerators', '36a8e346-9aaa-4af9-bdbd-83be3c177977')):
            for name in (xml_name, storage_name):
                with self.subTest(kind=name):
                    request = cli.validate(self.request('objects.search', kind=name))
                    self.assertEqual(request['params']['class_id'], class_id)

    def test_addressed_snapshot_budget_errors_split_by_owner_only(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.changes import object_bootstrap

        for mode,code in [('size','snapshot_batch_too_large'),('timeout','timeout'),('syntax','backend_error')]:
            with self.subTest(mode=mode):
                def prepare(params,config,read,checker):
                    ids=[OID,str(uuid.uuid4())]
                    expected=cli.CLIError if mode=='syntax' else object_bootstrap.SnapshotBatchLimit
                    with self.assertRaises(expected):
                        read(dict(snapshot_ids=ids,streams=[],include_context=False))
                    streams=[dict(owner_id=ids[0],name=ids[0]+'.0')]
                    for selection,requested in ((ids[:1],[]),(ids[:1],streams),(ids,streams)):
                        split=mode=='size' and len(selection)>1
                        with self.assertRaises(object_bootstrap.SnapshotBatchLimit if split else cli.CLIError) as caught:
                            read(dict(snapshot_ids=selection,streams=requested,include_context=False))
                        if not split:self.assertEqual(caught.exception.code,code)
                    return {}

                request=self.request('changes.prepare',object_id=OID)
                with mock.patch.object(cli,'python_repository_backend',side_effect=cli.CLIError(code,mode)), \
                     mock.patch.object(agent_object,'prepare',prepare):
                    self.assertEqual(cli.backend(request,{}),{})

    def test_preparation_profile_does_not_require_onescript(self):
        from crs_tools.compiler import ibcmd_runtime
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, CRS_PREPARE_TEST_PASSWORD=''), \
                mock.patch.object(ibcmd_runtime, 'require', return_value=(0, 7, 0)):
            path = Path(temporary) / 'config.json'
            profile = dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529', username='reader',
                           password_env='CRS_PREPARE_TEST_PASSWORD', cache_directory='cache')
            path.write_text(json.dumps(dict(schema=1, repositories=dict(lab=profile),
                runtime=dict(oscript='missing.exe', ibcmd=sys.executable))), encoding='utf-8')
            for action, params in (('workspace.init', {}), ('modules.prepare', {}),
                                   ('changes.prepare', {}), ('changes.prepare', {'object_id': OID})):
                with self.subTest(action=action, params=params):
                    runtime = cli.configuration(path, 'lab', action, params)
                    self.assertNotIn('oscript', runtime)
                    self.assertTrue(Path(runtime['ibcmd']).is_file())

    def test_xml_reads_reject_older_compiler_in_profile_validation(self):
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, CRS_PREPARE_TEST_PASSWORD=''):
            path = Path(temporary) / 'config.json'
            profile = dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529', username='reader',
                           password_env='CRS_PREPARE_TEST_PASSWORD')
            path.write_text(json.dumps(dict(schema=1, repositories=dict(lab=profile),
                runtime=dict(ibcmd=sys.executable))), encoding='utf-8')
            version = subprocess.CompletedProcess([], 0, stdout=b'ibcmd-rs 0.6.0')
            with mock.patch.object(subprocess, 'run', return_value=version) as run:
                cli.configuration(path, 'lab', 'objects.read', {'format': 'native'})
                run.assert_not_called()
                with self.assertRaisesRegex(cli.CLIError, 'Found 0.6.0') as raised:
                    cli.configuration(path, 'lab', 'objects.read', {'format': 'xml'})
                self.assertEqual(raised.exception.code, 'configuration_error')

    def test_local_conflict_resolution_contract_requires_exact_hashes_and_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            request=self.request('workspace.resolve',prepared_directory=temporary,conflict_sha256='a'*64,
                resolutions=[dict(path='Configuration.xml',choice='file',expected_local_sha256='b'*64,source_file='merged.xml',source_sha256='c'*64)])
            result=cli.validate(copy.deepcopy(request),recovery=True);self.assertTrue(Path(result['params']['resolutions'][0]['source_file']).is_absolute())
            for key,value in [('path','../escape.xml'),('choice','other'),('expected_local_sha256','bad'),('source_sha256','bad')]:
                wrong=copy.deepcopy(request);wrong['params']['resolutions'][0][key]=value
                with self.subTest(key=key),self.assertRaises(cli.CLIError):cli.validate(wrong,recovery=True)
            wrong=copy.deepcopy(request);wrong['params']['resolutions']*=2
            with self.assertRaisesRegex(cli.CLIError,'Duplicate'):cli.validate(wrong,recovery=True)

    def test_local_recovery_dispatch_does_not_require_transport(self):
        with tempfile.TemporaryDirectory() as temporary:
            request=cli.validate(self.request('workspace.conflicts',prepared_directory=temporary),recovery=True)
            from crs_tools.agent import workspace as agent_workspace
            with mock.patch.object(agent_workspace,'run',return_value=dict(repository_writes=False)) as run,\
                 mock.patch.object(subprocess,'run',side_effect=AssertionError('No child process/transport')):
                self.assertFalse(cli.backend(request,{})['repository_writes'])
            self.assertEqual(run.call_args.args[0],'workspace.conflicts')

    def test_commit_requires_a_plan_file_exact_hash_and_execute(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan=Path(temporary)/'plan.json';plan.write_text('{}')
            params=dict(plan_file=str(plan),approved_plan_sha256='a'*64)
            for extra in ({},dict(execute=False),dict(execute='true'),dict(execute=True,approved_plan_sha256='bad')):
                with self.subTest(extra=extra),self.assertRaises(cli.CLIError):
                    cli.validate(self.request('changes.commit',**dict(params,**extra)))
            value=cli.validate(self.request('changes.commit',execute=True,**params))
            self.assertEqual(value['params']['approved_plan_sha256'],'a'*64)

    def test_git_is_scoped_to_workspace_not_native_or_one_off_operations(self):
        import shutil
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, {'PATH':temporary,'FIXTURE_PASS':''}):
            self.assertIsNone(shutil.which('git'))
            profile = dict(url='tcp://localhost/repo', platform='8.5.1.1529', username='reader',
                           password_env='FIXTURE_PASS', sync_environment='absent')
            cfg = dict(schema=1, repositories=dict(lab=profile))
            def configure(action, **params):
                return cli.configuration('test.json', 'lab', action, params, document=cfg)
            with mock.patch('crs_tools.compiler.ibcmd_runtime.require'):
                for action in ('connect', 'users.list', 'objects.search', 'modules.read', 'modules.prepare',
                               'changes.prepare','changes.plan','changes.commit','changes.cleanup','changes.status'):
                    self.assertNotIn('environment_sync', configure(action))
                configure('objects.read', format='xml')
                configure('changes.prepare', object_id=OID)
                configure('changes.prepare', base_cfe='source.cfe')
                profile['cache_directory'] = temporary
                configure('workspace.refresh')
                for action in ('workspace.init', 'workspace.sync', 'workspace.status', *cli.TASK_ACTIONS):
                    with self.assertRaisesRegex(cli.CLIError, 'Git is required'):
                        configure(action)

    def test_no_git_uses_addressed_reader_for_profile_with_git_index(self):
        from crs_tools.agent import objects as agent_object
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, {'PATH':temporary}):
            config = dict(cache_directory=temporary,shared_native_directory=temporary)
            req = self.request('changes.prepare',object_id=OID,expected_version=3)
            with mock.patch('crs_tools.agent.partial.baseline',return_value=dict(workspace_layout='git',git_xml={'commit':'a'*40})), \
                    mock.patch.object(agent_object,'prepare',return_value={'addressed':True}) as prepare, \
                    mock.patch.object(cli,'python_repository_backend',side_effect=AssertionError('Git path')):
                self.assertEqual(cli.backend(req,config),{'addressed':True})
                prepare.assert_called_once()

    def test_full_export_does_not_promote_a_user_directory(self):
        from crs_tools.agent import preparation as preparation
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            baseline = root / 'original'
            baseline.mkdir()
            params = dict(baseline_directory=str(baseline),directory='edited',output_directory=folder)
            repo = mock.Mock(work=root)
            repo.session.alias = 'fixture'
            config = dict(cache_directory='do-not-open', ibcmd='test')
            state = dict(generation='g', base_cf='test.cf')
            request = dict(repository_version=3,repository_id=OID)
            plan = dict(operations=[{}], target_fingerprint='t',baseline_fingerprint='b')
            with mock.patch.object(preparation.repository_cache,'refresh',return_value=(None,state,request)) as refresh, \
                    mock.patch.object(preparation.configuration_export,'plan',return_value=plan), \
                    mock.patch.object(preparation.configuration_commit,'serialize',return_value=dict(source_descriptions=[])) as serialize, \
                    mock.patch.object(preparation,'publish_packet',return_value='local'):
                with self.assertRaisesRegex(ValueError, 'ConfigDumpInfo'):
                    preparation.prepare_complete(repo, params, config)
                refresh.assert_not_called()
                (baseline/'ConfigDumpInfo.xml').touch()
                result = preparation.prepare_complete(repo, params, config)
                self.assertTrue(result['has_changes'])
                refresh.assert_called_once_with(repo,root/'verified-base')
                self.assertNotIn('baseline_update', serialize.call_args.args[0])
                repo.check_version.assert_called_once_with(3)

    def test_git_only_workspace_catalog_and_isolated_recovery(self):
        from crs_tools.agent import mcp as agent_mcp
        tools = agent_mcp.tool_definitions()
        self.assertNotIn('directory', tools['crs_workspace_init']['inputSchema']['properties'])
        self.assertTrue(cli.validate(self.request('workspace.init', allow_partial=True))['params']['allow_partial'])
        for params in (dict(directory='partial'), dict(allow_partial='true')):
            with self.assertRaises(cli.CLIError):
                cli.validate(self.request('workspace.init', **params))
        for action in ('workspace.materialize', 'workspace.conflicts', 'workspace.resolve'):
            self.assertNotIn('crs_' + action.replace('.', '_'), tools)
            with self.assertRaisesRegex(cli.CLIError, 'Unknown action'):
                cli.validate(self.request(action))
        for action in ('connect','changes.commit','workspace.init','workspace.materialize'):
            with self.assertRaisesRegex(cli.CLIError, 'Unknown action'):
                cli.validate(self.request(action), recovery=True)

    def test_source_selection_is_internal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            working=root/'xml';working.mkdir()
            options=dict(directory=str(working),output_directory=str(root/'review'),native_source='repository')
            with self.assertRaises(cli.CLIError):
                cli.validate(self.request('changes.prepare',**options))
            from crs_tools.agent import mcp as agent_mcp
            properties = agent_mcp.tool_definitions()['crs_changes_prepare']['inputSchema']['properties']
            self.assertNotIn('native_source', properties)

    def test_form_cf_is_an_explicit_file_outside_the_xml_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            working=root/'xml';working.mkdir()
            donor=root/'compiled.cf';donor.touch()
            options=dict(directory=str(working),output_directory=str(root/'review'),form_cf=str(donor))
            original = root/'original'
            original.mkdir()
            with self.assertRaisesRegex(cli.CLIError, 'baseline_directory'):
                cli.validate(self.request('changes.prepare',**options))
            with self.assertRaisesRegex(cli.CLIError, 'ConfigDumpInfo'):
                cli.validate(self.request('changes.prepare', **options,baseline_directory=str(original)))
            (original/'ConfigDumpInfo.xml').touch()
            parsed=cli.validate(self.request('changes.prepare',**options,baseline_directory=str(original)))
            self.assertEqual(parsed['params']['form_cf'],str(donor.resolve()))
            addressed=cli.validate(self.request('changes.prepare',**options,object_id=OID,expected_version=1))
            self.assertEqual(addressed['params']['form_cf'],str(donor.resolve()))
            nested=working/'compiled.cf';nested.touch()
            with self.assertRaisesRegex(cli.CLIError,'outside the XML working directory'):
                cli.validate(self.request('changes.prepare',**dict(options,form_cf=str(nested))))
            resource=dict(directory=str(working),output_directory=str(root/'review'),resource_cf=str(donor))
            parsed=cli.validate(self.request('changes.prepare',**resource,object_id=OID,expected_version=1))
            self.assertEqual(parsed['params']['resource_cf'],str(donor.resolve()))
            parsed=cli.validate(self.request('changes.prepare',**resource,baseline_directory=str(original)))
            self.assertEqual(parsed['params']['resource_cf'],str(donor.resolve()))

    def test_recovery_can_use_a_named_profile_offline_without_password_or_oscript(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'config.json'
            profile=dict(url='tcp://localhost/repo',platform='8.5.1.1529',username='reader',
                         password_env='CRS_OFFLINE_UNSET',cache_directory='cache')
            path.write_text(json.dumps(dict(schema=1,repositories=dict(lab=profile),runtime=dict(oscript='missing.exe'))))
            with mock.patch.dict(os.environ,{},clear=True):
                for action in cli.RECOVERY_ACTIONS:
                    result=cli.configuration(path,'lab',action,{})
                    self.assertEqual(result['cache_directory'],str(Path(temporary)/'cache'))
                with self.assertRaisesRegex(cli.CLIError,'password'):cli.configuration(path,'lab','connect',{})

    def test_addressed_module_preparation_requires_a_baseline_hash_and_pins_target_file(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);source=folder/'Module.bsl';source.write_bytes('текст\r\n'.encode('utf-8-sig'))
            params=dict(object_id=OID,module_path='Ext/Module.bsl',source_file=str(source),output_directory=str(folder/'review'))
            with self.assertRaises(cli.CLIError):cli.validate(self.request('modules.prepare',**params))
            request=cli.validate(self.request('modules.prepare',expected_source_sha256='0'*64,**params))
            cli.load_module_source(request,{})
            self.assertEqual(request['params']['module_text'],'текст\r\n')
            source.write_text('changed',encoding='utf-8')
            result=dict(plan=dict(after_sha256=hashlib.sha256('текст\r\n'.encode('utf-8')).hexdigest()))
            with self.assertRaisesRegex(cli.CLIError,'changed during preparation'):cli.enrich(request,result,{})

    def test_profile_limits_are_validated_and_module_source_uses_profile_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);source=folder/'module.bsl';source.write_bytes(b'12345678')
            request=cli.validate(self.request('modules.prepare',object_id=OID,module_path='Ext/Module.bsl',source_file=str(source),expected_source_sha256='0'*64,output_directory=str(folder/'out')))
            with self.assertRaisesRegex(cli.CLIError,'module_bytes'):cli.load_module_source(request,dict(limits=dict(module_bytes=4)))
            cli.load_module_source(request,dict(limits=dict(module_bytes=16)))
            self.assertEqual(request['params']['module_text'],'12345678')
            exe=folder/'runtime.exe';exe.touch();config=folder/'config.json'
            settings=dict(schema=1,repositories=dict(lab=dict(url='tcp://localhost/repo',platform='8.5.1.1529',username='reader',password_env='CRS_PROFILE_TEST',limits=dict(message_bytes=1024))),runtime=dict(oscript=str(exe)))
            config.write_text(json.dumps(settings),encoding='utf-8')
            with mock.patch.dict(os.environ,CRS_PROFILE_TEST=''):
                self.assertEqual(cli.configuration(config,'lab','connect',{})['limits']['message_bytes'],1024)
                settings['repositories']['lab']['limits']['message_bytes']=True;config.write_text(json.dumps(settings),encoding='utf-8')
                with self.assertRaisesRegex(cli.CLIError,'resource limits'):cli.configuration(config,'lab','connect',{})

    def test_duplicate_keys_and_nonfinite_values_are_not_accepted(self):
        for raw in (b'{"schema":1,"schema":2}', b'{"x":NaN}', b'\xff'):
            with self.assertRaises(cli.CLIError):cli.load_json(raw)

    def test_profile_operation_timeout_is_validated(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);exe=folder/'oscript.exe';exe.touch();config=folder/'config.json'
            profile=dict(url='tcp://localhost/repo',platform='8.5.1.1529',username='reader',password_env='CRS_PROFILE_TEST')
            settings=dict(schema=1,repositories=dict(lab=profile),runtime=dict(oscript=str(exe)))
            with mock.patch.dict(os.environ,CRS_PROFILE_TEST=''):
                for name in ('operation_timeout_seconds','compiler_timeout_seconds'):
                    for value in (3600,True,0,-1,86401,1.5,'3600'):
                        profile[name]=value;config.write_text(json.dumps(settings),encoding='utf-8')
                        if value==3600:
                            self.assertEqual(cli.configuration(config,'lab','connect',{})[name],value)
                        else:
                            with self.assertRaisesRegex(cli.CLIError,name):cli.configuration(config,'lab','connect',{})
                    del profile[name]

    def test_actions_do_not_expose_unreviewed_configuration_commit_or_capture(self):
        for action in ('commit','objects.capture','users.execute','arbitrary_method'):
            with self.assertRaises(cli.CLIError):cli.validate(self.request(action))

    def test_schema_and_unknown_params_are_strict(self):
        for request in (dict(schema=True,action='connect',profile='lab'),self.request('connect',password='secret'),self.request('objects.search',limit=True),self.request('objects.read',object_id=ZERO)):
            with self.assertRaises(cli.CLIError):cli.validate(request)

    def test_declaration_only_uses_addressed_xml(self):
        selected=cli.validate(self.request('objects.read',object_id=OID,declaration_only=True))
        self.assertEqual(selected['params']['format'],'xml')
        self.assertTrue(selected['params']['scoped'])
        for params in (dict(declaration_only='true'),dict(declaration_only=True,format='native')):
            with self.assertRaisesRegex(cli.CLIError,'declaration_only'):
                cli.validate(self.request('objects.read',object_id=OID,**params))

    def test_user_creation_defaults_to_read_only_and_plan_does_not_execute(self):
        r=cli.validate(self.request('users.plan',operation='create',name='bot',password_env='NOT_REQUIRED_FOR_PLAN'))
        self.assertEqual(r['params']['role'],'read_only');self.assertNotIn('execute',r['params'])

    def test_user_application_requires_explicit_execution_and_expected_state(self):
        for params in (dict(operation='delete',user_id=OID),dict(operation='delete',user_id=OID,execute=True),dict(operation='delete',user_id=OID,execute=True,expected=dict(id=OID,name='bot',role='admin',deleted='false'))):
            with self.assertRaises(cli.CLIError):cli.validate(self.request('users.apply',**params))
        expected=dict(id=OID,name='bot',role='read_only',rights='0',deleted=False)
        cli.validate(self.request('users.apply',operation='delete',user_id=OID,execute=True,expected=expected))

    def test_user_password_sources(self):
        create = dict(operation='create', name='bot')
        self.assertTrue(cli.validate(self.request('users.plan', **create))['params']['password_prompt'])
        for args in (dict(create, password_prompt=True, password_env='SYNTHETIC'),
                     dict(create, password_prompt=False), dict(create, password_prompt='text'),
                     dict(operation='delete', user_id=OID, password_prompt=True),
                     dict(operation='restore', user_id=OID, password_prompt=True)):
            with self.assertRaises(cli.CLIError):
                cli.validate(self.request('users.plan', **args))

    def test_unknown_roles_and_password_fields_are_not_forwarded(self):
        for changes in (dict(role='administrator'),dict(password='plaintext'),dict(password_hash='hash')):
            with self.assertRaises(cli.CLIError):cli.validate(self.request('users.plan',operation='update',user_id=OID,**changes))

    def test_output_must_not_overlap_xml_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            for output in (folder,folder/'nested'):
                with self.assertRaises(cli.CLIError):cli.validate(self.request('changes.prepare',directory=str(folder),output_directory=str(output)))

    def test_complete_review_compares_a_swapped_module_to_its_own_source(self):
        import hashlib
        from crs_tools.exports import configuration_export as export
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'before';right=root/'after';out=root/'out'
            for directory in (left,right,out):directory.mkdir()
            a,b='first.bsl','second.bsl'
            (left/a).write_bytes(b'first\n')
            (left/b).write_bytes(b'second\n')
            (right/a).write_bytes(b'second\n')
            (right/b).write_bytes(b'second\n')
            result=cli.enrich(self.request('changes.prepare',directory=str(right),output_directory=str(out)),
                dict(has_changes=True,baseline_directory=str(left),plan=dict(renamed_paths={a:b,b:a},
                    target_fingerprint=export.fingerprint(export.index_files(right)),
                    baseline_fingerprint=export.fingerprint(export.index_files(left)))),{})
            first,second=result['files']
            self.assertEqual((first['action'],first['previous_path'],first['content_changed']),('rename',b,False))
            self.assertEqual((second['action'],second['previous_path'],second['content_changed']),('rename',a,True))
            diff=(out/'plan.diff').read_bytes()
            self.assertEqual(hashlib.sha256(diff).hexdigest(),result['diff_sha256'])
            self.assertIn(b'--- before/first.bsl\n+++ after/second.bsl\n',diff)
            self.assertIn(b'-first\n+second\n',diff)
            self.assertNotIn(b'Empty file',diff)

    def test_complete_review_replaces_a_deleted_binary_with_an_edited_move(self):
        from crs_tools.agent import reports as reports
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            before={'a.bin':b'\x00a','b.bin':b'\x00b'}
            result=reports.complete_diff(folder,before,{'b.bin':before['b.bin']},moves={'a.bin':'b.bin'})
            deleted,moved=result['files']
            self.assertEqual((deleted['path'],deleted['action']),('b.bin','delete'))
            self.assertEqual((moved['previous_path'],moved['path'],moved['action']),('a.bin','b.bin','rename'))
            self.assertTrue(moved['content_changed'])
            self.assertTrue(moved['binary'])
            diff=(folder/'plan.diff').read_bytes()
            self.assertIn(b'Binary file b.bin delete',diff)
            self.assertIn(b'Binary file b.bin modify',diff)
            self.assertNotIn(b'\x00',diff)

    def test_complete_review_shows_both_sides_of_an_identical_module_replacement(self):
        from crs_tools.exports import configuration_export as export
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'before';right=root/'after';out=root/'out'
            name='Catalogs/Owner/Commands/Example/Ext/CommandModule.bsl'
            out.mkdir()
            for directory in (left,right):
                (directory/name).parent.mkdir(parents=True)
                (directory/name).write_bytes(b'// same\n')
            result=cli.enrich(self.request('changes.prepare',directory=str(right),output_directory=str(out)),
                dict(has_changes=True,baseline_directory=str(left),plan=dict(replaced_paths=[name],
                    target_fingerprint=export.fingerprint(export.index_files(right)),
                    baseline_fingerprint=export.fingerprint(export.index_files(left)))),{})
            self.assertEqual([(row['path'],row['action']) for row in result['files']],[(name,'delete'),(name,'create')])
            self.assertIn(b'-// same\n',(out/'plan.diff').read_bytes())
            self.assertIn(b'+// same\n',(out/'plan.diff').read_bytes())

    def test_native_notes_follow_complete_stream_outputs_and_actual_move_origins(self):
        from crs_tools.agent import reports as reports
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            before={'a.txt':b'first','b.txt':b'second','c.txt':b'stable','d.txt':b'before'}
            after={'b.txt':b'first','c.txt':b'stable','d.txt':b'after'}
            report=reports.complete_diff(folder,before,after,moves={'a.txt':'b.txt'},
                native_outputs={'moved':['b.txt'],'bundle':['c.txt','d.txt']})
            self.assertEqual([row['native_record'] for row in report['files'] if 'native_record' in row],['moved'])
            self.assertEqual([(row['action'],row['path']) for row in report['files']],
                             [('delete','b.txt'),('rename','b.txt'),('modify','d.txt')])
            self.assertFalse(report['files'][1]['content_changed'])
            self.assertNotIn('native_record',report['files'][0])

    def test_complete_review_rejects_missing_or_ambiguous_origins(self):
        from crs_tools.agent import reports as reports
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            for moves in ({'a':'c','b':'c'},{'missing':'c'}):
                with self.assertRaisesRegex(ValueError,'verified file moves'):
                    reports.complete_diff(folder,{'a':b'a','b':b'b'},{'c':b'b'},moves=moves)
                self.assertFalse((folder/'plan.diff').exists())

    def test_complete_review_spills_a_large_diff_with_one_shared_preview_budget(self):
        from crs_tools.agent import reports as reports
        from crs_tools.exports import configuration_export as export
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'before';right=root/'after';out=root/'out'
            for directory in (left,right,out):directory.mkdir()
            for i in range(168):
                (right/f'{i:03}.bsl').write_bytes(b'x'*201000+b'\n')
            (right/'binary.bin').write_bytes(b'\x00\x01')
            (right/'empty.bsl').write_bytes(b'')
            result=cli.enrich(self.request('changes.prepare',directory=str(right),output_directory=str(out)),
                dict(has_changes=True,baseline_directory=str(left),plan=dict(
                    target_fingerprint=export.fingerprint(export.index_files(right)),
                    baseline_fingerprint=export.fingerprint(export.index_files(left)))),{})
            diff=out/'plan.diff'
            self.assertGreater(diff.stat().st_size,cli.MAX_RESULT_BYTES)
            self.assertEqual(result['diff_sha256'],resource_limits.file_digest(diff))
            self.assertEqual(sum(len(row.get('diff','')) for row in result['files']),reports.DIFF_PREVIEW_CHARS)
            self.assertTrue(result['files'][-2]['binary'])
            with diff.open('rb') as stream:
                stream.seek(-75,2)
                self.assertIn(b'Empty file empty.bsl create',stream.read())
            self.assertLess((out/'review.json').stat().st_size,reports.INLINE_RESULT_BYTES)

    def test_complete_review_seals_one_note_for_a_native_only_compound_record(self):
        from crs_tools.exports import configuration_export as export
        from crs_tools.changes import object_changes

        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'before';right=root/'after';out=root/'out'
            out.mkdir()
            form='CommonForms/Example/Ext/Form.xml'
            module='CommonForms/Example/Ext/Form/Module.bsl'
            for directory in (left,right):
                (directory/form).parent.mkdir(parents=True,exist_ok=True)
                (directory/module).parent.mkdir(parents=True,exist_ok=True)
                (directory/form).write_bytes(b'<Form/>')
                (directory/module).write_bytes(b'// Fixture module\r\n')
            key=OID+'.0'
            before,after=(export.index_files(directory) for directory in (left,right))
            bindings={form:key,module:key}
            note=object_changes.native_file_changes(bindings,{key},lambda name:export.file_equal(name,before,after))
            self.assertEqual(note,{form:key})
            result=cli.enrich(self.request('changes.prepare',directory=str(right),output_directory=str(out)),
                dict(has_changes=True,baseline_directory=str(left),native_file_changes=note,
                     plan=dict(target_fingerprint=export.fingerprint(after),baseline_fingerprint=export.fingerprint(before))),{})
            diff=out/'plan.diff'
            self.assertEqual(diff.read_text(encoding='utf-8'),'Native record changed: '+form+' ['+key+']\n')
            self.assertEqual(result['diff_sha256'],resource_limits.file_digest(diff))
            self.assertEqual(result['files'],[dict(path=form,action='modify',native_record=key)])

            (right/module).write_bytes(b'// Fixture module edit\r\n')
            after=export.index_files(right)
            self.assertFalse(object_changes.native_file_changes(bindings,{key},lambda name:export.file_equal(name,before,after)))

    def test_large_status_keeps_readback_and_full_file(self):
        from crs_tools.agent import reports as reports
        with tempfile.TemporaryDirectory() as temporary:
            row=dict(repository_version='v2',version=2,descriptors_match=True,matched_ids=[OID]*60,
                     missing_ids=[],different_ids=[],remaining_removed_ids=[])
            result=dict(attempted=True,automatic_retry=False,observed=dict(postconditions=row))
            with mock.patch.object(reports,'INLINE_RESULT_BYTES',1000):
                summary=reports.compact_result('changes.status',result,{},dict(state_directory=temporary))
            self.assertTrue(summary['summary_only'])
            self.assertTrue(summary['observed']['postconditions']['descriptors_match'])
            self.assertEqual(summary['observed']['postconditions']['matched_ids_count'],60)
            self.assertEqual(json.loads(Path(summary['result_file']).read_text('utf-8')),result)

    def test_search_uses_current_descriptors_full_names_and_pagination(self):
        from crs_tools.metadata import metadata_identifiers
        ids={v:k for k,v in metadata_identifiers.class_labels().items()};root=OID;owner=str(uuid.uuid4());form=str(uuid.uuid4());removed=str(uuid.uuid4())
        def row(oid,kind,name,parent,deleted=False):return dict(id=oid,class_id=ids[kind],name=name,parent_id=parent,owner_id=ZERO,version=5,own_version=1,deleted=deleted)
        data=dict(repository_version='v',objects=[row(root,'Configuration','Config',ZERO),row(owner,'Catalog','Products',root),row(form,'CatalogForm','ItemForm',owner),row(removed,'Catalog','OldProducts',root,True)])
        request=cli.validate(self.request('objects.search',query='products',limit=1))
        result=cli.enrich(request,data,{})
        self.assertEqual(result['total'],2);self.assertEqual(result['next_offset'],1);self.assertEqual(result['objects'][0]['full_name'],'Catalog.Products')
        request['params']['offset']=1;result=cli.enrich(request,data,{})
        self.assertEqual(result['objects'][0]['full_name'],'Catalog.Products.Form.ItemForm')

    def test_user_routes_ignore_legacy_onescript_paths(self):
        profile = dict(url='tcp://localhost:1542/test', platform='8.5.1.1529',
                       username='reader', password_env='CLI_TEST_SECRET', operation_timeout_seconds=7200)
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, CLI_TEST_SECRET='secret'):
            path = Path(temporary)/'config.json'
            path.write_text(json.dumps(dict(schema=1, repositories=dict(lab=profile),
                runtime=dict(oscript='missing.exe', module_path='missing'))), encoding='utf-8')
            for action in ('users.list', 'users.plan', 'users.apply'):
                config = cli.configuration(path, 'lab', action, {})
                self.assertNotIn('oscript', config)
                self.assertNotIn('module_path', config)
                self.assertEqual(config['repository'], 'test')
                self.assertEqual(config['operation_timeout_seconds'], 7200)

    def test_disk_space_preparation_error_has_a_safe_public_message(self):
        from crs_tools.workspace import repository_baseline
        from crs_tools.repository.repository_connection import RepositorySession
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(RepositorySession,'authenticate'), \
                mock.patch.dict(os.environ, CRS_PREPARE_TEST_PASSWORD=''):
            config=dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529',
                        username='reader', password_env='CRS_PREPARE_TEST_PASSWORD')
            for error in (ValueError('Insufficient disk space for decoded storage: PRIVATE'),
                          OSError(errno.ENOSPC,'Failed to write PRIVATE')):
                with self.subTest(error=type(error).__name__), \
                        mock.patch.object(repository_baseline,'initialize_workspace',side_effect=error):
                    with self.assertRaises(cli.CLIError) as caught:
                        cli.backend(self.request('workspace.init',directory=temporary),config)
                    self.assertEqual(caught.exception.code,'insufficient_disk_space')
                    self.assertIn('Insufficient disk space',str(caught.exception))
                    self.assertNotIn('PRIVATE',str(caught.exception))

    def test_workspace_init_distinguishes_local_conflict_from_unsupported_delta(self):
        from crs_tools.workspace import repository_baseline, partial_delta
        from crs_tools.changes import partial_refresh
        from crs_tools.repository.repository_connection import RepositorySession
        config=dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529', cache_directory='test',
                    username='reader', password_env='CRS_PREPARE_TEST_PASSWORD')
        errors=[(partial_refresh.WorkspaceConflict(['Ext/Module.bsl']), 'workspace_conflict', 'Ext/Module.bsl'),
                (partial_delta.UnsupportedDelta('Native body changed'), 'workspace_delta_unsupported', 'Native body')]
        for error, code, detail in errors:
            with self.subTest(code=code), mock.patch.object(RepositorySession,'authenticate'), \
                    mock.patch.dict(os.environ, CRS_PREPARE_TEST_PASSWORD=''), \
                    mock.patch.object(repository_baseline,'initialize_workspace',side_effect=error):
                with self.assertRaises(cli.CLIError) as caught:
                    cli.backend(self.request('workspace.init',directory='working',allow_partial=True),config)
                self.assertEqual(caught.exception.code,code)
                self.assertIn(detail,str(caught.exception))

    def test_workspace_init_reuse_skips_graph_and_compiler(self):
        from crs_tools.workspace import repository_baseline
        from crs_tools.compiler import ibcmd_runtime

        repository = mock.Mock()
        version = str(uuid.uuid4())
        repository.session.version.return_value = version
        repository.session.platform = '8.3.27.1936'
        repository.repository_id.return_value = str(uuid.uuid4())
        baseline = dict(reused=True, baseline_id='a'*32)
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(repository_baseline, 'reuse_current', return_value=baseline), \
                mock.patch.object(ibcmd_runtime, 'require') as require:
            result = repository_baseline.initialize_workspace(repository, dict(directory=temporary), dict(cache_directory=temporary))
        self.assertTrue(result['reused'])
        self.assertEqual(result['baseline_id'], baseline['baseline_id'])
        repository.check_version.assert_called_once_with(version)
        repository.context_graph.assert_not_called()
        require.assert_not_called()

    def test_workspace_init_uses_existing_export_path_for_new_baseline(self):
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.compiler import ibcmd_runtime

        repository = mock.Mock()
        version = str(uuid.uuid4())
        repository.session.version.return_value = version
        repository.session.platform = '8.3.27.1936'
        repository.repository_id.return_value = str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(repository_baseline, 'reuse_current', return_value=None), \
                mock.patch.object(ibcmd_runtime, 'require') as require, \
                mock.patch.object(repository_cache, 'refresh', return_value=(None, {'generation': 'b'*32}, None)) as refresh, \
                mock.patch.object(repository_baseline, 'initialize',
                                  return_value={'baseline_id': 'a'*32}) as export:
            config = dict(cache_directory=temporary, ibcmd='compiler')
            result = repository_baseline.initialize_workspace(repository, dict(directory=temporary, allow_partial=True), config)
        self.assertFalse(result['reused'])
        require.assert_called_once_with('compiler')
        refresh.assert_called_once_with(repository, temporary, binding=dict(repository_version=version,
            repository_id=repository.repository_id.return_value, platform=repository.session.platform))
        repository.check_version.assert_called_once_with(version)
        self.assertTrue(export.call_args.args[0]['allow_partial'])
        self.assertEqual(export.call_args.args[0]['generation'], 'b'*32)

    def test_workspace_init_refreshes_existing_cache_by_delta_in_both_modes(self):
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.compiler import ibcmd_runtime

        repository = mock.Mock()
        binding = dict(repository_version=str(uuid.uuid4()), repository_id=str(uuid.uuid4()),
                       platform='8.5.1.1529')
        repository.session.version.return_value = binding['repository_version']
        repository.repository_id.return_value = binding['repository_id']
        repository.session.platform = binding['platform']
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(repository_baseline,'reuse_current',return_value=None), \
                mock.patch.object(ibcmd_runtime,'require'), \
                mock.patch.object(repository_cache,'refresh') as full_refresh, \
                mock.patch.object(repository_cache,'refresh_delta',
                                  return_value={'generation':'b'*32}) as delta, \
                mock.patch.object(repository_baseline,'initialize',
                                  return_value={'baseline_id':'a'*32}) as export:
            path = Path(temporary).resolve()
            (path/'current.json').touch()
            config = dict(cache_directory=temporary, ibcmd='compiler')
            for allow_partial in (False, True):
                result = repository_baseline.initialize_workspace(
                    repository, dict(directory=temporary, allow_partial=allow_partial), config)
                self.assertFalse(result['reused'])
                delta.assert_called_with(repository,path,binding=binding)
                self.assertEqual(export.call_args.args[0]['generation'],'b'*32)
                self.assertEqual(export.call_args.args[0]['allow_partial'],allow_partial)
            delta.side_effect=ValueError('Cache base revision is absent')
            export.reset_mock()
            with self.assertRaisesRegex(ValueError,'Cache base revision is absent'):
                repository_baseline.initialize_workspace(repository, dict(directory=temporary), config)
            export.assert_not_called()
            full_refresh.assert_not_called()
            with mock.patch('crs_tools.cache.shared_native.refresh', return_value={'generation':'c'*32}) as shared:
                repository_baseline.initialize_workspace(repository, dict(directory=temporary),
                                                         dict(config, shared_native_directory='pool'))
                shared.assert_called_once_with(repository,path,'pool',binding=binding,materialize=True,temporary_cf=False)
                self.assertEqual(export.call_args.args[0]['generation'],'c'*32)
                sync = dict(environment='dev', source_directory=path/'src', git_directory=path/'xml.git')
                repository_baseline.initialize_workspace(repository, {},
                    dict(config, shared_native_directory='pool', environment_sync=sync))
                shared.assert_called_with(repository,path,'pool',binding=binding,materialize=True,temporary_cf=True)

    def test_help_and_invalid_input_are_single_json_from_any_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            for args,raw,expected in [(['--help'],b'',True),(['--config','missing'],b'{"schema":true}',False),(['--unknown'],b'',False)]:
                p=subprocess.run([sys.executable,str(cli.ROOT/'tools/crs.py'),*args],input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=temporary)
                result=json.loads(p.stdout);self.assertEqual(result['ok'],expected);self.assertEqual(p.returncode,0 if expected else 1);self.assertEqual(p.stderr,b'')


if __name__=='__main__':unittest.main()
