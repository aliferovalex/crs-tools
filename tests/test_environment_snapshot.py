"""Real Git checks for independent repository versions and safe snapshot refresh."""
import json
import os
from hashlib import sha256
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.agent import cli
from crs_tools.workspace import sync as agent_sync
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace.tasks import worktree as agent_worktree
from crs_tools.ibcmd import Driver
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import git_baseline
from crs_tools.workspace import environment_sources
from crs_tools.workspace.git_repository import Git


@unittest.skipUnless(shutil.which('git'), 'Git is required')
class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.git = Git(self.work / 'xml.git', 'storage/test')
        self.git.initialize()
        self.main = self.make('primary', 9)
        self.extra = self.make('extra', 2, 'Расширение')

    def test_git_source_keeps_the_pinned_component_after_branch_advances(self):
        first = snapshot.publish(self.git, 'test', [self.main, self.extra], expected=None)
        row = snapshot.read_snapshot(self.git, first, 'test')['src/cf']
        pin = dict(directory=str(self.git.directory), environment='test', commit=first,
                   tree=row['tree'], index_sha256=row['index_sha256'])
        manifest = {key: row[key] for key in ('platform', 'repository_id', 'repository_version', 'root_id')}
        manifest.update(workspace_layout='git', kind=row['coverage'], file_count=row['files'], git_xml=pin)
        updated = self.make('primary', 10)
        head = snapshot.publish(self.git, 'test', [updated, self.extra], expected=first)
        self.assertEqual(self.git.head(), head)
        self.assertNotEqual(head, first)
        source = git_baseline.Source(manifest)
        self.assertEqual(source.inventory(), self.main[2])
        name = next(path for path in self.main[2] if path.endswith('.bsl'))
        self.assertEqual(source.blob(name), (self.main[1] / name).read_bytes())
        self.assertNotEqual(source.blob(name), (updated[1] / name).read_bytes())
        with self.assertRaisesRegex(ValueError, 'component differs'):
            git_baseline.Source(dict(manifest, git_xml=dict(pin, commit=head)))

    def make(self, profile, number, extension=None, coverage='complete', keep=True):
        folder = self.work / (profile + str(number))
        folder.mkdir(exist_ok=True)
        def identity(token):
            return str(uuid.uuid5(uuid.NAMESPACE_URL, profile + token))
        binding = dict(root_id=identity('root'), repository_id=identity('repo'),
                       repository_version=identity(str(number)), platform='8.3.27.1936')
        raw = f'<MetaDataObject><Configuration uuid="{binding["root_id"]}"/></MetaDataObject>'
        data = {'Configuration.xml': raw.encode()}
        if keep:
            data['CommonModules/Имя модуля/Ext/Module.bsl'] = f'// {number}\r\n'.encode()
        files = {}
        for name, value in data.items():
            path = folder / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(value)
            files[name] = dict(bytes=len(value), sha256=sha256(value).hexdigest())
        return git_baseline.component(profile=profile, endpoint='tcp://localhost:1542/' + profile,
                                  number=number, binding=binding, directory=folder, files=files,
                                  extension=extension, coverage=coverage)

    def publish(self, *sources, **kwargs):
        return snapshot.publish(self.git, 'test', sources, **kwargs)

    def registry(self, *sources):
        config = self.work / 'registry.json'
        profiles = {r['profile']: dict(url=r['endpoint'], platform=r['platform']) for r, _, _ in sources}
        extra = {r['path'].split('/')[-1]: r['profile'] for r, _, _ in sources if r['kind'] == 'cfe'}
        entry = dict(git_directory='xml.git', configuration='primary', extensions=extra)
        document = dict(schema=1, environments=dict(test=entry), repositories=profiles)
        return agent_environment.settings(document, config, 'test')

    def test_storage_combines_environments_once_without_server_access(self):
        from crs_tools.agent import mcp as agent_mcp
        self.publish(self.main, self.extra, expected=None)
        env = self.registry(self.main,self.extra)
        doc = env['document']
        doc['environments']['test']['source_directory'] = 'test/src'
        doc['environments']['second'] = dict(doc['environments']['test'],source_directory='second/src')
        doc['environments']['other'] = dict(doc['environments']['test'],git_directory='other.git')
        for name in ['test','second']:
            folder = self.work/name/'src'/'cf'
            folder.mkdir(parents=True)
            if name == 'test':
                (folder/'sample').write_bytes(b'abc'*4000)
            else:
                os.link(self.work/'test/src/cf/sample',folder/'sample')
        env['config_path'].write_text(json.dumps(doc))
        runner = agent_mcp.CLIRunner(env['config_path'],self.work)
        def inspect(**params):
            response = runner(dict(schema=1,action='workspace.storage',profile='test',params=params))
            self.assertTrue(response['ok'],response)
            return response['result']
        project = inspect()
        selected = inspect(scope='environment')
        self.assertEqual(project['status'],'measured')
        self.assertEqual(project['unique_files'],selected['unique_files'])
        self.assertEqual(project['logical_bytes']-selected['logical_bytes'],12000)
        self.assertEqual(project['allocated_bytes'],selected['allocated_bytes'])
        self.assertGreater(project['repeated_bytes'],0)
        self.assertFalse(any(row['component'].startswith('other/') for row in project['components']))

    def test_frozen_selection_reads_one_batch_before_projection(self):
        from crs_tools.agent import indexed as agent_indexed
        from crs_tools.workspace import rlm_workspace
        files = {'A[1].xml': b'old', 'A1.xml': b'other', 'Имя с пробелом/Модуль.bsl': b'original'}
        tree = self.git.tree(files)
        source = git_baseline.Tree(self.git, tree)
        del files['A1.xml']
        self.publish(self.main, self.extra, expected=None)
        rows = {k:dict(bytes=len(v), sha256=sha256(v).hexdigest()) for k,v in files.items()}
        projected = self.work/'project'
        with patch.object(self.git, 'command', wraps=self.git.command) as calls:
            agent_indexed._project_files(source, projected, rows)
        self.assertEqual([call.args[0] for call in calls.call_args_list], ['--literal-pathspecs', 'cat-file'])
        self.assertEqual({p.relative_to(projected).as_posix():p.read_bytes()
                          for p in projected.rglob('*') if p.is_file()}, files)
        with self.assertRaisesRegex(ValueError, 'selection'):
            source.read_files(dict(rows, missing=rows['A[1].xml']), self.fail)
        for field, value in [('bytes', 22), ('sha256', '0'*64)]:
            wrong = dict(rows)
            wrong['A[1].xml'] = dict(rows['A[1].xml'], **{field:value})
            state = self.work/'state.json'
            target = self.work/'target'
            new = dict(files={k:v['sha256'] for k,v in wrong.items()})
            with self.assertRaisesRegex(ValueError, 'Frozen source file'):
                rlm_workspace.project(source, target, wrong, {}, state, new, dict(status='ready', files={}))
            self.assertFalse(target.exists() or state.exists())

    def test_long_literal_selection_preserves_all_paths(self):
        paths = ['Long/' + str(i) + 'Я'*64 + '.xml' for i in range(220)]
        tree = self.git.tree({paths[0]:b'a', paths[-1]:b'b', 'outside.xml':b'c'})
        with patch.object(self.git, 'command', wraps=self.git.command) as calls:
            entries = self.git.entries(tree, paths)
        self.assertGreater(len(calls.call_args_list), 1)
        self.assertEqual(self.git.blobs(entries.items()), {paths[0]:b'a',paths[-1]:b'b'})
        self.assertFalse(self.git.entries(tree, []))

    def test_environment_checkout_preserves_edits_and_retries_index_transition(self):
        start = self.publish(self.main, self.extra, expected=None)
        end = self.publish(self.main, self.make('extra', 3, 'Расширение'), expected=start)
        root = self.work/'managed'
        self.git.execute('worktree','add','--detach',root,start)
        def run(*args):
            return self.git.execute(*args,worktree=root).stdout.strip()
        run('config','extensions.worktreeConfig','true')
        run('config','--worktree','core.bare','false')
        run('config','--worktree','crs.environment','test')
        before = dict(environment='test',commit=start,status='ready')
        pending = dict(before,commit=end,status='pending',worktree_base=start)
        def check():
            return environment_sources._checkout(self.git,root,'test',before,end)
        self.assertEqual(check(),start)
        path = root/snapshot.MANIFEST
        raw = path.read_bytes()
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'edited'):
            check()
        run('add',snapshot.MANIFEST)
        with self.assertRaisesRegex(ValueError,'staged'):
            check()
        path.write_bytes(raw)
        run('add',snapshot.MANIFEST)
        run('switch','-c','codex/isolated')
        with self.assertRaisesRegex(ValueError,'branch'):
            check()
        run('switch','--detach',start)
        # Simulate file projection followed by a crash after the index update.
        run('restore','--source='+end,'--worktree','--','src')
        run('read-tree','-i','-m',start,end)
        for _ in range(2):
            environment_sources._advance_checkout(self.git,root,pending,end)
            self.assertEqual(run('rev-parse','HEAD').decode(),end)
            self.assertEqual(run('status','--porcelain'),b'')
        self.assertEqual(self.git.head(),end)

    def test_bootstrap_publishes_without_rlm_and_reuses_clean_probe(self):
        from crs_tools.onboarding import bootstrap as launch
        from crs_tools.cache import repository_cache
        from crs_tools.workspace import baseline_publication
        from crs_tools.formats import xml_namespaces
        config = self.registry(self.main, self.extra)
        document = config['document']
        entry = document['environments']['test']
        entry.update(source_directory='test/src', git_directory='first.git')
        for row in document['repositories'].values():
            row.update(username='test', password_env='TEST_ENV_SECRET')
        document['repositories']['primary'].update(cache_directory='test/cache', sync_environment='test')
        # Native CFE projection may complete without invoking a platform tool.
        document['runtime'] = {}
        path = config['config_path']
        path.write_text(json.dumps(document))
        with self.assertRaises(ValueError):
            launch.bootstrap(path, {'test': []})
        self.assertFalse((self.work/'first.git').exists())
        key, folder, files = self.main
        oid = str(uuid.uuid4())
        language = 'Languages/English.xml'
        data = (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><Language uuid="{oid}">'
                '<Properties><Name>English</Name></Properties></Language></MetaDataObject>').encode()
        (folder/language).parent.mkdir()
        (folder/language).write_bytes(data)
        files[language] = dict(bytes=len(data), sha256=sha256(data).hexdigest())
        key.update(files=len(files), index_sha256=snapshot.index_hash(files))
        current = dict(key, schema=1, baseline_id='a'*32, cache_generation='b'*32, working_directory=None)
        cache = self.work/'test/cache'
        calls = []
        sources = {'primary': self.main, 'extra': self.extra}

        def publish_basis():
            local = repository_cache.Cache(cache)
            with local.locked():
                baseline_publication.publish(local, cache/'baselines'/current['baseline_id'], current)

        def backend(request, settings):
            action = request['action']
            calls.append(action)
            if action == 'workspace.init':
                (cache/'baselines'/current['baseline_id']).mkdir(parents=True)
                shutil.copytree(folder, cache/'baselines'/current['baseline_id']/'xml')
                publish_basis()
                return dict(current)
            if action == 'objects.read':
                self.assertEqual(request['params'], dict(object_id=oid, format='native'))
                return dict(description=dict(id=oid, deleted=False), native=dict(data=True),
                            repository_version=key['repository_version'])
            self.assertEqual(action, 'workspace.sync')
            source = sources[request['profile']]
            if 'target' in request['params']:
                calls.append('export')
                return source, {}
            return self.heads(source)[request['profile']]

        def run():
            return launch.bootstrap(path, {'test': list(entry['extensions'])})['environments'][0]

        git = Git(self.work/'first.git', 'storage/test')
        with patch.dict(os.environ, TEST_ENV_SECRET=''), patch.object(cli, 'python_repository_backend', backend), \
                patch('crs_tools.workspace.layers._cache', return_value=dict(status='ready', generation='b'*32)), \
                patch('crs_tools.workspace.rlm_workspace._inventory', return_value=(files, {})), \
                patch('crs_tools.workspace.rlm_workspace._run', side_effect=AssertionError('unexpected RLM')):
            # A different environment cannot connect. The next one must still finish.
            document['repositories']['other'] = dict(document['repositories']['primary'],
                sync_environment='other', cache_directory='other/cache', password_env='MISSING_BOOTSTRAP_ENV')
            document['environments']['other'] = dict(entry, configuration='other',
                extensions={}, source_directory='other/src')
            path.write_text(json.dumps(document))
            os.environ.pop('MISSING_BOOTSTRAP_ENV', None)
            batch = launch.bootstrap(path, {'other': [], 'test': list(entry['extensions'])})
            self.assertFalse(batch['ok'])
            failed, first = batch['environments']
            self.assertEqual(failed['stage'], 'settings')
            self.assertTrue(first['ready'], first)
            self.assertEqual((first['operation'], first['probe'], first['rlm']),
                             ('workspace.init', 'closed', 'not_configured'))
            self.assertEqual((self.work/'test/src/cf'/language).read_bytes(), data)
            self.assertTrue((self.work/'test/src/cfe/Расширение/Configuration.xml').is_file())
            self.assertFalse((self.work/'tasks'/first['task']).exists())
            keep = self.work/'tasks/my-task'
            keep.mkdir()
            (keep/'edit').write_bytes(b'local')
            refs = git.execute('show-ref').stdout
            with patch.object(launch, 'check_object', side_effect=ValueError('stale version')):
                self.assertEqual(run()['stage'], 'read')
            self.assertEqual(git.execute('show-ref').stdout, refs)
            second = run()
            self.assertTrue(second['ready'], second)
            self.assertEqual((second['operation'], second['probe']), ('reuse','reuse'))
            self.assertEqual(git.execute('show-ref').stdout, refs)
            self.assertEqual((keep/'edit').read_bytes(), b'local')
            current['working_directory'] = str(keep)
            publish_basis()
            old = run()
            self.assertFalse(old['ready'], old)
            self.assertEqual((old['stage'], old['next_action']), ('migration', 'workspace.init'))
            env = agent_environment.settings(document, path, 'test')
            with patch.object(agent_sync, 'finish_workspace') as cleanup:
                with self.assertRaisesRegex(cli.CLIError, 'workspace.init') as blocked:
                    launch.invoke(env, 'workspace.sync', dry_run=False, expected_commit=first['commit'])
                self.assertEqual(blocked.exception.code, 'workspace_conflict')
                cleanup.assert_not_called()
            self.assertEqual(git.execute('show-ref').stdout, refs)
            self.assertEqual((keep/'edit').read_bytes(), b'local')
            current['working_directory'] = None
            publish_basis()
            self.assertEqual(calls.count('workspace.init'), 1)
            self.assertEqual(calls.count('export'), 2)
            self.assertEqual(calls.count('objects.read'), 2)
            document['repositories']['primary']['rlm'] = dict(
                directory='test/src/cf', executable='indexer', index_directory='index')
            path.write_text(json.dumps(document))
            status = launch.invoke(agent_environment.settings(document,path,'test'), 'workspace.status')
            self.assertFalse(status['local_ready'])
            self.assertNotEqual(status['rlm']['status'], 'ready')

    def test_init_times_are_exclusive_and_local_even_after_a_failure(self):
        from crs_tools.workspace import timing

        def run():
            with timing.stage('parent'):
                with timing.stage('child'):
                    pass
            return {'commit':'pinned'}

        with patch.object(timing, 'perf_counter_ns',
                          side_effect=[v*10**9 for v in [0,1,2,4,5,8]]):
            result = timing.profile(run)
        self.assertEqual(result['timings'], dict(total_seconds=8, stages_seconds=dict(parent=2, child=2, other=4)))
        with self.assertRaises(ValueError):
            timing.profile(int,'fail')
        self.assertEqual(set(timing.profile(dict)['timings']['stages_seconds']), {'other'})
        self.assertEqual(run(), dict(commit='pinned'))

    def test_auto_sync_pins_main_and_refreshes_extension_even_on_reuse(self):
        source = self.work/'src'
        config = self.registry(self.main, self.extra)
        document = config['document']
        document['environments']['test'].update(source_directory='src')
        for row in document['repositories'].values():
            row.update(username='test', password_env='TEST_ENV_SECRET')
        document['repositories']['primary'].update(cache_directory='cache', sync_environment='test',
            auto_remove_previous_cf=True, xml_compact_interval=10,
            rlm=dict(directory='src/cf', executable='indexer', index_directory='index'))
        document['runtime'] = dict(designer=__file__)
        key = self.main[0]
        current = dict(key, baseline_id='a'*32, working_directory=str(self.work/'editable'))
        sources = {'primary': self.main, 'extra': self.extra}
        intermediate = {}
        author_flags = []

        def backend(request, settings):
            if request['action'] == 'workspace.init':
                return dict(current)
            row = sources[request['profile']]
            params = request['params']
            if 'target' in params:
                target = params['target']
                return (intermediate[target['number']] if target.get('historical') else row), {}
            head = self.heads(row)[request['profile']]
            author_flags.append(params['include_authors'])
            if not params['include_revisions']:
                head.pop('revisions')
            elif request['profile'] == 'extra':
                head['revisions'][:0] = [self.revision(step) for step in intermediate.values()]
            return head

        def run(**options):
            return cli.run_configured(dict(action='workspace.init', profile='primary', params=options), settings)

        with patch.dict(os.environ, TEST_ENV_SECRET=''), patch.object(cli, 'python_repository_backend', backend), \
                patch('crs_tools.workspace.repository_baseline.header', return_value=current), \
                patch('crs_tools.cache.cf_retention.finish', return_value=dict(status='unchanged')) as cleanup, \
                patch('crs_tools.workspace.xml_retention.finish', return_value=dict(status='unchanged')) as xml_cleanup, \
                patch('crs_tools.workspace.rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='ready')) as indexer:
            settings = cli.configuration(config['config_path'], 'primary', 'workspace.init', {}, document=document)
            env = settings['environment_sync']
            preview = cli.run_configured(dict(action='workspace.sync', profile='test', params={}), env)
            self.assertTrue(preview['dry_run'])
            self.assertEqual(author_flags, [False, False])
            author_flags.clear()
            self.assertFalse(source.exists())
            cleanup.assert_not_called()
            xml_cleanup.assert_not_called()
            initialized = run()
            self.assertTrue(author_flags and all(author_flags))
            first = initialized['sync']
            times = initialized['timings']
            stages = times['stages_seconds']
            self.assertTrue({'preview', 'baseline', 'git.publish', 'heads.recheck', 'sources',
                             'sources.cfe', 'rlm', 'cleanup'} <= stages.keys(), stages)
            self.assertAlmostEqual(sum(stages.values()), times['total_seconds'], places=4)
            self.assertTrue(all(value >= 0 for value in stages.values()))
            self.assertEqual(first['status'], 'ready', first)
            extension = str(source/'cfe'/'Расширение')
            trees = indexer.call_args.args[1]['analysis_extensions']
            self.assertEqual(set(trees), {extension})
            self.assertEqual(trees[extension], self.git.execute('rev-parse', first['commit'] +
                             ':src/cfe/Расширение').stdout.decode().strip())
            cleanup.assert_called_once_with(settings, current['baseline_id'])
            xml_cleanup.assert_called_once_with(settings, current['baseline_id'])
            cleanup.reset_mock()
            synced = cli.run_configured(dict(action='workspace.sync', profile='test', params=dict(dry_run=False)), env)
            self.assertEqual(synced['cf_cleanup']['status'], 'unchanged')
            self.assertEqual(synced['xml_cleanup']['status'], 'unchanged')
            self.assertEqual(cleanup.call_count, 1)
            self.assertEqual(first['sources']['extension_files_changed'], 2)
            target = source/'cfe'/'Расширение'/'CommonModules/Имя модуля/Ext/Module.bsl'
            self.assertEqual(target.read_bytes(), b'// 2\r\n')
            repeated = run()
            self.assertFalse(any(key.startswith('export.') for key in repeated['timings']['stages_seconds']))
            self.assertEqual(repeated['sync']['sources']['extension_files_changed'], 0)
            self.assertEqual(first['commit'], self.git.head())
            sources['extra'] = self.make('extra', 3, 'Расширение')
            target.write_bytes(b'local edit')
            cleanup.reset_mock()
            xml_cleanup.reset_mock()
            failed = run()['sync']
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['failed_stage'], 'sources')
            cleanup.assert_not_called()
            xml_cleanup.assert_not_called()
            self.assertEqual(target.read_bytes(), b'local edit')
            self.assertEqual(json.loads((source/'.crs-sources.json').read_bytes())['status'], 'pending')
            target.write_bytes(b'// 2\r\n')
            retry = run()['sync']
            self.assertFalse(retry['changed'])
            self.assertEqual(retry['status'], 'ready')
            self.assertNotEqual(trees, indexer.call_args.args[1]['analysis_extensions'])
            self.assertEqual(retry['sources']['path_counts']['src/cfe/Расширение'],
                             dict(added=0, modified=1, removed=0))
            self.assertEqual(target.read_bytes(), b'// 3\r\n')
            self.assertEqual(self.git.execute('diff', '--name-only', first['commit'], retry['commit'],
                                              '--', 'src/cf').stdout, b'')
            intermediate[4] = self.make('extra', 4, 'Расширение')
            sources['extra'] = self.make('extra', 5, 'Расширение')
            indexer.reset_mock()
            sequence = run()['sync']
            self.assertEqual([step['number'] for step in sequence['commits']], [4, 5])
            indexer.assert_called_once()
            self.assertEqual(target.read_bytes(), b'// 5\r\n')
            intermediate.clear()
            sources['extra'] = self.make('extra', 7, 'Расширение')
            merged = run(commit_mode='combined')['sync']
            self.assertEqual([step['kind'] for step in merged['commits']], ['snapshot'])
            self.assertEqual(target.read_bytes(), b'// 7\r\n')
            sources['primary'] = self.make('primary', 10)
            self.assertEqual(run()['sync']['status'], 'failed')
            self.assertEqual(self.git.head(), merged['commit'])

    def test_published_git_recovers_before_probe_with_both_commands(self):
        from crs_tools.workspace import publication_recovery as recovery, repository_baseline, layers
        from crs_tools.workspace import rlm_workspace as view
        config = self.registry(self.main, self.extra)
        root = self.work/'src'
        cache = self.work/'cache'
        cache.mkdir()
        config.update(source_directory=root, initial_cache=cache)
        main = dict(cache_directory=cache, environment_sync=config, limits={})
        generation = 'c'*32
        pointer = cache/'current.json'
        pointer.write_text(json.dumps(dict(generation=generation, state_sha256='d'*64)))
        start = None
        for kind in ('partial','complete'):
            docs = self.make('primary', 9 if not start else 10, coverage=kind)
            pin = dict(docs[0], workspace_layout='git', baseline_id=('a' if not start else 'b')*32,
                       cache_generation=generation, kind=kind, file_count=len(docs[2]))

            def before_update(target):
                self.assertEqual(self.git.head(), start)
                from crs_tools.workspace.environment_resume import Exports
                checkpoints = Exports(self.git, config, start)
                checkpoints.save(docs[0], docs, {}, None, snapshot.import_tree)
                config['checkpoint_claims'] = checkpoints.claims
                cf = snapshot.read_snapshot(self.git, target, 'test')['src/cf']
                pin.update(git_xml=dict(directory=str(self.git.directory), environment='test',
                                         commit=target, tree=cf['tree'], index_sha256=cf['index_sha256']))
                recovery.record(config, pin, start, target, 'per_revision')

            head = self.publish(docs, self.extra, expected=start, before_update=before_update)
            dispatch = Mock(side_effect=AssertionError('unexpected RPC or export'))
            params = dict(dry_run=False, expected_commit=head)
            def run(init=None):
                return agent_sync.run(config, params, None, dispatch, cli.CLIError, main=main, init_request=init)
            with patch.object(repository_baseline, 'header', return_value=pin), \
                 patch.object(repository_baseline, 'reuse_current', side_effect=lambda *a, **k:dict(pin)), \
                 patch.object(view, '_inventory', return_value=(docs[2], {})), \
                 patch.object(environment_sources.baseline_publication, 'pin_git') as bind:
                with self.assertRaisesRegex(cli.CLIError, 'expected_commit'):
                    recovery.recover(config, dict(params, expected_commit='0'*40), main, cli.CLIError)
                with self.assertRaisesRegex(ValueError, 'generation changed'):
                    with patch.object(repository_baseline, 'header', return_value=dict(pin, cache_generation='f'*32)):
                        recovery.recover(config, params, main, cli.CLIError)
                pin['git_xml']['commit'] = None
                self.git.execute('update-ref', git_baseline._stage_ref(pin['baseline_id']), pin['git_xml']['tree'])
                bind.side_effect = ValueError('interrupted after src')
                self.assertFalse(run()['ready'])
                self.assertEqual(len(self.checkpoints()), 1)
                rows = snapshot.read_snapshot(self.git, head, 'test')
                layer = layers._sources(config, head, rows, pin)
                self.assertEqual((layer['status'], layer['publication']), ('ready','pending'))
                good = dict(status='ready')
                self.assertFalse(layers.layers_ready(dict(cache=good, xml=good, sources=layer, rlm=good)))
                bind.side_effect = None
                pin['git_xml']['commit'] = head
                path = root/'cf/Configuration.xml'
                raw = path.read_bytes()
                path.write_bytes(b'local edit')
                self.assertFalse(run()['ready'])
                self.assertEqual(path.read_bytes(), b'local edit')
                path.write_bytes(raw)
                with patch.object(view, 'project', side_effect=AssertionError('repeated projection')):
                    with patch('crs_tools.cache.baseline_state.header', return_value=pin):
                        result = run(dict(params={}))['sync'] if not start else run()
                    self.assertTrue(result['ready'], result)
                    self.assertEqual(bind.call_count, 1)
                    self.assertEqual(result['sources']['extension_files_changed'], 0)
                self.assertEqual(result['server']['status'], 'not_checked')
                self.assertTrue(result['local_recovery'])
                self.assertEqual(result['checkpoint_cleanup']['status'], 'removed')
                self.assertFalse(self.checkpoints())
                self.assertEqual(result['commit'], head)
                self.assertFalse((cache/'local-publication.json').exists())
                dispatch.assert_not_called()
            start = head

    def test_managed_commands_share_plan_and_retry_after_index_failure(self):
        config = self.registry(self.main, self.extra)
        document = config['document']
        document['environments']['test']['source_directory'] = 'src'
        for row in document['repositories'].values():
            row.update(username='test', password_env='TEST_ENV_SECRET')
        document['repositories']['primary'].update(cache_directory='cache', sync_environment='test',
            shared_native_directory=str(self.work/'shared'),
            auto_remove_previous_cf=True, rlm=dict(directory='src/cf', executable='indexer', index_directory='index'))
        document['runtime'] = dict(designer=__file__)
        self.publish(self.main, expected=None)
        current = dict(self.main[0], baseline_id='a'*32, working_directory=None)
        calls = []

        def backend(request, settings):
            profile = request['profile']
            if request['action'] == 'workspace.init':
                calls.append('baseline')
                self.assertEqual(settings['expected_workspace_head']['number'], 9)
                return dict(current)
            if 'target' in request['params']:
                calls.append('export:' + profile)
                self.assertEqual(profile, 'extra')
                return self.extra, {}
            calls.append('probe:' + profile)
            return self.heads(self.main, self.extra)[profile]

        def sync(**params):
            return cli.run_configured(dict(action='workspace.sync', profile='test', params=params), env)

        with patch.dict(os.environ, TEST_ENV_SECRET=''), patch.object(cli, 'python_repository_backend', backend), \
                patch('crs_tools.workspace.repository_baseline.header', return_value=current), \
                patch('crs_tools.workspace.maintenance.generation_retention.finish',return_value=dict(status='unchanged')) as generations, \
                patch('crs_tools.workspace.rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('crs_tools.workspace.rlm_workspace.refresh', side_effect=[dict(status='failed', error='index failed'),
                       dict(status='ready'), dict(status='ready')]), patch('crs_tools.cache.cf_retention.finish') as cleanup:
            main = cli.configuration(config['config_path'], 'primary', 'workspace.init', {}, document=document)
            env = main['environment_sync']
            self.assertTrue(sync()['dry_run'])
            with self.assertRaisesRegex(cli.CLIError, 'expected_commit'):
                sync(dry_run=False, expected_commit='0'*40)
            self.assertNotIn('baseline', calls)
            calls.clear()
            failed = sync(dry_run=False)
            self.assertEqual(failed['diagnostic']['stage'], 'rlm')
            self.assertEqual(failed['diagnostic']['status'], 'failed')
            self.assertNotIn('component', failed['diagnostic'])
            self.assertEqual(calls, ['probe:primary', 'probe:extra', 'baseline', 'export:extra',
                                     'probe:primary', 'probe:extra'])
            self.assertEqual(failed['failed_stage'], 'rlm')
            self.assertEqual(failed['checkpoint_cleanup']['status'], 'deferred')
            self.assertTrue(self.checkpoints())
            self.assertFalse(failed['ready'])
            self.assertEqual(failed['cf_cleanup']['status'], 'deferred')
            self.assertEqual(failed['generation_cleanup']['status'], 'deferred')
            generations.assert_not_called()
            cleanup.assert_not_called()
            calls.clear()
            result = cli.run_configured(dict(action='workspace.init', profile='primary', params={}), main)
            self.assertEqual(result['generation_cleanup']['status'], 'unchanged')
            retry = result['sync']
            self.assertEqual(calls, ['probe:primary', 'probe:extra', 'baseline'])
            self.assertTrue(retry['ready'])
            self.assertEqual(retry['commit'], failed['commit'])
            self.assertEqual(retry['sources']['extension_files_changed'], 0)
            calls.clear()
            direct = sync(dry_run=False)
            self.assertEqual(calls, ['probe:primary', 'probe:extra', 'baseline'])
            self.assertEqual(direct['sources'], retry['sources'])
            self.assertEqual(direct['commit'], retry['commit'])
            self.assertEqual(cleanup.call_count, 2)
            self.assertEqual(generations.call_count, 2)
            self.assertEqual(direct['generation_cleanup'], result['generation_cleanup'])
            self.assertEqual(json.loads((self.work/'src/.crs-sources.json').read_bytes())['status'], 'ready')

    def test_init_and_direct_sync_publish_identical_trees_from_same_inputs(self):
        config = self.registry(self.main, self.extra)
        document = config['document']
        for row in document['repositories'].values():
            row.update(username='test', password_env='TEST_ENV_SECRET')
        document['runtime'] = dict(designer=__file__)
        heads = self.heads(self.main, self.extra)
        current = dict(self.main[0], baseline_id='a'*32, working_directory=None, kind='partial')

        def backend(request, settings):
            name = request['profile']
            if request['action'] == 'workspace.init':
                self.assertEqual(request['params'], dict(allow_partial=True))
                self.assertEqual(settings['expected_workspace_head']['repository_version'],
                                 current['repository_version'])
                return dict(current)
            if 'target' in request['params']:
                return (self.main if name == 'primary' else self.extra), {}
            return heads[name]

        def publish(command):
            folder = self.work / command
            folder.mkdir()
            git = Git(folder/'xml.git', 'storage/test')
            git.initialize()
            document['environments']['test'].update(source_directory='src')
            document['repositories']['primary'].update(cache_directory='cache', sync_environment='test',
                    rlm=dict(directory='src/cf', executable='indexer', index_directory='index'))
            init = command == 'workspace.init'
            profile = 'primary' if init else 'test'
            params = dict(allow_partial=True) if init else dict(dry_run=False)
            settings = cli.configuration(folder/'config.json', profile, command, params, document=document)
            result = cli.run_configured(dict(action=command, profile=profile, params=params), settings)
            sync = result['sync'] if init else result
            self.assertTrue(sync['ready'])
            self.assertEqual(sync['sources']['baseline_id'], current['baseline_id'])
            self.assertEqual(sync['rlm']['status'], 'ready')
            return git.execute('rev-parse', 'storage/test^{tree}').stdout, sync['components'], sync['sources']['path_counts']

        with patch.dict(os.environ, TEST_ENV_SECRET=''), patch.object(cli, 'python_repository_backend', backend), \
                patch('crs_tools.workspace.repository_baseline.header', return_value=current), \
                patch('crs_tools.workspace.rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='ready')):
            self.assertEqual(publish('workspace.init'), publish('workspace.sync'))

    def test_analysis_rejects_another_projection_and_unmanaged_directories(self):
        with patch('crs_tools.workspace.rlm_workspace._inventory', return_value=({'Configuration.xml':
                    dict(bytes=1, sha256='a'*64)}, {})):
            with self.assertRaisesRegex(ValueError, 'inventory differs'):
                environment_sources._check_inventory(self.work, dict(baseline_id='new'), self.main[0])
        target = self.work/'src'/'cfe'/'Расширение'
        target.mkdir(parents=True)
        local = target/'local'
        local.write_bytes(b'local')
        head = self.publish(self.main, self.extra, expected=None)
        row = snapshot.read_snapshot(self.git, head, 'test')['src/cfe/Расширение']
        with self.assertRaisesRegex(ValueError, 'must be new'):
            environment_sources._extension(self.git, self.work/'src', row)
        self.assertEqual(local.read_bytes(), b'local')

    def test_sync_reports_delta_versions_and_keeps_git_head(self):
        head = self.publish(self.main, expected=None)
        config = self.registry(self.main)
        heads = self.heads(self.make('primary', 10))
        main = dict(limits={}, cache_directory=str(self.work/'cache'))

        def dispatch(request, settings):
            if request['action'] == 'workspace.init':
                raise cli.CLIError('workspace_delta_unsupported', 'XML export after: CommonForms/Test.xml')
            return heads[request['profile']]

        with self.assertRaises(cli.CLIError) as caught:
            agent_sync.run(config, dict(dry_run=False), lambda *_:main, dispatch, cli.CLIError,
                           main=main, init_request=dict(action='workspace.init', params={}))
        self.assertEqual(caught.exception.code, 'workspace_delta_unsupported')
        self.assertIn('primary #9 -> #10: XML export after: CommonForms/Test.xml', str(caught.exception))
        self.assertEqual(self.git.head(), head)

    def test_git_reuse_checks_native_and_xml_pointers_before_skipping_initialization(self):
        main = dict(cache_directory=str(self.work), platform=self.main[0]['platform'])
        target = dict(self.main[0], action='reuse')
        generation = 'b'*32
        folder = self.work/'generations'/generation
        folder.mkdir(parents=True)
        (folder/'base.cf').write_bytes(b'local')
        (self.work/'current.json').write_text(json.dumps(dict(generation=generation, state_sha256='c'*64)))
        (self.work/'baseline.json').write_text('{}')
        prior = dict(target, cache_generation=generation, kind='partial', working_directory=None)
        initialize = Mock(return_value='updated')
        with patch('crs_tools.workspace.repository_baseline.header', return_value=prior):
            prior['working_directory'] = str(self.work/'editable')
            for action in ('reuse', 'export'):
                with self.assertRaisesRegex(ValueError, 'workspace.init'):
                    agent_sync._sync_baseline(main, dict(target, action=action), initialize)
            prior['working_directory'] = None
            self.assertIs(agent_sync._sync_baseline(main, target, initialize), prior)
            initialize.assert_not_called()
            prior['repository_version'] = str(uuid.uuid4())
            self.assertEqual(agent_sync._sync_baseline(main, target, initialize), 'updated')
            initialize.assert_called_once_with(dict(allow_partial=True))
            prior.update(repository_version=target['repository_version'], cache_generation='d'*32)
            with self.assertRaisesRegex(ValueError, 'generation changed'):
                agent_sync._sync_baseline(main, target, initialize)

    def test_verified_partial_inventory_stages_only_the_delta(self):
        initial = self.make('primary', 9, coverage='partial')
        head = self.publish(initial, expected=None)
        prior = snapshot.read_snapshot(self.git, head, 'test')['src/cf']
        meta, folder, files = self.make('primary', 10, coverage='partial')
        before = self.work/'baselines'/'old'
        before.mkdir(parents=True)
        (before/'manifest.json').write_text(json.dumps(dict(prior, kind='partial')))
        new = before.parent/'new'/'xml'
        new.parent.mkdir()
        folder.rename(new)
        source = meta, new, files
        with patch('crs_tools.exports.partial_baseline.verify', return_value=dict(files=initial[2])), \
                patch.object(snapshot, 'import_tree', side_effect=AssertionError('full import')):
            stage = environment_sources.delta_stage(prior, source)
            result = self.publish(source, expected=head, stage=stage)
            self.assertEqual(self.git.files(result + ':src/cf'), {k:(new/k).read_bytes() for k in files})

    def preview(self, *sources):
        def probe(name, prior):
            row = next(r for r, _, _ in sources if r['profile'] == name)
            return {k: row[k] for k in ('number', 'repository_id', 'repository_version')}
        return agent_sync.preview(self.registry(*sources), probe, cli.CLIError)

    def test_preview_reads_only_existing_trees_and_plans_each_component(self):
        head = self.publish(self.main, self.extra, expected=None)
        before = set(self.git.directory.rglob('*'))
        result = self.preview(self.main, self.make('extra', 3, 'Расширение'), self.make('other', 5, 'New'))
        self.assertEqual(result['counts'], dict(reuse=1, refresh=1, initialize=1))
        self.assertTrue(result['ready'])
        self.assertEqual(result['commit'], head)
        self.assertEqual(before, set(self.git.directory.rglob('*')))
        self.assertEqual(self.git.head(), head)
        self.assertEqual(self.preview(self.main)['components'][1]['reason'], 'unregistered_component')

    @staticmethod
    def revision(source, minute=0, comment='Изменение\n\nОписание'):
        meta = source[0]
        return dict(number=meta['number'], repository_version=meta['repository_version'],
                    date=f'2026-03-23T09:{minute:02d}:00+04:00', user_id=meta['root_id'],
                    author='Автор теста', comment=comment,
                    labels=[dict(name='Проверено', number=meta['number'], comment='Метка')])

    def initial_series(self, *, mode='per_revision', continuous=False, changed_id=False, gap=False):
        cf = {n:self.make('primary', n) for n in range(804, 809)}
        cfe = {n:self.make('extra', n, 'Extension') for n in (31, 32)}
        config = dict(self.registry(cf[804], cfe[31]), initial_cache=self.work/'cache')
        live = dict(primary=804, extra=31)
        calls = []

        def probe(name, prior):
            number = live[name]
            sources = cf if name == 'primary' else cfe
            row = self.heads(sources[number])[name]
            row.pop('revisions')
            if prior and number > prior['number']:
                if prior.get('verify_ancestor'):
                    row['verified_ancestor'] = 'wrong' if changed_id else sources[prior['number']][0]['repository_version']
                if prior.get('tree') and mode == 'per_revision' and not gap:
                    row['revisions'] = [self.revision(sources[n], n - 804 if n > 800 else 5)
                                        for n in range(prior['number']+1, number+1)]
            return row

        def prepare(target):
            if target['number'] == 804:
                self.assertEqual(calls[0], ('extra', 31))
                live.update(primary=807, extra=32)
            elif continuous:
                live['primary'] = 808
            return dict(cf[target['number']][0], baseline_id='a'*32)

        def export(row, directory):
            number = row['number']
            calls.append((row['profile'], number))
            return (cf if row['kind'] == 'cf' else cfe)[number], {}

        def run():
            return agent_sync.synchronize(config, dict(dry_run=False, commit_mode=mode),
                                           probe, export, cli.CLIError, prepare_main=prepare)
        return cf, cfe, run, calls

    def test_initial_follow_exact_versions_and_reuse(self):
        cf, cfe, run, calls = self.initial_series()
        result = run()
        self.assertTrue(result['ready'])
        self.assertEqual([x.get('number') for x in result['commits']], [None, 805, 806, 807, 32])
        for item, number, extension in zip(result['commits'], (804,805,806,807,807), (31,31,31,31,32)):
            rows = snapshot.read_snapshot(self.git, item['commit'], 'test')
            for source in (cf[number], cfe[extension]):
                meta, folder, files = source
                self.assertEqual(rows[meta['path']]['repository_version'], meta['repository_version'])
                self.assertEqual(self.git.files(item['commit']+':'+meta['path']),
                                 {path:(folder/path).read_bytes() for path in files})
        self.assertEqual(len(calls), 6)
        self.assertFalse(run()['changed'])
        self.assertEqual(len(calls), 6)

    def test_initial_does_not_wait_forever(self):
        _, _, run, _ = self.initial_series(mode='combined', continuous=True)
        result = run()
        self.assertFalse(result['ready'])
        self.assertEqual(result['behind'], {'src/cf':808})
        self.assertEqual(len(result['commits']), 2)
        self.assertEqual(snapshot.read_snapshot(self.git, self.git.head(), 'test')['src/cf']['number'], 807)

    def test_initial_rejects_replaced_ancestor(self):
        _, _, run, _ = self.initial_series(changed_id=True)
        with self.assertRaisesRegex(cli.CLIError, 'Source changed'):
            run()
        self.assertIsNone(self.git.head())

    def test_restart_after_failed_publication_uses_exact_first_components(self):
        cf, cfe, run, calls = self.initial_series()
        with patch.object(snapshot, 'publish', side_effect=OSError('interrupted')), self.assertRaises(OSError):
            run()
        self.assertIsNone(self.git.head())
        self.assertEqual(calls, [('extra',31), ('primary',804)])
        # A local publication has been staged, but Git does not yet have a branch tip.
        checkpoint = self.work/'cache'/'initial-xml'
        checkpoint.mkdir(parents=True)
        result = run()
        self.assertEqual(len(calls), 6)
        rows = snapshot.read_snapshot(self.git, result['initial_commit'], 'test')
        self.assertEqual(rows['src/cf']['repository_version'], cf[804][0]['repository_version'])
        self.assertEqual(rows['src/cfe/Extension']['repository_version'], cfe[31][0]['repository_version'])

    def test_initial_gap_keeps_stable_base(self):
        _, _, run, _ = self.initial_series(gap=True)
        with self.assertRaisesRegex(cli.CLIError, 'Missing revision history'):
            run()
        self.assertEqual(snapshot.read_snapshot(self.git, self.git.head(), 'test')['src/cf']['number'], 804)

    def test_revision_default_preserves_each_diff_and_combined_tip(self):
        start = self.publish(self.main, self.extra, expected=None)
        a = self.make('primary', 10)
        b = self.make('primary', 11)
        c = self.make('extra', 3, 'Расширение')
        d = self.make('extra', 4, 'Расширение')
        config = self.registry(b, d)
        heads = self.heads(b, d)
        heads['primary']['revisions'] = [self.revision(a, 1), self.revision(b, 4)]
        heads['extra']['revisions'] = [self.revision(c, 2), self.revision(d, 3)]
        by_id = {s[0]['repository_version']: s for s in (a, b, c, d)}
        exports = []

        def export(row, directory):
            if row['number'] == 4:
                if exports == [(10, True), (3, True), (11, False)]:
                    self.assertEqual(row['preceding']['repository_version'], c[0]['repository_version'])
                else:
                    self.assertNotIn('preceding', row)
            exports.append((row['number'], row.get('historical', False)))
            return by_id[row['repository_version']], {}

        def run(**options):
            return agent_sync.synchronize(config, dict(dry_run=False, **options),
                                          lambda profile, prior: heads[profile], export, cli.CLIError)

        before = snapshot.read_snapshot(self.git, start, 'test')
        result = run()
        self.assertEqual(result['commit_mode'], 'per_revision')
        self.assertEqual(exports, [(10, True), (3, True), (11, False), (4, False)])
        self.assertEqual(len(result['commits']), 4)
        parent = start
        module = 'CommonModules/Имя модуля/Ext/Module.bsl'
        for step, source in zip(result['commits'], (a, c, d, b)):
            commit = step['commit']
            meta, folder, _ = source
            path = meta['path']
            current = snapshot.read_snapshot(self.git, commit, 'test')
            self.assertEqual([k for k in current if current[k] != before[k]], [path])
            self.assertEqual(current[path]['repository_version'], meta['repository_version'])
            self.assertEqual(self.git.execute('show', commit + ':' + path + '/' + module).stdout,
                             (folder/module).read_bytes())
            diff = self.git.execute('diff', '--name-only', '-z', parent, commit).stdout.decode().split('\0')
            self.assertEqual(set(diff), {snapshot.MANIFEST, path + '/' + module, ''})
            info = self.git.execute('show', '-s', '--format=%P%x00%an%x00%aI%x00%B', commit).stdout.decode()
            actual, author, date, message = info.split('\0')
            self.assertEqual(actual, parent)
            self.assertEqual(author, 'Автор теста')
            self.assertEqual(date, next(item['date'] for item in heads[meta['profile']]['revisions']
                                        if item['number'] == step['number']))
            comment, details = message.split('\n\nCRS-Revision: ')
            self.assertEqual(comment, 'Изменение\n\nОписание')
            self.assertEqual(json.loads(details)['labels'], self.revision(source)['labels'])
            self.assertEqual(json.loads(details)['repository_id'], meta['repository_id'])
            parent, before = commit, current
        self.assertEqual(parent, self.git.head())
        self.assertEqual(run()['commits'], [])
        self.assertEqual(len(exports), 4)
        self.git.execute('update-ref', self.git.source_ref, start, parent)
        exports.clear()
        combined = run(commit_mode='combined')
        self.assertEqual(len(combined['commits']), 1)
        self.assertEqual(exports, [(11, False), (4, False)])
        self.assertEqual(self.git.execute('rev-parse', parent+'^{tree}').stdout,
                         self.git.execute('rev-parse', combined['commit']+'^{tree}').stdout)

    def test_batch_publication_checks_marks_and_never_treats_messages_as_commands(self):
        start = self.publish(self.main, expected=None)
        target = self.make('primary', 10)
        tree = snapshot.stage_component(self.git, target, None)
        staged = (target[0], snapshot.StagedTree(tree), target[2])
        text = 'Описание\n\ndone\nreset refs/heads/injected\n\n' + 'Я' * 1024
        entry = self.revision(target, comment=text)
        steps = [('src/cf', entry, None)]
        results = []
        real = self.git.execute

        def partial(*args, **kwargs):
            output = real(*args, **kwargs)
            if args[0] == 'fast-import':
                output.stdout = b''
            return output

        with patch.object(self.git, 'execute', side_effect=partial), self.assertRaisesRegex(ValueError, 'Incomplete Git'):
            self.publish(staged, expected=start, steps=steps, commits=results)
        self.assertEqual(self.git.head(), start)
        self.assertEqual(results, [])
        with self.assertRaisesRegex(ValueError, 'author'):
            bad = dict(entry, user_id='bad\nreset refs/heads/injected')
            self.publish(staged, expected=start, steps=[('src/cf', bad, None)])
        self.assertEqual(self.git.head(), start)
        tip = self.publish(staged, expected=start, steps=steps, commits=results)
        self.assertEqual(results[0]['commit'], tip)
        self.assertEqual(real('show', '-s', '--format=%B', tip).stdout.decode().split('\n\nCRS-Revision: ')[0], text)
        self.assertEqual(real('for-each-ref', '--format=%(refname)').stdout.decode().splitlines(),
                         [self.git.source_ref])

    def test_batch_partial_deletion_checks_the_tree_and_proof_before_publish(self):
        start = self.publish(self.main, expected=None)
        old = snapshot.read_snapshot(self.git, start, 'test')['src/cf']
        new = self.make('primary', 10, coverage='partial', keep=False)
        tree = snapshot.stage_component(self.git, new, old)
        staged = new[0], snapshot.StagedTree(tree), new[2]
        proof = snapshot.removal_digest(old, dict(new[0], tree=tree), self.main[2].keys() - new[2].keys())
        with self.assertRaisesRegex(ValueError, 'staged evidence'):
            snapshot.staged_membership(self.git, old, old, staged, '0'*64)
        self.assertEqual(snapshot.staged_membership(self.git, old, old, staged, proof),
                         snapshot.membership_digest(old, dict(new[0],tree=tree),
                                                    new[2].keys()-self.main[2].keys(),
                                                    self.main[2].keys()-new[2].keys()))
        with self.assertRaisesRegex(ValueError, 'confirmed deletion'):
            self.publish(staged, expected=start, removal_sha256='0'*64)
        with self.assertRaisesRegex(ValueError, 'staged paths'):
            self.publish((new[0], snapshot.StagedTree(old['tree']), new[2]), expected=start, removal_sha256=proof)
        self.assertEqual(self.git.head(), start)
        tip = self.publish(staged, expected=start, removal_sha256=proof)
        self.assertEqual(snapshot.read_snapshot(self.git, tip, 'test')['src/cf']['tree'], tree)

    def test_batch_cleanup_preserves_a_replaced_checkpoint(self):
        from crs_tools.workspace.environment_resume import Exports
        from crs_tools.workspace.maintenance import checkpoint_retention as retention
        first = self.publish(self.main, expected=None)
        second = self.publish(self.make('primary', 10), expected=first)
        config = dict(environment='test')
        prefix = Exports(self.git, config, first).prefix
        a, b = (prefix + key*64 + '-' + key*32 for key in ('a','b'))
        for ref in (a, b):
            self.git.execute('update-ref', ref, first)
        exports = Exports(self.git, config, first)
        self.git.execute('update-ref', b, second, first)
        self.assertEqual(exports.claims, {})
        exports._claim(b, first, {})
        result = retention.git_only(self.git, second, 'test', exports.claims)
        self.assertEqual(result['status'], 'deferred')
        self.assertEqual(self.checkpoints(), {a:first, b:second})
        self.assertEqual(self.git.head(), second)

    def test_streamed_history_survives_interruption_and_resumes_from_verified_tree(self):
        self._stream_retry('complete')

    def test_partial_history_resumes_from_verified_tree(self):
        self._stream_retry('partial')

    def _stream_retry(self, mode):
        start = self.publish(self.make('primary',9,coverage=mode), self.extra, expected=None)
        a,b,c = (self.make('primary', n,coverage=mode) for n in (10,11,12))
        extension = self.make('extra', 3, 'Расширение')
        config = self.registry(c, extension)
        heads = self.heads(c, extension)
        heads['primary']['revisions'] = [self.revision(v, i) for i,v in enumerate((a,b,c), 1)]
        exports, sessions, closed = [], [], []
        module = 'CommonModules/Имя модуля/Ext/Module.bsl'

        def export(row, directory):
            n = row['number']
            exports.append(n)
            if not row.get('historical'):
                return (extension if row['kind'] == 'cfe' else c), {}
            stream = row['series']['git_history']
            self.assertNotIn(stream, closed)
            if stream not in sessions:
                row['series']['resources'].callback(closed.append, stream)
            sessions.append(stream)
            meta, folder, files = (a if n == 10 else b)
            base = row['preceding']['tree']
            self.assertEqual(stream.view(base).blob(module), f'// {n-1}\r\n'.encode())
            tree = stream.project(base, {module:(folder/module).read_bytes()})
            if exports == [10, 11]:
                raise cli.CLIError('export', 'interrupted')
            return git_baseline.component(profile='primary', endpoint=meta['endpoint'], binding=meta,
                                          number=n, directory=tree, files=files, coverage=mode), {}

        def run():
            return agent_sync.sync_report.track(agent_sync.synchronize, config, dict(dry_run=False),
                                                 lambda profile, prior: heads[profile], export, cli.CLIError)

        with self.assertRaisesRegex(cli.CLIError, 'interrupted'):
            run()
        failed, = self.environment_status(config, last_sync_only=True)['sync_history']
        self.assertEqual((failed['prepared_versions'], failed['total_versions'], failed['number']), (1, 4, 11))
        self.assertIs(sessions[0], sessions[1])
        self.assertEqual(closed, [sessions[0]])
        self.assertIsNotNone(sessions[0].proc.poll())
        self.assertEqual(self.git.head(), start)
        (ref, oid), = self.checkpoints().items()
        # A stale legacy entry must not hide a verified attempt for this revision.
        legacy = ref.rsplit('-', 1)[0]
        self.assertNotEqual(ref, legacy)
        self.git.execute('update-ref', legacy, start)
        exports.clear()
        result = run()
        self.assertNotIn(10, exports)
        self.assertEqual(result['resumed_components'], ['src/cf#10'])
        done = self.environment_status(config, last_sync_only=True)['sync_history'][0]
        self.assertEqual((done['prepared_versions'],done['total_versions'],done['restored_versions']), (4,4,1))
        self.assertEqual(done['targets']['src/cf']['prepared_versions'],3)
        self.assertEqual(done['targets']['src/cfe/Расширение']['prepared_versions'],1)
        self.assertEqual(len(result['commits']), 4)
        self.assertEqual(self.checkpoints(), {legacy:start})
        self.assertNotEqual(sessions[-1], sessions[0])
        self.assertEqual(closed, [sessions[0], sessions[-1]])
        self.assertEqual(sessions[-1].proc.returncode, 0)
        self.assertFalse(self.git.execute('for-each-ref', 'refs/crs-import/').stdout)
        for step in result['commits']:
            if step['path'] == 'src/cf':
                raw = self.git.execute('show',step['commit']+':src/cf/'+module).stdout
                self.assertEqual(raw, f"// {step['number']}\r\n".encode())

    def test_revision_interruption_gap_and_resume(self):
        start = self.publish(self.main, expected=None)
        a, b = self.make('primary', 10), self.make('primary', 11)
        config = self.registry(b)
        head = self.heads(b)['primary']
        export = Mock(side_effect=[(a, {}), cli.CLIError('export', 'interrupted'), (b, {})])

        def run(**options):
            return agent_sync.synchronize(config, dict(dry_run=False, **options),
                                          lambda profile, prior: head, export, cli.CLIError)
        with self.assertRaisesRegex(cli.CLIError, 'Missing revision history'):
            run()
        export.assert_not_called()
        head['revisions'].insert(0, self.revision(a))
        with self.assertRaisesRegex(cli.CLIError, 'interrupted'):
            run()
        self.assertEqual(self.git.head(), start)
        self.assertEqual(len(self.checkpoints()), 1)
        result = run()
        self.assertEqual(result['resumed_components'], ['src/cf#10'])
        self.assertEqual(export.call_count, 3)
        self.assertEqual(self.checkpoints(), {})
        self.assertEqual(len(result['commits']), 2)

    def test_transient_paths_require_each_proof_before_one_branch_update(self):
        from crs_tools.workspace.history_git import HistoryGit
        first = self.make('primary',9,coverage='partial',keep=False)
        start = self.publish(first,expected=None)
        before = snapshot.read_snapshot(self.git,start,'test')['src/cf']
        files = first[2]
        steps = []
        a,b,form = 'A.xml','B.xml','B/Forms/F.xml'
        with HistoryGit(self.git) as stream:
            for n, (updates, moves, removed) in enumerate((
                    ({a:b'A'},[],[]), ({b:b'B'},[(a,b)],[]),
                    ({form:b'form'},[],[]), ({},[],[b,form])),10):
                src = self.make('primary',n,coverage='partial',keep=False)
                view = stream.project(before['tree'],updates,moves=moves,removed=removed,files=files)
                after_files = dict(files)
                for p in removed + [p for p,_ in moves]:
                    del after_files[p]
                for p,raw in updates.items():
                    after_files[p] = dict(bytes=len(raw),sha256=sha256(raw).hexdigest())
                after = dict(src[0],tree=view.tree,files=len(after_files),
                             index_sha256=snapshot.index_hash(after_files))
                proof = snapshot.membership_digest(before,after,after_files.keys()-files.keys(),
                                                   files.keys()-after_files.keys())
                steps.append(('src/cf',dict(self.revision(src),membership_sha256=proof),after if n<13 else None))
                stream.checkpoint('refs/crs-sync/'+'1'*64+'/'+str(n)*32,dict(tree=view.tree))
                before,files = after,after_files
        final = (src[0],snapshot.StagedTree(view.tree),files)
        self.assertEqual(view.tree,snapshot.read_snapshot(self.git,start,'test')['src/cf']['tree'])
        invalid = list(steps)
        invalid[-1] = ('src/cf',self.revision(src),None)
        with self.assertRaisesRegex(ValueError,'revision 13'):
            self.publish(final,expected=start,steps=invalid)
        self.assertEqual(self.git.head(),start)
        commits = []
        tip = self.publish(final,expected=start,steps=steps,commits=commits)
        self.assertEqual(self.git.head(),tip)
        self.assertEqual([c['number'] for c in commits],[10,11,12,13])
        for item, (_,_,row) in zip(commits,steps):
            actual = snapshot.read_snapshot(self.git,item['commit'],'test')['src/cf']
            self.assertEqual(actual,row or before)

    def test_revision_partial_export_cannot_drop_retained_files(self):
        start = self.publish(self.make('primary', 8, coverage='partial'), expected=None)
        missing = self.make('primary', 10, coverage='partial', keep=False)
        final = self.make('primary', 11, coverage='partial')
        head = self.heads(final)['primary']
        first = self.make('primary', 9, coverage='partial')
        head['revisions'] = list(map(self.revision, (first, missing, final)))
        with self.assertRaisesRegex(ValueError, 'intermediate partial XML removal at revision 10'):
            agent_sync.synchronize(self.registry(final), dict(dry_run=False), lambda name, prior: head,
                                   Mock(side_effect=[(source, {}) for source in (first, missing, final)]),
                                   cli.CLIError)
        self.assertEqual(self.git.head(), start)

    def test_revision_environment_mode_and_request_override(self):
        self.publish(self.main, expected=None)
        source = self.make('primary', 10)
        original = self.registry(source)
        doc = original['document']
        doc['environments']['test']['commit_mode'] = 'combined'
        config = agent_environment.settings(doc, original['config_path'], 'test')
        self.assertEqual(config['commit_mode'], 'combined')
        heads = self.heads(source)
        result = agent_sync.synchronize(config, dict(dry_run=False, commit_mode='per_revision'),
            lambda name, prior: heads[name], lambda row, directory: (source, {}), cli.CLIError)
        self.assertEqual(result['commits'][0]['kind'], 'revision')
        for action in ('workspace.init', 'workspace.sync'):
            for mode in ('per_revision', 'combined', 'auto'):
                request = dict(schema=1, action=action, profile='test', params=dict(commit_mode=mode))
                if mode == 'auto':
                    with self.assertRaises(cli.CLIError):
                        cli.validate(request)
                else:
                    self.assertEqual(cli.validate(request)['params']['commit_mode'], mode)

    @classmethod
    def heads(cls, *sources):
        return {r['profile']: dict(number=r['number'], repository_id=r['repository_id'],
                    repository_version=r['repository_version'], revisions=[cls.revision((r, folder, files))])
                for r, folder, files in sources}

    def checkpoints(self):
        refs = self.git.execute('for-each-ref', '--format=%(refname) %(objectname)', 'refs/crs-sync/').stdout
        return dict(line.split() for line in refs.decode().splitlines())

    def test_baseline_error_keeps_nested_stage_after_backend_translation(self):
        from crs_tools.repository.repository_connection import RepositorySession
        from crs_tools.workspace import repository_baseline, timing
        self.publish(self.main, expected=None)
        env = self.registry(self.main)
        heads = self.heads(self.make('primary', 10))
        main = dict(limits={}, cache_directory=str(self.work/'cache'),
                    url='tcp://localhost:1542/Test', platform='8.5.1.1529',
                    username='reader', password_env='TEST_ENV_SECRET', environment_sync=env)
        def broken(*args):
            with timing.stage('native.refresh'):
                raise ValueError('Native record checksum mismatch: SERVER_SECRET')

        with patch.object(cli, 'configuration', return_value=main), \
                patch.object(agent_sync, 'read_head', return_value=heads['primary']), \
                patch.object(RepositorySession, 'authenticate'), \
                patch.dict(os.environ, TEST_ENV_SECRET=''), \
                patch.object(repository_baseline, 'initialize_workspace', broken), \
                self.assertRaises(cli.CLIError) as caught:
            cli.run_configured(dict(action='workspace.init', profile='primary', params={}), main)
        report = caught.exception.diagnostic
        self.assertEqual(report['action'], 'workspace.init')
        self.assertEqual(report['code'], 'backend_error')
        self.assertEqual(report['stage'], 'native.refresh')
        self.assertEqual(report['reason'], 'Native record checksum mismatch')
        self.assertEqual((report['component'], report['previous_number'], report['number']), ('src/cf', 9, 10))
        self.assertNotIn('SERVER_SECRET', json.dumps(report))
        self.assertEqual(self.environment_status(env, last_sync_only=True)['last_sync'], report)

    def test_failed_sync_report_is_available_offline_from_another_cli_process(self):
        from crs_tools.agent import mcp
        from crs_tools.workspace import timing, sync_report
        env = self.registry(self.main, self.extra)
        document = env['document']
        document['environments']['other'] = dict(document['environments']['test'])
        env['config_path'].write_text(json.dumps(document), encoding='utf-8')
        runner = mcp.CLIRunner(env['config_path'], self.work)

        def read(name='test'):
            response = runner(dict(schema=1, action='workspace.status', profile=name,
                                   params=dict(last_sync_only=True)))
            self.assertTrue(response['ok'], response)
            return response['result']['last_sync']

        self.assertIsNone(read())
        row = dict(path='src/cfe/Extra', profile='extra', number=13, previous_number=9,
                   preceding=dict(number=12), historical=True)
        def fail(*args):
            with timing.stage('component', row):
                try:
                    with timing.stage('native.refresh'):
                        raise ValueError('Native record checksum mismatch: NEVER_LOG_TOKEN')
                except ValueError:
                    raise cli.CLIError('backend_error', 'Local preparation failed')

        with self.assertRaises(cli.CLIError) as caught:
            sync_report.track(fail, env, dict(dry_run=False))
        report = read()
        self.assertEqual(report, caught.exception.diagnostic)
        self.assertEqual(report['stage'], 'native.refresh')
        self.assertEqual(report['reason'], 'Native record checksum mismatch')
        self.assertEqual(report['component'], row['path'])
        self.assertEqual((report['previous_number'], report['number']), (12, 13))
        self.assertNotIn('NEVER_LOG_TOKEN', sync_report._path(env).read_text(encoding='utf-8'))
        self.assertIsNone(read('other'))
        # A real CLI invocation, with invalid local repository settings, must
        # report the blocked component without opening a repository connection.
        document['repositories']['primary'] = dict(operation_timeout_seconds=0)
        document['environments']['other']['extensions'] = {}
        env['config_path'].write_text(json.dumps(document), encoding='utf-8')
        response = runner(dict(schema=1, action='workspace.sync', profile='other',
                               params=dict(dry_run=False)))
        self.assertFalse(response['ok'], response)
        blocked = response['error']['diagnostic']
        self.assertEqual(blocked, read('other'))
        self.assertEqual(blocked['component'], 'src/cf')
        self.assertEqual(blocked['stage'], 'heads.read')
        self.assertEqual(blocked['reason'], 'configuration_error')
        self.assertEqual(read(), report)
        with patch.object(sync_report, 'atomic', side_effect=PermissionError):
            with self.assertRaises(cli.CLIError) as second:
                sync_report.track(fail, env, dict(dry_run=False))
            self.assertFalse(second.exception.diagnostic['persisted'])
        self.assertEqual(read(), report)
        sync_report._path(env).write_bytes(b'{')
        self.assertEqual(read(), dict(status='unavailable'))
        for invalid in [dict(task='demo'), dict(preview_cleanup=True), dict(check_remote=True)]:
            with self.assertRaises(cli.CLIError):
                cli.validate(dict(schema=1, action='workspace.status', profile='test',
                                  params=dict(last_sync_only=True, **invalid)))

    def test_resume_failed_export_reuses_verified_components_and_matches_clean_tree(self):
        first = self.make('first', 1, 'A')
        config = self.registry(self.main, first, self.extra)
        heads = self.heads(self.main, first, self.extra)
        calls = []

        def backend(request, settings):
            name = request['profile']
            if 'target' not in request['params']:
                return heads[name]
            calls.append(name)
            if calls == ['primary', 'first', 'extra']:
                raise cli.CLIError('export', 'interrupted')
            meta, folder, files = dict(primary=self.main, first=first, extra=self.extra)[name]
            # Only the temporary export exists during import. It is gone on retry.
            dest = request['params']['folder'] / 'xml'
            shutil.copytree(folder, dest)
            return (meta, dest, files), dict(records=2)

        def apply(**params):
            request = cli.validate(dict(schema=1, profile='test', action='workspace.sync', params=params))
            return cli.run_configured(request, config)

        with patch.object(cli, 'python_repository_backend', backend), patch.object(cli, 'configuration',
                return_value=dict(limits={})):
            with self.assertRaisesRegex(cli.CLIError, 'interrupted') as caught:
                apply(dry_run=False)
            report = caught.exception.diagnostic
            self.assertEqual(report['stage'], 'export.src/cfe/Расширение')
            self.assertEqual((report['profile'], report['number']), ('extra', 2))
            self.assertEqual(report['code'], 'export')
            self.assertIsNone(self.git.head())
            before = self.checkpoints()
            self.assertEqual(len(before), 2)
            self.assertTrue(apply()['dry_run'])
            self.assertEqual(self.environment_status(config, last_sync_only=True)['last_sync'], report)
            self.assertEqual(before, self.checkpoints())
            result = apply(dry_run=False)
            status = self.environment_status(config, last_sync_only=True)
            completed = status['last_sync']
            latest, failed = status['sync_history']
            self.assertEqual(status['sync_progress'], [])
            self.assertEqual((failed['status'], failed['stage'], failed['prepared_versions']), ('failed','export',2))
            self.assertEqual((latest['total_versions'], latest['prepared_versions'], latest['restored_versions']), (3,3,2))
            self.assertEqual(result['diagnostic'], completed)
            self.assertEqual(completed['status'], 'ready')
            self.assertNotIn('reason', completed)
            self.assertEqual(result['resumed_components'], ['src/cf', 'src/cfe/A'])
            self.assertEqual(result['components'][1]['verification'], dict(records=2))
            self.assertEqual(calls, ['primary', 'first', 'extra', 'extra'])
            self.assertEqual(self.checkpoints(), {})
            retry = apply(dry_run=False)
            self.assertFalse(retry['changed'])
            self.assertEqual(retry['resumed_components'], [])
        other = Git(self.work/'clean.git', 'storage/test')
        other.initialize()
        clean = snapshot.publish(other, 'test', [self.main, first, self.extra], expected=None)
        self.assertEqual(other.execute('rev-parse', clean+'^{tree}').stdout,
                         self.git.execute('rev-parse', result['commit']+'^{tree}').stdout)

    def interrupted_sync(self, *sources):
        current = {row['profile']: (row, folder, files) for row, folder, files in sources}
        config = self.registry(*sources)
        calls = []
        interrupted = False
        def probe(name, previous):
            return self.heads(current[name])[name]
        def export(row, directory):
            nonlocal interrupted
            name = row['profile']
            calls.append(name)
            if name == 'extra' and not interrupted:
                interrupted = True
                raise cli.CLIError('export', 'interrupted')
            return current[name], {}
        def apply():
            return agent_sync.synchronize(config, dict(dry_run=False), probe, export, cli.CLIError)
        with self.assertRaisesRegex(cli.CLIError, 'interrupted'):
            apply()
        calls.clear()
        return current, config, calls, apply

    def test_resume_invalidates_changed_versions_and_bindings_independently(self):
        current, config, calls, apply = self.interrupted_sync(self.main, self.make('one', 1, 'A'),
            self.make('two', 1, 'B'), self.make('three', 1, 'C'), self.extra)
        current['one'] = self.make('one', 2, 'A')
        current['two'][0]['endpoint'] += '-new'
        config['document']['repositories']['two']['url'] = current['two'][0]['endpoint']
        result = apply()
        self.assertEqual(calls, ['one', 'two', 'extra'])
        self.assertEqual(result['resumed_components'], ['src/cf', 'src/cfe/C'])
        self.assertEqual(snapshot.read_snapshot(self.git, result['commit'], 'test')['src/cfe/A']['number'], 2)

    def test_resume_rehashes_saved_blobs_and_preserves_unrelated_refs(self):
        _, _, calls, apply = self.interrupted_sync(self.main, self.extra)
        (ref, oid), = self.checkpoints().items()
        other = 'refs/crs-sync/' + 'a'*64 + '/' + 'b'*64
        self.git.execute('update-ref', other, oid)
        saved = json.loads(self.git.execute('cat-file', 'blob', oid+':metadata').stdout)
        name = 'CommonModules/Имя модуля/Ext/Module.bsl'
        saved['tree'] = self.git.tree({name:b'// 0\r\n'}, base=saved['tree'])
        blob = snapshot._oid(self.git, 'hash-object', '-w', '--stdin', input=snapshot._encoded(saved))
        damaged = snapshot._tree(self.git, {'metadata': ('100644', 'blob', blob),
                                             'xml': ('040000', 'tree', saved['tree'])})
        self.git.execute('update-ref', ref, damaged, oid)
        result = apply()
        self.assertEqual(calls, ['primary', 'extra'])
        self.assertFalse(result['resumed_components'])
        self.assertEqual(self.git.execute('show', result['commit']+':src/cf/'+name).stdout, b'// 9\r\n')
        self.assertEqual(self.checkpoints(), {other: oid, ref: damaged})

    def test_resume_refuses_changed_branch_tip(self):
        _, _, calls, apply = self.interrupted_sync(self.main, self.extra)
        head = self.publish(self.make('primary', 8), expected=None)
        result = apply()
        self.assertEqual(calls, ['primary', 'extra'])
        self.assertFalse(result['resumed_components'])
        self.assertEqual(result['previous_commit'], head)

    def test_resume_does_not_authorize_unconfirmed_partial_deletion(self):
        head = self.publish(self.main, expected=None)
        partial = self.make('primary', 10, coverage='partial', keep=False)
        _, _, calls, apply = self.interrupted_sync(partial, self.extra)
        with self.assertRaisesRegex(ValueError, 'confirmed deletion'):
            apply()
        self.assertEqual(calls, ['extra'])
        self.assertEqual(self.git.head(), head)

    def test_completion_requires_staged_parent_and_preserves_extension_on_retry(self):
        partial = self.make('primary', 9, coverage='partial')
        first = self.publish(partial, self.extra, expected=None)
        old = snapshot.read_snapshot(self.git, first, 'test')
        cf = old['src/cf']
        info = b'checked hierarchy'
        files = dict(partial[2], **{'ConfigDumpInfo.xml':dict(bytes=len(info), sha256=sha256(info).hexdigest())})
        identity = 'e'*32
        basis = dict(git_xml=dict(commit=first, tree=cf['tree'], directory=str(self.git.directory),
                                  environment='test', index_sha256=cf['index_sha256']))
        link = git_baseline.stage(git_baseline.Tree(self.git, cf['tree']), basis, partial[2],
                                  {'ConfigDumpInfo.xml':info}, files, identity, cf['repository_version'])
        pin = dict(partial[0], kind='complete', git_xml=link, workspace_layout='git',
                   file_count=len(files), baseline_id=identity)
        config = self.registry(partial, self.extra)
        heads = self.heads(partial, self.extra)

        def sync(candidate):
            return agent_sync.synchronize(config, dict(dry_run=False), lambda name, old: heads[name],
                Mock(side_effect=AssertionError('unexpected export')), cli.CLIError, prepare_main=lambda target:candidate)

        with self.assertRaisesRegex(cli.CLIError, 'partial parent'):
            sync(dict(pin, git_xml=dict(link, origin_commit='0'*40)))
        with self.assertRaisesRegex(ValueError, 'Staged complete'):
            sync(dict(pin, file_count=0))
        with self.assertRaisesRegex(ValueError, 'same revision'):
            self.publish(self.main, self.extra, expected=first)
        with patch.object(snapshot, '_chain', side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                sync(pin)
        self.assertEqual(self.git.head(), first)
        head = sync(pin)['commit']
        after = snapshot.read_snapshot(self.git, head, 'test')
        self.assertEqual(after[self.extra[0]['path']], old[self.extra[0]['path']])
        self.assertEqual(after['src/cf'], dict(cf, files=len(files), index_sha256=link['index_sha256'],
                                               coverage='complete', tree=link['tree']))
        self.assertEqual(sync(pin)['commit'], head)
        updated = self.make('primary', 10)
        self.assertNotEqual(self.publish(updated, self.extra, expected=head), head)

    def test_resume_rechecks_managed_baseline_even_on_same_repository_revision(self):
        partial = self.make('primary', 10, coverage='partial')
        config = self.registry(partial, self.extra)
        heads = self.heads(partial, self.extra)
        def apply(baseline, export):
            return agent_sync.synchronize(config, dict(dry_run=False), lambda name, old: heads[name],
                export, cli.CLIError, prepare_main=lambda target: dict(partial[0], baseline_id=baseline))
        first = Mock(side_effect=[(partial, {}), cli.CLIError('export', 'interrupted')])
        with self.assertRaisesRegex(cli.CLIError, 'interrupted'):
            apply('a'*32, first)
        retry = Mock(side_effect=[(partial, {}), (self.extra, {})])
        result = apply('b'*32, retry)
        self.assertEqual(retry.call_count, 2)
        self.assertEqual(result['resumed_components'], [])
        self.assertTrue(result['changed'])

    def test_extension_delta_proves_both_snapshots_and_reuses_published_git_tree(self):
        import base64
        from hashlib import sha1
        from crs_tools.exports import configuration_export as export
        from crs_tools.workspace import environment_export
        from crs_tools.workspace import extension_module_delta as delta
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.formats import native_metadata as native
        from crs_tools.exports import partial_baseline
        from test_repository_cache import docs, CHILD
        from test_module_commit import native_module

        oid = CHILD
        key = oid + '.0'
        name = 'CommonModules/Example/Ext/Module.bsl'
        def fixture(number, text):
            row, folder, _ = self.make('delta', number, 'Расширение', keep=False)
            raw = {oid: native.compress(b'{1,0}'), key: native.compress(native_module(text))}
            sha = {k: sha1(v).hexdigest() for k, v in raw.items()}
            values = {
                name: text.encode('utf-8-sig'),
                'CommonModules/Example.xml': (
                    f'<MetaDataObject xmlns="{export.Q[1:-1]}"><CommonModule uuid="{oid}"/></MetaDataObject>').encode(),
                delta.DUMP: (f'<ConfigDumpInfo xmlns="{export.D[1:-1]}" format="Hierarchical">\r\n'
                             f'<Metadata name="CommonModule.Example" id="{oid}" configVersion="{sha[oid]}"/>'
                             f'<Metadata name="CommonModule.Example.Module" id="{key}" configVersion="{sha[key]}"/>'
                             '</ConfigDumpInfo>').encode('utf-8-sig')}
            for path, data in values.items():
                target = folder / path
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(data)
            files = partial_baseline.scan(folder)
            row.update(files=len(files), index_sha256=snapshot.index_hash(files))
            body = docs(oid, row['root_id'], streams={key: 'unused'})
            head = body[0]
            head[0] = native.atom(6)
            head[2] = native.atom(metadata_identifiers.class_id('CommonModule'))
            head[5] = native.atom(number)
            head[9] = native.atom('Example', True)
            def token(k):
                return native.atom(base64.b64encode(bytes.fromhex(sha[k])).decode())
            head[7:9] = [token(oid), token(oid)]
            head[11][2] = token(key)
            return (row, folder, files), body, raw

        previous, initial, before = fixture(2, '// first\r\n')
        current, changed, after = fixture(3, '// second\r\n')
        head = self.publish(self.main, previous, expected=None)
        config = self.registry(self.main, current)
        heads = self.heads(self.main, current)
        target = current[0]
        prior = snapshot.read_snapshot(self.git, head, 'test')[target['path']]
        settings = dict(config['document']['repositories']['delta'], git_directory=config['git_directory'])
        repo = Mock()
        repo.session.platform = target['platform']
        repo.session.version.return_value = target['repository_version']
        repo.repository_id.return_value = target['repository_id']
        repo.context_delta.return_value = ({oid: changed}, [], 123)
        old = delta.extension_refresh.descriptor_rows([(oid, initial)])[0]
        history = Mock()
        history.supports_object_filter.return_value = False
        history.descriptions_at.return_value = old

        def records(repository, rows, owners, skipped, version, folder):
            self.assertEqual(skipped, {})
            self.assertEqual(version, target['repository_version'])
            data = before if rows[oid]['version'] == 2 else after
            return {k: lambda v=v: v for k, v in data.items()}, {key}

        def produce(row, temp):
            return environment_export.export_component(repo, row, settings, temp)

        with patch.object(delta, 'History', return_value=history), patch.object(
                delta.extension_refresh, 'target_records', side_effect=records), patch.object(
                environment_export, 'export_extension', side_effect=AssertionError):
            result = agent_sync.synchronize(config, dict(dry_run=False), lambda n, _: heads[n], produce, cli.CLIError)
            proof = result['components'][1]['verification']
            self.assertEqual(proof, dict(mode='module_delta', changed_files=2, delta_metadata_bytes=123))
            published = snapshot.read_snapshot(self.git, result['commit'], 'test')[target['path']]
            expected = snapshot.import_tree(self.git, current[1], current[2])
            self.assertEqual(self.git.files(published['tree']), self.git.files(expected))
            self.assertEqual(published, dict(target, tree=expected))
            again = agent_sync.synchronize(config, dict(dry_run=False), lambda n, _: heads[n], Mock(side_effect=AssertionError), cli.CLIError)
            self.assertEqual(again['commit'], result['commit'])
            repo.version_storage.assert_not_called()
            repo.context_delta.assert_called_once_with(prior['repository_version'], target['repository_version'], 3)
            row = dict(target, prior=prior)
            warm = dict(target, base_version=prior['repository_version'], fetched_ids=[oid],
                        removed_ids=[], delta_metadata_bytes=123)
            def local(previous, tokens, skipped):
                return {k:lambda v=v:v for k,v in (before if previous else after).items()}
            with patch.dict(settings, shared_native_directory=str(self.work)), patch.object(
                    delta.extension_refresh, 'refresh', return_value=warm) as refresh, patch.object(
                    delta.extension_refresh, 'module_inputs', return_value=({oid:changed},local)):
                _, verification = produce(row,self.work)
                self.assertEqual(verification,proof)
                self.assertTrue(refresh.call_args.kwargs['cached_only'])
                self.assertIsNone(refresh.call_args.args[2])
                self.assertEqual(refresh.call_args.kwargs['work'], self.work)
                self.assertEqual(repo.context_delta.call_count,1)
                repo.cache_snapshots.assert_not_called()
            for data, member in ((before, key), (after, key), (before, oid), (after, oid)):
                with self.subTest(version=data is before, member=member), patch.dict(data, {member:native.compress(b'other')}):
                    self.assertIsNone(delta.refresh(repo, row, settings, self.work))
            with patch.dict(old[oid], pos=1):
                self.assertIsNone(delta.refresh(repo, row, settings, self.work))
            repo.check_version.side_effect = ValueError('head changed')
            with self.assertRaisesRegex(ValueError, 'head changed'):
                delta.refresh(repo, row, settings, self.work)
            repo.check_version.side_effect = None
            repo.context_delta.return_value = ({oid: changed}, [oid], 123)
            with patch.object(delta.extension_refresh, 'refresh', side_effect=ValueError('full export')) as full:
                with self.assertRaisesRegex(ValueError, 'full export'):
                    produce(row, self.work)
                full.assert_called_once()

    def test_history_cannot_downgrade_coverage_on_module_change(self):
        head = self.publish(self.main, expected=None)
        prior = snapshot.read_snapshot(self.git, head, 'test')
        meta, folder, files = self.make('primary', 10, coverage='partial')
        tree = self.git.tree({name:(folder/name).read_bytes() for name in files})
        with self.assertRaisesRegex(ValueError, 'Unverified intermediate partial'):
            snapshot._cf_history(self.git, prior, {'src/cf':dict(meta, tree=tree)},
                                 [('src/cf', {}, None)], files, None)
        self.assertEqual(self.git.head(), head)

    def test_resume_module_delta_and_recheck_after_last_export(self):
        head = self.publish(self.make('primary', 9, coverage='partial'), expected=None)
        prior = snapshot.read_snapshot(self.git, head, 'test')['src/cf']
        meta, _, files = self.make('primary', 10, coverage='partial')
        name = 'CommonModules/Имя модуля/Ext/Module.bsl'
        main = meta, snapshot.TreeDelta(prior['tree'], {name:b'// 10\r\n'}), files
        config = self.registry(main, self.extra)
        heads = self.heads(main, self.extra)
        export = Mock(side_effect=[(main, dict(mode='module_delta')), (self.extra, {})])
        probe = Mock(side_effect=[heads['primary'], heads['extra'], heads['primary'],
                                  dict(heads['extra'], number=3, repository_version=str(uuid.uuid4())),
                                  heads['primary'], heads['extra']])
        with self.assertRaisesRegex(cli.CLIError, 'Source changed'):
            agent_sync.synchronize(config, dict(dry_run=False), probe, export, cli.CLIError)
        self.assertEqual(probe.call_count, 6)
        self.assertEqual(self.git.head(), head)
        result = agent_sync.synchronize(config, dict(dry_run=False), lambda name, old: heads[name], export, cli.CLIError)
        self.assertEqual(result['resumed_components'], ['src/cf', 'src/cfe/Расширение'])
        self.assertEqual(export.call_count, 2)
        self.assertEqual(self.git.execute('show', result['commit']+':src/cf/'+name).stdout, b'// 10\r\n')
        self.assertEqual(self.checkpoints(), {})

    def test_apply_adds_extensions_reuses_existing_trees_and_repeats_without_export(self):
        head = self.publish(self.main, self.extra, expected=None)
        additions = [self.make('added' + str(i), i + 1, 'Extension' + str(i)) for i in range(6)]
        config = self.registry(self.main, self.extra, *additions)
        heads = self.heads(self.main, self.extra, *additions)
        def probe(name, previous):
            return heads[name]
        def export(row, directory):
            return next(s for s in additions if s[0]['profile'] == row['profile']), dict(records=1)
        exporter = Mock(side_effect=export)
        plan = agent_sync.synchronize(config, {}, probe, exporter, cli.CLIError)
        self.assertTrue(plan['dry_run'])
        exporter.assert_not_called()
        result = agent_sync.synchronize(config, dict(dry_run=False, expected_commit=head), probe, exporter, cli.CLIError)
        self.assertTrue(result['changed'])
        self.assertEqual(exporter.call_count, 6)
        new = self.git.head()
        self.assertEqual(result['commit'], new)
        self.assertEqual(self.git.execute('rev-parse', new + '^').stdout.decode().strip(), head)
        old_trees = snapshot.read_snapshot(self.git, head, 'test')
        new_trees = snapshot.read_snapshot(self.git, new, 'test')
        self.assertEqual(len(new_trees), 8)
        for path, row in old_trees.items():
            self.assertEqual(new_trees[path], row)
        with self.assertRaisesRegex(cli.CLIError, 'expected_commit'):
            agent_sync.synchronize(config, dict(dry_run=False, expected_commit=head), probe, exporter, cli.CLIError)
        repeat = agent_sync.synchronize(config, dict(dry_run=False), probe, exporter, cli.CLIError)
        self.assertFalse(repeat['changed'])
        self.assertEqual(repeat['commit'], new)
        self.assertEqual(exporter.call_count, 6)

    def test_apply_blocks_partial_success_and_rechecks_unchanged_sources(self):
        head = self.publish(self.main, expected=None)
        config = self.registry(self.main, self.extra)
        heads = self.heads(self.main, self.extra)
        def probe(name, previous):
            return dict(heads[name])
        def apply(export):
            return agent_sync.synchronize(config, dict(dry_run=False), probe, export, cli.CLIError)
        with self.assertRaisesRegex(cli.CLIError, 'export unavailable'):
            apply(Mock(side_effect=cli.CLIError('export', 'export unavailable')))
        with self.assertRaisesRegex(cli.CLIError, 'differs from preview'):
            apply(lambda row, work: (self.make('extra', 3, 'Расширение'), {}))
        def advance(row, work):
            heads['primary']['repository_version'] = str(uuid.uuid4())
            return self.extra, {}
        with self.assertRaisesRegex(cli.CLIError, r'src/cf \(revision_conflict\)') as conflict:
            apply(advance)
        self.assertEqual(conflict.exception.code, 'workspace_conflict')
        self.assertIn('Source changed during export: src/cf', str(conflict.exception.__context__))
        self.assertEqual(self.git.head(), head)
        self.assertEqual(self.git.execute('for-each-ref', 'refs/crs-import').stdout, b'')

    def test_legacy_same_version_needs_initial_export(self):
        old = dict(self.main[0], coverage='selected-objects-only', repo_path='primary')
        head = self.git.commit({snapshot.MANIFEST: json.dumps(old).encode()}, 'pilot', [])
        self.git.execute('update-ref', self.git.source_ref, head)
        self.assertEqual(self.preview(self.main)['counts'], dict(initialize=1))
        migrated = self.publish(self.main, self.extra, expected=head)
        self.assertEqual(snapshot.read_snapshot(self.git, migrated, 'test')['src/cf']['number'], 9)

    def test_preview_blocks_rebinding_rollback_and_duplicate_identity(self):
        self.publish(self.main, self.extra, expected=None)
        self.assertEqual(self.preview(self.main, self.make('extra', 1, 'Расширение'))['components'][1]['reason'],
                         'revision_conflict')
        self.extra[0]['endpoint'] += '-other'
        self.assertEqual(self.preview(self.main, self.extra)['components'][1]['reason'], 'binding_changed')
        self.extra[0]['repository_id'] = self.main[0]['repository_id']
        self.assertEqual(self.preview(self.main, self.extra)['counts'], dict(blocked=2))

    def test_failure_is_local_and_no_secret_is_returned(self):
        config = self.registry(self.main, self.extra)
        config['components']['src/cfe/Pending'] = None
        def probe(profile, prior):
            if profile == 'primary':
                raise cli.CLIError('authentication_failed', 'private detail')
            return {k: self.extra[0][k] for k in ('number', 'repository_id', 'repository_version')}
        plan = agent_sync.preview(config, probe, cli.CLIError)
        self.assertFalse(plan['ready'])
        self.assertEqual(plan['counts'], dict(blocked=2, initialize=1))
        self.assertNotIn('private detail', json.dumps(plan))
        self.assertEqual({r['reason'] for r in plan['components'] if 'reason' in r},
                         {'unresolved_source', 'authentication_failed'})

    def test_preview_refuses_unrelated_tree_and_concurrent_tip(self):
        head = self.publish(self.main, expected=None)
        replacement = self.git.commit({'unexpected': b'changed'}, 'concurrent', [head])
        def race(profile, prior):
            self.git.execute('update-ref', self.git.source_ref, replacement, head)
            return {k: prior[k] for k in ('number', 'repository_id', 'repository_version')}
        with self.assertRaisesRegex(ValueError, 'branch changed'):
            agent_sync.preview(self.registry(self.main), race, cli.CLIError)
        with self.assertRaises(ValueError):
            self.preview(self.main)

    def test_preview_detects_replaced_subtree_before_network_access(self):
        head = self.publish(self.main, expected=None)
        manifest = self.git.execute('show', head + ':' + snapshot.MANIFEST).stdout
        replacement = self.git.commit({snapshot.MANIFEST: manifest, 'src/cf/Configuration.xml': b'other'},
                                      'altered tree', [head])
        self.git.execute('update-ref', self.git.source_ref, replacement, head)
        probe = Mock()
        with self.assertRaisesRegex(ValueError, 'differs from Git tree'):
            agent_sync.preview(self.registry(self.main), probe, cli.CLIError)
        probe.assert_not_called()

    def test_preview_rejects_case_collisions_and_unknown_environment(self):
        config = self.registry(self.main, self.extra)
        document = config['document']
        document['environments']['test']['extensions']['расширение'] = 'another'
        for name in ('test', 'absent'):
            with self.assertRaises(ValueError):
                agent_environment.settings(document, config['config_path'], name)

    def test_file_backed_designer_index_honors_user_limits(self):
        from crs_tools.exports import partial_baseline
        from crs_tools.runtime import resource_limits
        folder = self.main[1]
        self.assertIn('Configuration.xml', partial_baseline.scan(folder, file_backed=True))
        with resource_limits.scope(dict(export_file_bytes=1)):
            with self.assertRaisesRegex(ValueError, 'limits'):
                partial_baseline.scan(folder, file_backed=True)

    def test_existing_full_cf_is_verified_and_does_not_run_the_compiler(self):
        from crs_tools.exports import configuration_export
        from crs_tools.workspace import environment_export
        row, xml, _ = self.main
        cache = self.work / 'cache'
        folder = cache / 'baselines' / 'verified'
        folder.mkdir(parents=True)
        shutil.copytree(xml, folder / 'xml')
        (cache / 'baseline.json').write_text('{}')
        binding = {key: row[key] for key in ('repository_version', 'repository_id', 'platform')}
        header = dict(binding, root_id=row['root_id'], baseline_id='verified',
                      xml_fingerprint=configuration_export.fingerprint(configuration_export.index_files(xml)))
        config = dict(platform=row['platform'], cache_directory=str(cache), url=row['endpoint'])
        with patch('crs_tools.cache.repository_cache.repository_binding',return_value=binding), \
                patch('crs_tools.workspace.repository_baseline.header',return_value=header):
            source, _ = environment_export.export_component(None, row, config, self.work)
            self.assertEqual(source[0], row)
            (folder/'xml/Configuration.xml').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                environment_export.export_component(None, row, config, self.work)

    def test_missing_cf_baseline_uses_workspace_initialization(self):
        from crs_tools.workspace import environment_export
        row, _, _ = self.main
        cache = self.work / 'cache'
        config = dict(platform=row['platform'], cache_directory=str(cache), url=row['endpoint'])
        binding = {key: row[key] for key in ('repository_version', 'repository_id', 'platform')}
        repository = Mock()
        with patch('crs_tools.cache.repository_cache.repository_binding', return_value=binding), \
                patch('crs_tools.workspace.repository_baseline.initialize_workspace', return_value={'baseline_id': 'verified'}) as init, \
                patch('crs_tools.workspace.environment_export.partial_component', return_value=self.main) as component:
            source, proof = environment_export.export_component(repository, row, config, self.work)
        self.assertEqual((source, proof), (self.main, {}))
        target = cache / 'workspaces' / ('sync-' + row['repository_version'])
        init.assert_called_once_with(repository, dict(directory=str(target), allow_partial=True), config)
        component.assert_called_once_with(cache / 'baselines' / 'verified', profile=row['profile'],
                                          endpoint=row['endpoint'], number=row['number'])

    def test_only_extension_advances(self):
        head = self.publish(self.extra, self.main, expected=None)
        stage = Mock(side_effect=snapshot.import_tree)
        self.assertEqual(self.publish(self.main, self.extra, expected=head, stage=stage), head)
        stage.assert_not_called()
        target = self.make('extra', 3, 'Расширение')
        new = self.publish(self.main, target, expected=head, stage=stage)
        stage.assert_called_once()
        self.assertEqual(self.git.execute('diff', '--name-only', head, new, '--', 'src/cf').stdout, b'')
        manifest = json.loads(self.git.execute('show', new + ':' + snapshot.MANIFEST).stdout)
        self.assertEqual([r['number'] for r in manifest['components']], [9, 3])
        self.assertEqual(self.git.execute('for-each-ref', 'refs/crs-import').stdout, b'')
        with self.assertRaisesRegex(ValueError, 'branch changed'):
            self.publish(self.main, self.extra, expected=head)
        self.assertEqual(self.git.head(), new)

    def test_missing_partial_file_requires_confirmation(self):
        head = self.publish(self.main, expected=None)
        partial = self.make('primary', 10, coverage='partial', keep=False)
        with self.assertRaisesRegex(ValueError, 'deletion'):
            self.publish(partial, expected=head)
        self.assertEqual(self.git.head(), head)
        with self.assertRaisesRegex(ValueError, 'deletion'):
            self.publish(partial, expected=head, removal_sha256='0'*64)
        self.assertEqual(self.git.head(), head)

    def test_invalid_component_set_and_bad_digest(self):
        head = self.publish(self.main, self.extra, expected=None)
        for sources in ([self.extra], [self.main], [self.main, self.main]):
            with self.assertRaises(ValueError):
                self.publish(*sources, expected=head)
        target = self.make('extra', 3, 'Расширение')
        (target[1] / 'Configuration.xml').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            self.publish(self.main, target, expected=head)
        self.assertEqual(self.git.head(), head)

    def test_unsafe_paths(self):
        for name in ('../outside', '.git/config', 'x\\y', 'p\nq', 'a:stream', '/absolute'):
            with self.assertRaises(ValueError):
                snapshot.checked_path(name)

    def test_concurrent_tip_change_during_import(self):
        head = self.publish(self.main, expected=None)
        later = self.make('primary', 10)
        other = self.git.commit({'user.txt': b'local'}, 'concurrent commit', [head])
        def race(git, folder, files):
            tree = snapshot.import_tree(git, folder, files)
            git.execute('update-ref', git.source_ref, other, head)
            return tree
        with self.assertRaisesRegex(ValueError, 'Git XML operation failed'):
            self.publish(later, expected=head, stage=race)
        self.assertEqual(self.git.head(), other)

    def test_publishing_does_not_replace_local_edits(self):
        head = self.publish(self.main, expected=None)
        checkout = self.work / 'review'
        checkout.mkdir()
        index = self.work / 'review-index'
        self.git.execute('--work-tree=' + str(checkout), 'read-tree', '-u', '-m', head, index=index)
        path = checkout / 'src/cf/Configuration.xml'
        path.write_bytes(b'local edits')
        before = index.read_bytes()
        new = self.publish(self.make('primary', 10), expected=head)
        self.assertNotEqual(head, new)
        self.assertEqual(path.read_bytes(), b'local edits')
        self.assertEqual(before, index.read_bytes())

    def test_bootstrap_recovers_closed_probe_and_never_touches_an_existing_checkout(self):
        from crs_tools.onboarding import bootstrap as launch
        head = self.publish(self.main, self.extra, expected=None)
        config = self.registry(self.main, self.extra)
        report = {}
        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            self.assertEqual(launch.check_task(config, self.git, head, report), 'closed')
        name = report['task']
        receipt = 'refs/crs/bootstrap/' + name.removeprefix('crs-check-')
        branch = 'refs/heads/' + config['task_branch_prefix'] + name
        before = self.git.execute('show-ref').stdout
        self.assertNotIn(receipt.encode(), before)
        new = self.publish(self.main, self.make('extra', 3, 'Расширение'), expected=head)
        def repeat():
            with patch.object(launch, 'invoke', side_effect=AssertionError('unexpected task operation')):
                return launch.check_task(config, self.git, new, {})
        self.assertEqual(repeat(), 'reuse')
        self.git.execute('update-ref', receipt, head)
        self.assertEqual(repeat(), 'reuse')
        entry = config['tasks_directory']/name
        entry.mkdir()
        (entry/'local').write_bytes(b'local')
        with self.assertRaises(ValueError):
            repeat()
        self.assertEqual((entry/'local').read_bytes(), b'local')
        self.git.execute('update-ref', receipt, new)
        with self.assertRaisesRegex(ValueError, 'origin changed'):
            repeat()
        self.git.execute('update-ref', receipt, head)
        self.git.execute('update-ref', branch, new)
        with self.assertRaisesRegex(ValueError, 'origin changed'):
            repeat()

    def test_creation_competes_for_one_start_across_directories(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event
        head = self.publish(self.main, self.extra, expected=None)
        first = self.registry(self.main, self.extra)
        other = dict(first, task_branch_prefix='team/', tasks_directory=self.work/'other')
        params = dict(task='race', paths=['src/cf/Configuration.xml'])
        execute = Git.execute
        ready, barrier = Event(), Barrier(2, timeout=30)

        def intercept(git, *args, **kwargs):
            if 'update-ref' in args and '--stdin' in args:
                ready.set()
                barrier.wait()
            return execute(git, *args, **kwargs)

        def attempt(config):
            try:
                return agent_worktree.create(config, params)
            except agent_worktree.WorktreeError:
                return None

        with patch.object(Git, 'execute', intercept), ThreadPoolExecutor(2) as pool:
            left = pool.submit(attempt, first)
            self.assertTrue(ready.wait(30))
            right = pool.submit(attempt, other)
            results = [left.result(), right.result()]
        self.assertEqual(results.count(None), 1)
        winner = next(result for result in results if result)
        config, loser = (first, other) if results[0] else (other, first)
        task = agent_worktree.Task(self.git, 'race', config)
        self.assertEqual((task.start, task.head(), task.branch), (head, head, winner['branch']))
        self.assertFalse((loser['tasks_directory']/'race').exists())
        refs = self.git.execute('show-ref').stdout.decode().splitlines()
        self.assertEqual({line.split()[1] for line in refs}, {self.git.source_ref,
                         'refs/heads/' + task.branch, 'refs/crs/tasks/race/start'})

    def test_creation_preserves_uncertain_and_dirty_checkouts(self):
        head = self.publish(self.main, self.extra, expected=None)
        newer = self.publish(self.make('primary', 10), self.extra, expected=head)
        self.git.execute('update-ref', self.git.source_ref, head, newer)
        config = self.registry(self.main, self.extra)
        execute = Git.execute
        (self.git.directory/'info').mkdir(exist_ok=True)
        (self.git.directory/'info/exclude').write_text('private.txt\n')

        def intercept(git, *args, **kwargs):
            if 'update-ref' in args and '--stdin' in args:
                directory = kwargs['worktree']
                if directory.name == 'late':
                    execute(git, 'update-ref', git.source_ref, newer, head)
                elif directory.name == 'private':
                    (directory/'private.txt').write_text('retain')
                    raise ValueError('Interrupted')
                else:
                    execute(git, *args, **kwargs)
                    raise ValueError('Lost response')
            return execute(git, *args, **kwargs)

        with patch.object(Git, 'execute', intercept):
            for name in ('published', 'private', 'late'):
                message = 'could not create' if name == 'late' else 'unfinished task directory'
                with self.assertRaisesRegex(agent_worktree.WorktreeError, message):
                    agent_worktree.create(config, dict(task=name, paths=['src/cf/Configuration.xml']))
        task = agent_worktree.Task(self.git, 'published', config)
        self.assertEqual((task.start, task.head()), (head, head))
        self.assertEqual((self.work/'tasks/private/private.txt').read_text(), 'retain')
        self.assertFalse((self.work/'tasks/late').exists())
        self.assertEqual(self.git.head(), newer)
        self.assertNotRegex(self.git.execute('show-ref').stdout.decode(), 'late|private')

    def test_create_sparse_task_from_local_environment(self):
        head = self.publish(self.main, self.extra, expected=None)
        config = self.registry(self.main, self.extra)
        paths = ['src/cf/CommonModules/Имя модуля', 'src/cfe/Расширение/CommonModules/Имя модуля']
        request = cli.validate(dict(schema=1, action='workspace.create', profile='test',
                                    params=dict(task='KA-42', paths=paths, expected_commit=head)))
        with patch.object(Path, 'home', side_effect=AssertionError('unexpected client home')), \
                patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            result = cli.backend(request, config)
            checkout = Path(result['directory'])
            self.assertEqual(checkout, self.work/'tasks/KA-42')
            self.assertEqual(checkout, Path(result['entry']).resolve(strict=True))
            self.assertFalse(agent_worktree._is_link(checkout.lstat()))
            self.assertEqual(result['branch'], 'codex/KA-42')
            self.assertEqual(result['base_commit'], head)
            self.assertEqual([r['number'] for r in result['components']], [9, 2])
            self.assertEqual(self.git.execute('branch', '--show-current', worktree=checkout).stdout.strip(), b'codex/KA-42')
            names = {p.relative_to(checkout).as_posix() for p in checkout.rglob('*') if p.is_file() and p.name != '.git'}
            self.assertEqual(names, {snapshot.MANIFEST, 'src/cf/Configuration.xml', 'src/cfe/Расширение/Configuration.xml',
                                     *(name + '/Ext/Module.bsl' for name in paths)})
            self.assertEqual(result['files'], sorted(names))
            for name in names:
                self.assertEqual((checkout/name).read_bytes(), self.git.execute('show', head + ':' + name).stdout)
            target = checkout / paths[0] / 'Ext/Module.bsl'
            target.write_bytes(b'local edits')
            with self.assertRaisesRegex(cli.CLIError, 'already exists'):
                cli.backend(request, config)
            self.assertEqual(target.read_bytes(), b'local edits')
            self.assertEqual(self.git.head(), head)

    def test_create_selects_declaration_and_ancestors_without_sibling_forms(self):
        _, folder, files = self.main
        for name in ('Catalogs/A.xml', 'Catalogs/A/Forms/Main.xml', 'Catalogs/A/Forms/Main/Ext/Form.xml',
                     'Catalogs/A/Forms/Main/Ext/Form/Module.bsl', 'Catalogs/A/Forms/Other.xml'):
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')
            files[name] = dict(bytes=1, sha256=sha256(b'x').hexdigest())
        row = self.main[0]
        main = git_baseline.component(profile=row['profile'], endpoint=row['endpoint'], binding=row, number=9,
                                  directory=folder, files=files, coverage='partial')
        head = self.publish(main, expected=None)
        name = 'src/cf/Catalogs/A/Forms/Main'
        self.assertEqual(set(agent_worktree.selection(self.git, head, [name+'.xml'], [row])),
                         {snapshot.MANIFEST, 'src/cf/Configuration.xml', 'src/cf/Catalogs/A.xml', name+'.xml',
                          name+'/Ext/Form.xml', name+'/Ext/Form/Module.bsl'})

    def test_create_rejects_stale_unknown_or_rebound_input_before_checkout(self):
        head = self.publish(self.main, expected=None)
        config = self.registry(self.main)
        params = dict(task='Conflict', paths=['src/cf/Configuration.xml'])
        with patch.object(agent_worktree, 'checkout', side_effect=AssertionError('unexpected checkout')):
            for changes, error in [(dict(expected_commit='f'*40), 'expected_commit'),
                                   (dict(paths=['src/cf/Missing.xml']), 'absent'),
                                   (dict(paths=['src/cfe/Missing/Configuration.xml']), 'binding')]:
                with self.assertRaisesRegex(ValueError, error):
                    agent_worktree.create(config, dict(params, **changes))
            config['document']['repositories']['primary']['url'] = 'tcp://localhost:1542/other'
            with self.assertRaisesRegex(ValueError, 'binding'):
                agent_worktree.create(config, params)
        self.assertEqual(self.git.head(), head)

    def test_create_rejects_invalid_cli_requests(self):
        params = dict(task='Issue-1', paths=['src/cf/Configuration.xml'])
        for bad in (dict(task='../test'), dict(task='storage/test'), dict(task='CON'), dict(task='x.lock'),
                    dict(paths=[]), dict(paths=['src/cf/../module']), dict(paths=['src/cf/*.xml']),
                    dict(paths=['src/cf']), dict(paths=['src/cfe/X']), dict(paths=['src/cf/.git/config']),
                    dict(expected_commit='HEAD'), dict(directory='custom'), dict(paths=params['paths']*2)):
            with self.assertRaises(cli.CLIError):
                cli.validate(dict(schema=1, action='workspace.create', profile='test', params=dict(params, **bad)))

    def test_create_preserves_preexisting_directory(self):
        head = self.publish(self.main, expected=None)
        checkout = self.work / 'tasks/Existing'
        checkout.mkdir(parents=True)
        marker = checkout / 'notes'
        marker.write_bytes(b'work')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            agent_worktree.create(self.registry(self.main), dict(task='Existing', paths=['src/cf/Configuration.xml']))
        self.assertEqual(marker.read_bytes(), b'work')
        self.assertEqual(self.git.head(), head)

    def environment_status(self, config, **params):
        request = cli.validate(dict(schema=1, action='workspace.status', profile='test', params=params))
        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            return cli.run_configured(request, config)

    def lifecycle(self, action, **params):
        request = cli.validate(dict(schema=1, action='workspace.' + action, profile='test',
                                    params=dict(task=self.task['task'], **params)))
        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            return cli.backend(request, self.config)

    def test_status_shares_one_inventory_and_base_but_rechecks_each_task(self):
        self.task_checkout()
        agent_worktree.create(self.config, dict(task='Update-2', paths=[self.path]))
        (self.directory/self.path).write_bytes(b'local edit')
        self.publish(self.make('primary', 10), self.extra, expected=self.head)
        execute = Git.execute
        commands = []

        def capture(git, *args, **kwargs):
            commands.append(args)
            return execute(git, *args, **kwargs)

        with patch.object(Git, 'execute', capture):
            tasks = self.environment_status(self.config)['tasks']
        self.assertEqual([tasks[name]['dirty_files'] for name in sorted(tasks)], [1, 0])
        self.assertEqual({row['status'] for row in tasks.values()}, {'behind'})
        self.assertEqual(sum(cmd[:2] == ('worktree', 'list') for cmd in commands), 1)
        self.assertEqual(sum('merge-base' in cmd for cmd in commands), 1)
        self.assertEqual(commands.count(('show', self.head + ':' + snapshot.MANIFEST)), 1)
        self.assertFalse(any('diff' in cmd for cmd in commands))

        registered = agent_worktree.registered_tasks
        def advance(git, config):
            records = list(registered(git, config))
            self.local('commit', '--allow-empty', '-m', 'moved concurrently')
            return records

        with patch.object(agent_worktree, 'registered_tasks', advance):
            tasks = self.environment_status(self.config)['tasks']
        self.assertEqual(tasks['Update-1']['status'], 'invalid')
        self.assertEqual(tasks['Update-2']['status'], 'behind')
        latest = self.environment_status(self.config)['tasks']['Update-1']
        self.assertEqual(latest['status'], 'behind')
        self.assertNotEqual(latest['task_commit'], self.head)

    def test_task_head_reads_current_branch_and_commit_in_one_call(self):
        self.task_checkout()
        task = agent_worktree.Task(self.git, self.task['task'], self.config)
        with patch.object(task, 'run', wraps=task.run) as run:
            self.assertEqual(task.head(), self.head)
            run.assert_called_once_with('rev-parse', 'HEAD', '--symbolic-full-name', 'HEAD')
        for raw in (b'', (self.head+'\n').encode(), b'HEAD\nrefs/heads/codex/Update-1\n',
                    (self.head+'\nrefs/heads/'+task.branch+'\nextra\n').encode()):
            with patch.object(task, 'run', return_value=raw), self.assertRaises(agent_worktree.WorktreeError):
                task.head()
        self.local('switch', '-c', 'codex/Another')
        with self.assertRaisesRegex(agent_worktree.WorktreeError, 'switched'):
            task.head()
        self.local('switch', '--detach', self.head)
        with self.assertRaisesRegex(agent_worktree.WorktreeError, 'switched'):
            task.head()

    def test_close_excludes_late_update_of_the_same_task(self):
        self.task_checkout()
        self.publish(self.make('primary',10), self.extra, expected=self.head)
        preview = self.lifecycle('close')
        self.assertTrue(preview['ready'])
        self.assertFalse((self.git.directory/'crs-task-locks').exists())
        execute = Git.execute
        attempts = []
        def compete(git, *args, **kwargs):
            if 'worktree' in args and 'remove' in args:
                with self.assertRaisesRegex(cli.CLIError, 'Task is busy') as error:
                    self.update_task(dry_run=False)
                attempts.append(error.exception.code)
            return execute(git, *args, **kwargs)
        with patch.object(Git, 'execute', compete):
            result = self.lifecycle('close', dry_run=False, expected_task_commit=preview['task_commit'])
        self.assertTrue(result['closed'])
        self.assertEqual(attempts, ['workspace_conflict'])
        for ref in (result['branch'], 'refs/crs/tasks/Update-1/start'):
            self.assertEqual(self.git.execute('rev-parse',ref).stdout.decode().strip(), self.head)

    def test_task_lock_cannot_modify_a_linked_file_or_directory(self):
        config = dict(git_directory=self.git.directory)
        params = dict(task='Only')
        with agent_worktree.guard(config, 'workspace.edit', params):
            pass
        folder = self.git.directory/'crs-task-locks'
        lock, = folder.iterdir()
        lock.unlink()
        outside = self.work/'outside'
        outside.mkdir()
        foreign = outside/'keep'
        foreign.touch()
        os.link(foreign,lock)
        with self.assertRaisesRegex(ValueError,'private lock file'):
            with agent_worktree.guard(config, 'workspace.edit', params):
                self.fail('Accepted a shared lock file')
        self.assertEqual(foreign.read_bytes(),b'')
        lock.unlink()
        folder.rmdir()
        agent_worktree._join(outside,folder)
        try:
            with self.assertRaisesRegex(ValueError,'lock directory'):
                with agent_worktree.guard(config, 'workspace.edit', params):
                    self.fail('Accepted a redirected lock directory')
            self.assertEqual(list(outside.iterdir()),[foreign])
        finally:
            folder.unlink() if folder.is_symlink() else folder.rmdir()

    def test_preparation_excludes_other_writers_until_process_exit(self):
        import subprocess
        self.task_checkout(['src/cf/Configuration.xml'])
        source = cli.ROOT / "src"
        program = """import sys
sys.path.insert(0, sys.argv[1])
from crs_tools.workspace.tasks import worktree as agent_worktree
with agent_worktree.guard(dict(git_directory=sys.argv[2]), 'workspace.prepare', dict(task=sys.argv[3])):
    print('ready',flush=True)
    sys.stdin.read()
"""
        with subprocess.Popen([sys.executable,'-I','-B','-c',program,str(source),
                               str(self.git.directory),self.task['task']], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as holder:
            try:
                self.assertEqual(holder.stdout.readline().strip(), b'ready')
                self.assertTrue(self.lifecycle('close')['ready'])
                self.assertTrue(self.update_task()['ready'])
                self.task_diff()
                for action, params in (
                        ('edit',dict(paths=[self.path])),
                        ('prepare',dict(expected_diff_sha256='0'*64,output_directory=str(self.work/'out'))),
                        ('create',dict(paths=[self.path])),
                        ('close',dict(expected_task_commit=self.head,dry_run=False))):
                    with self.assertRaisesRegex(cli.CLIError,'Task is busy'):
                        self.lifecycle(action,**params)
                other=cli.validate(dict(schema=1,action='workspace.create',profile='test',
                                        params=dict(task='Other',paths=[self.path])))
                self.assertEqual(cli.backend(other,self.config)['branch'],'codex/Other')
                self.assertFalse((self.directory/self.path).exists())
                self.assertFalse((self.work/'out').exists())
            finally:
                holder.kill()
                holder.wait(timeout=10)
        self.assertEqual(self.lifecycle('edit',paths=[self.path])['added_files'],[self.path])

    def test_task_edit_start_status_and_close(self):
        self.task_checkout(['src/cf/Configuration.xml'])
        entry = self.work / 'tasks' / 'Update-1'
        self.assertEqual(entry.resolve(strict=True), self.directory)
        first = self.lifecycle('edit', paths=[self.path], expected_task_commit=self.head)
        self.assertEqual(first['added_files'], [self.path])
        self.assertFalse((entry/self.other).exists())
        (entry/self.path).write_bytes(b'local edits')
        added = self.lifecycle('edit', paths=[self.other])
        self.assertIn(self.other, added['added_files'])
        self.assertEqual(self.lifecycle('edit', paths=[self.other])['added_files'], [])
        self.assertEqual((entry/self.path).read_bytes(), b'local edits')
        self.assertFalse(self.lifecycle('close', dry_run=False, expected_task_commit=self.head)['ready'])
        self.local('add', self.path)
        self.assertFalse(self.lifecycle('close')['ready'])
        self.local('commit', '-m', 'local work')
        new = self.publish(self.main, self.make('extra', 3, 'Расширение'), expected=self.head)
        self.assertEqual(self.environment_status(self.config)['tasks']['Update-1']['status'], 'behind')
        updated = self.update_task(dry_run=False)
        self.assertEqual(updated['start_commit'], self.head)
        report = self.environment_status(self.config)['tasks']['Update-1']
        self.assertEqual((report['base_commit'], report['start_commit']), (new, self.head))
        self.assertEqual(report['status'], 'ready')
        preview = self.lifecycle('close')
        self.assertTrue(preview['ready'])
        self.assertFalse(preview['closed'])
        with self.assertRaises(cli.CLIError):
            self.lifecycle('close', dry_run=False, expected_task_commit=self.head)
        leftover = entry / 'unsaved'
        leftover.write_bytes(b'keep')
        params = dict(dry_run=False, expected_task_commit=preview['task_commit'])
        self.assertFalse(self.lifecycle('close', **params)['closed'])
        self.assertEqual(leftover.read_bytes(), b'keep')
        leftover.unlink()
        self.assertTrue(self.lifecycle('close', **params)['closed'])
        self.assertFalse(os.path.lexists(entry))
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.environment_status(self.config)['tasks'], {})
        self.assertEqual(self.git.execute('show', 'codex/Update-1:' + self.path).stdout, b'local edits')
        self.assertEqual(self.git.execute('rev-parse', 'refs/crs/tasks/Update-1/start').stdout.decode().strip(), self.head)

    def test_custom_layout_and_prefix(self):
        self.task_checkout(['src/cf/Configuration.xml'], tasks_directory='Работа/Задачи',
                           task_branch_prefix='team/feature')
        self.assertEqual(self.directory, self.work/'Работа/Задачи/Update-1')
        self.assertEqual(self.local('branch', '--show-current'), b'team/feature/Update-1')
        self.assertEqual(self.lifecycle('edit', paths=[self.other])['branch'], 'team/feature/Update-1')
        state = self.environment_status(self.config)
        self.assertEqual(state['tasks_directory'], str(self.directory.parent))
        self.assertEqual(state['task_branch_prefix'], 'team/feature/')
        self.assertEqual(state['tasks']['Update-1']['start_commit'], self.head)
        target = self.publish(self.main, self.make('extra', 3, 'Расширение'), expected=self.head)
        self.assertEqual(self.update_task(dry_run=False)['task_commit'], target)
        self.assertEqual(self.lifecycle('diff', sync=False)['branch'], 'team/feature/Update-1')
        self.assertTrue(self.lifecycle('close', dry_run=False, expected_task_commit=target)['closed'])
        self.assertFalse(self.directory.exists())
        self.assertFalse((self.work/'tasks').exists())

    def test_task_layout_rejects_reserved_or_shared_paths(self):
        config = self.registry(self.main)
        document = config['document']
        env = document['environments']['test']
        env['source_directory'] = 'sources'
        document['repositories']['primary'].update(cache_directory='data/cache', shared_native_directory='shared')
        for key, values in [('tasks_directory', ['', None, 1, '.', 'xml.git/sub', 'sources/cf', 'data', 'shared']),
                            ('task_branch_prefix', ['', None, 1, 'refs/heads', 'storage', 'storage/dev/',
                                                    'bad//prefix', '../x', 'bad..prefix', 'codex/crs-work'])]:
            for value in values:
                env[key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    agent_environment.settings(document, config['config_path'], 'test')
            del env[key]
        self.assertFalse((self.work/'tasks').exists())

    def test_task_legacy_entry_and_link_protection(self):
        self.task_checkout(['src/cf/Configuration.xml'])
        entry = self.work / 'tasks' / 'Update-1'
        self.directory = self.work/'old-client/worktrees/Update-1/xml'
        self.directory.parent.mkdir(parents=True)
        self.git.execute('worktree', 'move', entry, self.directory)
        self.config['task_branch_prefix'] = 'feature/'
        self.git.execute('update-ref', '-d', 'refs/crs/tasks/Update-1/start', self.head)
        self.assertIsNone(self.environment_status(self.config)['tasks']['Update-1']['entry'])
        with self.assertRaisesRegex(cli.CLIError, 'workspace.edit'):
            self.lifecycle('close')
        entry.mkdir()
        with self.assertRaises(cli.CLIError):
            self.lifecycle('edit', paths=[self.path])
        entry.rmdir()
        result = self.lifecycle('edit', paths=[self.path])
        self.assertIsNone(result['start_commit'])
        self.assertEqual(Path(result['entry']).resolve(), self.directory)
        shared = self.work/'shared'
        os.link(entry/self.path, shared)
        with self.assertRaisesRegex(cli.CLIError, 'independent'):
            self.lifecycle('edit', paths=[self.other])
        self.assertEqual(self.environment_status(self.config)['tasks']['Update-1']['status'], 'invalid')
        shared.unlink()
        outside = self.work/'outside'
        outside.mkdir()
        agent_worktree._join(outside, self.directory/'src/cfe')
        with self.assertRaisesRegex(cli.CLIError, 'link'):
            self.lifecycle('edit', paths=[self.other])
        self.assertFalse(list(outside.iterdir()))
        link = self.directory/'src/cfe'
        link.unlink() if link.is_symlink() else link.rmdir()
        new = self.publish(self.make('primary', 10), self.extra, expected=self.head)
        self.assertEqual(self.update_task(dry_run=False)['task_commit'], new)
        self.assertEqual(self.lifecycle('close')['branch'], 'codex/Update-1')
        self.assertTrue(self.lifecycle('close', dry_run=False, expected_task_commit=new)['closed'])
        self.assertFalse(os.path.lexists(entry))
        self.assertTrue(outside.is_dir())

    def test_task_close_ignored_hidden_and_switched_branch(self):
        self.task_checkout()
        (self.git.directory/'info/exclude').write_text('ignored.local\n')
        ignored = self.directory/'ignored.local'
        ignored.write_bytes(b'local')
        params = dict(dry_run=False, expected_task_commit=self.head)
        self.assertFalse(self.lifecycle('close', **params)['closed'])
        self.assertEqual(ignored.read_bytes(), b'local')
        ignored.unlink()
        self.local('update-index', '--assume-unchanged', self.path)
        (self.directory/self.path).write_bytes(b'invisible')
        with self.assertRaises(cli.CLIError):
            self.lifecycle('close', **params)
        self.local('switch', '-c', 'codex/Another')
        with self.assertRaises(cli.CLIError):
            self.lifecycle('close', **params)
        self.assertEqual((self.directory/self.path).read_bytes(), b'invisible')

    def test_extension_delta_retry_and_local_edit(self):
        old = self.publish(self.main, self.extra, expected=None)
        new = self.publish(self.main, self.make('extra', 3, 'Расширение'), expected=old)
        root = self.work/'src'
        (root/'cfe').mkdir(parents=True)
        def apply(head):
            row = snapshot.read_snapshot(self.git, head, 'test')['src/cfe/Расширение']
            return environment_sources._extension(self.git, root, row)
        apply(old)
        dest = root/'cfe/Расширение'
        fixed = (dest/'Configuration.xml').stat()
        module = dest/'CommonModules/Имя модуля/Ext/Module.bsl'
        replace = os.replace
        def interrupt(src, dst):
            if dst == module:
                raise OSError('interrupted')
            replace(src, dst)
        with patch.object(self.git, 'files', side_effect=AssertionError('full Git export')):
            with patch.object(os, 'replace', side_effect=interrupt), self.assertRaisesRegex(OSError, 'interrupted'):
                apply(new)
            module.write_bytes(b'local')
            with self.assertRaisesRegex(ValueError, 'edited'):
                apply(new)
            self.assertEqual(module.read_bytes(), b'local')
            module.write_bytes(b'// 2\r\n')
            self.assertEqual(apply(new)[0], 1)
            self.assertEqual(apply(new)[0], 0)
        self.assertTrue(os.path.samestat(fixed, (dest/'Configuration.xml').stat()))
        self.assertEqual(module.read_bytes(), b'// 3\r\n')

    def test_status_waits_for_active_sync(self):
        self.publish(self.main, expected=None)
        config = self.registry(self.main)
        def run(*args):
            with agent_sync.timed('git.publish'):
                status = self.environment_status(config)
                self.assertEqual(status['next_action'],'wait_for_sync')
                self.assertEqual(status['sync_progress'][0]['stage'],'git.publish')
            return dict(ready=True)
        agent_sync.sync_report.track(run,config,dict(dry_run=False))
        self.assertFalse(self.environment_status(config)['sync_progress'])

    def test_status_task_no_sync_or_merge(self):
        self.task_checkout()
        module = self.directory / self.path
        module.write_bytes(b'local')
        initial = self.environment_status(self.config, task='Update-1')
        self.assertTrue(initial['local_ready'])
        self.assertEqual(initial['task']['dirty_files'], 1)
        self.assertEqual(initial['server'], dict(status='not_checked', checked=False, checked_at=None))
        self.assertEqual(initial['sources']['status'], 'not_configured')
        self.assertIsNone(initial['next_action'])
        new = self.publish(self.make('primary', 10), self.extra, expected=self.head)
        after = self.environment_status(self.config, task='Update-1')
        self.assertEqual(after['next_action'], 'workspace.update')
        self.assertEqual(after['task']['status'], 'behind')
        self.assertEqual(after['task']['base_commit'], self.head)
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        self.assertEqual(module.read_bytes(), b'local')
        self.assertEqual(self.git.head(), new)
        with patch.object(cli, 'update_environment', return_value=dict(commit=new, ready=False, dry_run=True,
                components=[dict(path='src/cf', action='blocked', reason='connection_error')])) as preview:
            result = self.environment_status(self.config, task='Update-1', check_remote=True)
            preview.assert_called_once_with(self.config, dict(dry_run=True))
            self.assertFalse(result['server']['checked'])
            self.assertIsNone(result['server']['checked_at'])
            self.assertEqual(result['next_action'], 'workspace.sync')

    def test_status_checks_published_markers_without_opening_cf(self):
        head = self.publish(self.main, self.extra, expected=None)
        config = self.registry(self.main, self.extra)
        source = self.work / 'src'
        config['source_directory'] = source
        config['document']['repositories']['primary'].update(cache_directory='cache',
            rlm=dict(directory='src/cf', executable='indexer'))
        self.assertFalse(self.environment_status(config)['local_ready'])
        self.assertFalse(source.exists())
        self.assertFalse((self.work / 'cache').exists())
        cache = self.work / 'cache'
        generation, baseline = 'a'*32, 'b'*32
        native = cache / 'generations' / generation
        native.mkdir(parents=True)
        (native / 'base.cf').touch()
        (native / 'repository-state.json').touch()
        (cache / 'current.json').write_text(json.dumps(dict(generation=generation, state_sha256='0'*64)))
        main = self.main[0]
        binding = {k: main[k] for k in ('repository_id','repository_version','root_id','platform')}
        info = dict(binding, schema=1, baseline_id=baseline, kind='partial', cache_generation=generation,
                    working_directory=str(self.work/'legacy'))
        folder = cache / 'baselines' / baseline
        folder.mkdir(parents=True)
        raw = json.dumps(info).encode()
        (folder / 'manifest.json').write_bytes(raw)
        (cache / 'baseline.json').write_text(json.dumps(dict(baseline_id=baseline, workspace_layout='git',
                                                              manifest_sha256=sha256(raw).hexdigest())))
        rows = snapshot.read_snapshot(self.git, head, 'test')
        for path in rows:
            (self.work / path).mkdir(parents=True)
            (self.work / path / 'Configuration.xml').touch()
        marker = source / '.crs-sources.json'
        view = dict(schema=1, environment='test', commit=head, baseline_id=baseline,
                    components={path: row['tree'] for path, row in rows.items()})
        marker.write_text(json.dumps(dict(view, status='pending')))
        pending = self.environment_status(config)
        self.assertEqual(pending['sources']['status'], 'pending')
        self.assertEqual(pending['next_action'], 'workspace.sync')
        marker.write_text(json.dumps(dict(view, status='ready')))
        index = self.work / 'shared/rlm/index' / 'rlm.db'
        index.parent.mkdir(parents=True)
        index.touch()
        profile = dict(index_directory=str(index.parent), executable=str(self.work/'indexer'), compact=False)
        side = source / '.cf.crs.json'
        state = dict(info, profile=profile, status='ready', index_file=str(index), counts=dict(modules=1, methods=2))
        for invalid in ({}, {'commit':'0'*40}, {'tree':'1'*40}, {'index_sha256':'2'*64}):
            side.write_text(json.dumps(dict(state, **invalid)))
            self.assertEqual(self.environment_status(config)['rlm']['status'], 'stale')
            state.update(commit=head, tree=rows['src/cf']['tree'], index_sha256=rows['src/cf']['index_sha256'])
        side.write_text(json.dumps(state))
        self.assertEqual(self.environment_status(config)['rlm']['status'], 'stale')
        state['extension_trees'] = {str(self.work / path): row['tree']
                                    for path, row in rows.items() if path != 'src/cf'}
        side.write_text(json.dumps(state))
        read = Path.read_bytes
        def guarded(path):
            self.assertNotIn(path.name, ('base.cf', 'repository-state.json', 'rlm.db'))
            return read(path)
        with patch.object(Path, 'read_bytes', guarded):
            result = self.environment_status(config)
        self.assertTrue(result['local_ready'], result)
        self.assertEqual(result['rlm']['methods'], 2)
        pointer = cache / 'baseline.json'
        switched = pointer.read_bytes()
        (folder/'xml').mkdir()
        pointer.write_text(json.dumps(dict(baseline_id=baseline, manifest_sha256=sha256(raw).hexdigest())))
        old = self.environment_status(config, preview_cleanup=True)
        self.assertFalse(old['local_ready'])
        self.assertEqual(old['xml']['status'], 'migration_required')
        self.assertEqual(old['next_action'], 'workspace.init')
        self.assertNotIn(str(self.work/'legacy'), json.dumps(old))
        pointer.write_bytes(switched)
        self.assertTrue(self.environment_status(config)['local_ready'])
        index.unlink()
        self.assertEqual(self.environment_status(config)['rlm']['status'], 'missing')
        (folder / 'manifest.json').write_bytes(b'{}')
        self.assertEqual(self.environment_status(config)['xml']['status'], 'invalid')

    def test_status_rejects_bad_options_and_binding(self):
        config = self.registry(self.main, self.extra)
        for params in (dict(task='../x'), dict(check_remote=1), dict(dry_run=False), dict(sync=True)):
            with self.assertRaises(cli.CLIError):
                self.environment_status(config, **params)
        self.publish(self.main, self.extra, expected=None)
        config['document']['repositories']['primary'].update(url='tcp://localhost:1542/other')
        result = self.environment_status(config)
        self.assertFalse(result['local_ready'])
        self.assertEqual(result['components'][0]['status'], 'binding_changed')
        self.assertNotIn('tcp://', json.dumps(result))

    def task_checkout(self, paths=None, **layout):
        self.head = self.publish(self.main, self.extra, expected=None)
        self.config = self.registry(self.main, self.extra)
        if layout:
            doc = self.config['document']
            doc['environments']['test'].update(layout)
            self.config = agent_environment.settings(doc, self.config['config_path'], 'test')
        self.task = dict(task='Update-1', sync=False)
        self.path = 'src/cf/CommonModules/Имя модуля/Ext/Module.bsl'
        self.other = 'src/cfe/Расширение/CommonModules/Имя модуля/Ext/Module.bsl'
        result = agent_worktree.create(self.config, dict(task=self.task['task'], paths=paths or [self.path,self.other]))
        self.directory = Path(result['directory'])

    def local(self, *args):
        return self.git.execute(*args, worktree=self.directory).stdout.strip()

    def update_task(self, **params):
        request = cli.validate(dict(schema=1, action='workspace.update', profile='test', params=dict(self.task, **params)))
        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            return cli.backend(request, self.config)

    layout = (b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
              b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.20">'
              b'<AutoTitle>false</AutoTitle><ChildItems><UsualGroup name="Panel" id="1">'
              b'<ShowTitle>false</ShowTitle><ChildItems>\r\n'
              b'<InputField name="First" id="2"><Width>11</Width><ReadOnly>false</ReadOnly>'
              b'<Events><Event name="OnChange">Changed</Event></Events></InputField>'
              b'<InputField name="Second" id="3"><Width>12</Width></InputField>'
              b'</ChildItems></UsualGroup></ChildItems>'
              b'<Attributes><Attribute name="Data" id="1"><Title>Data</Title></Attribute></Attributes>'
              b'<Commands><Command name="Run" id="1"><Action callType="Before">BeforeRun</Action>'
              b'<Action callType="After">AfterRun</Action></Command></Commands>'
              b'<BaseForm><ChildItems><InputField name="First" id="2"><Width>11</Width>'
              b'</InputField></ChildItems></BaseForm></Form>')

    def test_update_form_independent_properties_and_owners(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        base = self.layout
        local = base.replace(b'>11<', b'>14<', 1).replace(b'BeforeRun', b'BeforeTask')
        remote = base.replace(b'>12<', b'>17<').replace(b'AfterRun', b'AfterTask')
        remote = remote.replace(b'ReadOnly>false', b'ReadOnly>true').replace(b'Changed', b'NewHandler')
        expected = remote.replace(b'>11<', b'>14<', 1).replace(b'BeforeRun', b'BeforeTask')
        self.assertEqual(merge_properties(base, local, remote, form=True), expected)
        self.assertEqual(merge_properties(base, remote, local, form=True), expected)
        self.assertEqual(merge_properties(base, local, local, form=True), local)
        with self.assertRaises(ValueError):
            merge_properties(base, local, remote)

    def test_update_form_optional_properties_and_structure(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        base = self.layout.replace(b'2.20', b'2.21')
        new = b'\r\n\t<Visible>false</Visible>'
        insert = lambda data: data.replace(b'<Events>', new + b'<Events>')
        remote = base.replace(b'>11<', b'>21<', 1)
        self.assertEqual(merge_properties(base, insert(base), remote, form=True), insert(remote))
        self.assertEqual(merge_properties(insert(base), base, insert(remote), form=True), remote)
        for other in (base.replace(b'>11<', b'>91<', 1),
                      base.replace(b'id="2"', b'id="99"', 1),
                      base.replace(b'id="3"', b'id="2"'),
                      base.replace(b'Second', b'First'),
                      base.replace(b'First', b'Renamed', 1),
                      base.replace(b'InputField', b'LabelField'),
                      base.replace(b'<Width>12', b'<Width>1</Width><Width>12'),
                      base.replace(b'</BaseForm>', b'<Title>base</Title></BaseForm>'),
                      base.replace(b'2.21', b'2.22'), b'<Form/>', base[:-1]):
            with self.subTest(other=other[:50]), self.assertRaises(ValueError):
                merge_properties(base, remote, other, form=True)
        with self.assertRaises(ValueError):
            merge_properties(base, remote, base.replace(b'<Width>11</Width>', b'', 1), form=True)

    def control_tree(self, first, second=(), third=(), *, edited=(), omitted=False):
        def bucket(group, items):
            inner = ''.join(f'<InputField name="Item{uid}" id="{uid}"><Width>'
                            f'{45 if uid in edited else 10}</Width></InputField>' for uid in items)
            start = f'<UsualGroup name="Group{group}" id="{group}"'
            if not items and omitted:
                return start + '/>'
            return start + '><ChildItems>' + inner + '</ChildItems></UsualGroup>'
        groups = ''.join(bucket(g, items) for g, items in enumerate((first, second, third), 81))
        return ('<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21"><ChildItems>'
                + groups + '</ChildItems><BaseForm><ChildItems><InputField name="Item1" id="1"/>'
                '</ChildItems></BaseForm></Form>').encode('utf-8-sig')

    def test_update_form_tree_combinations(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        make = self.control_tree
        base = make('123', '45')
        for left, right, expected in [
            (make('163', '45'), make('123', '457'), make('163', '457')),
            (make('6123', '45'), make('1237', '45'), make('61237', '45')),
            (make('13', '425'), make('123', '45', edited='2'), make('13', '425', edited='2')),
            (make('312', '45'), make('123', '54'), make('312', '54')),
            (make('132', '45'), make('123', '45', edited='23'), make('132', '45', edited='23')),
            (make('23', '45'), make('12', '45'), make('2', '45')),
            (make('123', '45', '6'), make('123', '45', edited='1'), make('123', '45', '6', edited='1')),
            (make('1236', '45'), make('1236', '45'), make('1236', '45')),
        ]:
            with self.subTest(left=left, right=right):
                self.assertEqual(merge_properties(base, left, right, form=True), expected)
                self.assertEqual(merge_properties(base, right, left, form=True), expected)

    def test_update_form_tree_first_and_last_root_item(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        base = (b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21">'
                b'<Width>10</Width>\r\n\t<Attributes/></Form>')
        new = base.replace(b'<Attributes/>', b'<ChildItems><Button id="4" name="New"/></ChildItems>\r\n\t<Attributes/>')
        wider = lambda raw: raw.replace(b'>10<', b'>20<')
        self.assertEqual(merge_properties(base, new, wider(base), form=True), wider(new))
        self.assertEqual(merge_properties(new, base, wider(new), form=True), wider(base))

    def test_update_form_tree_cycle_and_disjoint_reorders(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        make = self.control_tree
        self.assertEqual(merge_properties(make('1234'), make('2134'), make('1243'), form=True),
                         make('2143'))
        def group(uid, body=b''):
            return b'<UsualGroup name="G' + uid + b'" id="' + uid + b'"><ChildItems>' + body + b'</ChildItems></UsualGroup>'
        def form(body):
            return b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.20"><ChildItems>' + body + b'</ChildItems></Form>'
        first, second = group(b'1'), group(b'2')
        with self.assertRaises(ValueError):
            merge_properties(form(first + second), form(group(b'1', second)), form(group(b'2', first)), form=True)

    def test_update_form_tree_nested_move_with_indentation(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        from crs_tools.changes.xml_compare import indent_element_containers
        from xml.etree import ElementTree as ET

        def layout(nested, width):
            item = (b'<InputField id="1" name="Item"><Width>' + width +
                    b'</Width><Title>First\r\n  second</Title></InputField>')
            raw = (b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21"><ChildItems>' +
                   (b'' if nested else item) + b'<UsualGroup name="Other" id="3"><ChildItems>'
                   b'<Button name="Another" id="5"/>' + (item if nested else b'') +
                   b'</ChildItems></UsualGroup></ChildItems></Form>')
            return indent_element_containers(raw, ET.fromstring(raw))

        self.assertEqual(merge_properties(layout(False, b'10'), layout(True, b'10'),
                                          layout(False, b'11'), form=True), layout(True, b'11'))

    def test_update_form_tree_conflicts(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        make = self.control_tree
        base = make('123', '45')
        for left, right in [
            (make('13', '45'), make('123', '45', edited='2')),
            (make('13', '45'), make('132', '45')),
            (make('13', '45'), make('13', '245')),
            (make('13', '245'), make('13', '45', '2')),
            (make('13', '245'), make('13', '452')),
            (make('213', '45'), make('132', '45')),
            (make('1623', '45'), make('1723', '45')),
            (make('1236', '45'), make('1236', '45', edited='6')),
            (make('1236', '45'), make('123', '456')),
            (make('1236', '45'), make('123', '457').replace(b'Item7', b'Item6')),
            (make('123', '451'), base),
            (make('13', '425'), base.replace(b'</BaseForm>', b'<Data/></BaseForm>')),
        ]:
            with self.subTest(left=left, right=right), self.assertRaises(ValueError):
                merge_properties(base, left, right, form=True)

    def test_update_form_tree_empty_destination(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        make = self.control_tree
        base = make('12', omitted=True)
        moved = make('1', '2', omitted=True)
        right = make('12', edited='2', omitted=True)
        self.assertEqual(merge_properties(base, moved, right, form=True),
                         make('1', '2', edited='2', omitted=True))

        empty = make('12', omitted=True)
        self.assertEqual(merge_properties(moved, empty, make('1', '2', edited='2', omitted=True), form=True),
                         make('12', edited='2', omitted=True))

    def test_update_form_git_preserves_all_layers_and_blocks_conflicts(self):
        path = 'CommonForms/Example/Ext/Form.xml'
        cf, cfe = 'src/cf/' + path, 'src/cfe/Расширение/' + path
        def source(number, data, extension=None):
            row, directory, files = self.make('extra' if extension else 'primary', number, extension)
            (directory / path).parent.mkdir(parents=True, exist_ok=True)
            (directory / path).write_bytes(data)
            files[path] = dict(bytes=len(data), sha256=sha256(data).hexdigest())
            row.update(index_sha256=snapshot.index_hash(files), files=len(files))
            return row, directory, files
        self.main = source(9, self.layout)
        self.extra = source(2, self.layout, 'Расширение')
        self.task_checkout([cf, cfe])
        first, second = self.directory / cf, self.directory / cfe
        committed = self.layout.replace(b'>12<', b'>20<').replace(
            b'</ChildItems>', b'<Button name="New" id="8"/></ChildItems>', 1)
        first.write_bytes(committed)
        self.local('add', cf)
        self.local('commit', '-m', 'width')
        staged = committed.replace(b'ReadOnly>false', b'ReadOnly>true')
        first.write_bytes(staged)
        self.local('add', cf)
        working = staged.replace(b'AfterRun', b'NewAfter')
        first.write_bytes(working)
        second.write_bytes(self.layout.replace(b'>11<', b'>31<', 1))
        remote = self.layout.replace(b'>11<', b'>23<', 1)
        self.publish(source(10, remote), source(3, remote, 'Расширение'), expected=self.head)
        before = self.local('rev-parse', 'HEAD'), self.local('write-tree'), first.read_bytes(), second.read_bytes()
        conflict = self.update_task(dry_run=False)
        self.assertEqual(conflict['conflicts'], [cfe])
        self.assertEqual(conflict['auto_merged'], [cf])
        self.assertEqual(before, (self.local('rev-parse', 'HEAD'), self.local('write-tree'),
                                  first.read_bytes(), second.read_bytes()))
        second.write_bytes(self.layout.replace(b'Changed', b'NewHandler'))
        self.assertEqual(self.update_task()['auto_merged'], [cf, cfe])
        self.assertTrue(self.update_task(dry_run=False)['changed'])
        for original, actual in ((committed, self.local('show', 'HEAD:' + cf)),
                                 (staged, self.local('show', ':' + cf)), (working, first.read_bytes())):
            self.assertEqual(actual, original.replace(b'>11<', b'>23<', 1))
        self.assertEqual(second.read_bytes(), remote.replace(b'Changed', b'NewHandler'))
        self.assertFalse(self.update_task(dry_run=False)['changed'])

    def xml_at(self, profile, number, extension=None, comment=b'base'):
        row, directory, files = self.make(profile, number, extension)
        name = 'Configuration.xml'
        raw = (b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
               b'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:v="urn:test">'
               b'<Configuration uuid="' + row['root_id'].encode() + b'"><Properties>'
               b'<Name>Main</Name><Synonym><v:item>title</v:item></Synonym>'
               b'<Comment>' + comment + b'</Comment><Vendor>old</Vendor><Version>1</Version>'
               b'</Properties><!-- preserve -->\r\n<ChildObjects/></Configuration></MetaDataObject>')
        (directory / name).write_bytes(raw)
        files[name] = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
        row['index_sha256'] = snapshot.index_hash(files)
        return row, directory, files

    def test_update_xml_properties_preserve_layers_cf_and_cfe(self):
        self.main = self.xml_at('primary', 9)
        self.extra = self.xml_at('extra', 2, 'Расширение')
        self.task_checkout()
        cf = 'src/cf/Configuration.xml'
        cfe = 'src/cfe/Расширение/Configuration.xml'
        path, extension = self.directory / cf, self.directory / cfe
        committed = path.read_bytes().replace(b'title', b'local &amp; title')
        path.write_bytes(committed)
        self.local('add', cf)
        self.local('commit', '-m', 'title')
        staged = committed.replace(b'>old<', b'>vendor<')
        path.write_bytes(staged)
        self.local('add', cf)
        working = staged.replace(b'>1<', b'>2<')
        path.write_bytes(working)
        extra = extension.read_bytes().replace(b'title', b'extension')
        extension.write_bytes(extra)
        self.publish(self.xml_at('primary', 10, comment=b'incoming'),
                     self.xml_at('extra', 3, 'Расширение', b'incoming'), expected=self.head)
        before = self.local('write-tree'), path.read_bytes(), extension.read_bytes()
        self.assertEqual(self.update_task()['auto_merged'], [cf, cfe])
        self.assertEqual(before, (self.local('write-tree'), path.read_bytes(), extension.read_bytes()))
        result = self.update_task(dry_run=False)
        self.assertTrue(result['changed'])
        self.assertEqual(result['auto_merged'], [cf, cfe])
        self.assertEqual(self.local('show', 'HEAD:' + cf), committed.replace(b'>base<', b'>incoming<'))
        self.assertEqual(self.local('show', ':' + cf), staged.replace(b'>base<', b'>incoming<'))
        self.assertEqual(path.read_bytes(), working.replace(b'>base<', b'>incoming<'))
        self.assertEqual(extension.read_bytes(), extra.replace(b'>base<', b'>incoming<'))
        self.assertFalse(self.update_task(dry_run=False)['changed'])

    def test_update_xml_conflict_blocks_module_merge(self):
        self.main = self.xml_at('primary', 9)
        self.task_checkout()
        path = 'src/cf/Configuration.xml'
        local = self.directory / path
        local.write_bytes(local.read_bytes().replace(b'>base<', b'>mine<'))
        self.local('add', path)
        module = self.directory / self.path
        module.write_bytes(module.read_bytes() + b'local\r\n')
        self.publish(self.xml_at('primary', 10, comment=b'incoming'), self.extra, expected=self.head)
        before = self.local('write-tree'), local.read_bytes(), module.read_bytes()
        result = self.update_task(dry_run=False)
        self.assertEqual(result['conflicts'], [path])
        self.assertEqual(result['auto_merged'], [self.path])
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        self.assertEqual(before, (self.local('write-tree'), local.read_bytes(), module.read_bytes()))

    def test_update_xml_nested_owners_and_atomic_properties(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        _, folder, _ = self.xml_at('primary', 9)
        child = (b'<ChildObjects><Attribute uuid="2a65cb28-3d63-45ab-8b05-4d40e94a3661">'
                 b'<Properties><Name>Key</Name><Comment/></Properties></Attribute></ChildObjects>')
        base = (folder / 'Configuration.xml').read_bytes().replace(b'<ChildObjects/>', child)
        base = base.replace(b'</v:item>', b'</v:item><v:item>second</v:item>')
        left = base.replace(b'<Comment/>', b'<Comment><![CDATA[<a>]]></Comment>')
        right = base.replace(b'>base<', b'>parent<')
        self.assertEqual(merge_properties(base, left, right), left.replace(b'>base<', b'>parent<'))
        self.assertEqual(merge_properties(base, left, left), left)
        with self.assertRaises(ValueError):
            merge_properties(base, base.replace(b'title', b'new'), base.replace(b'second', b'other'))

    def test_update_xml_rejects_unproven_declarations(self):
        from crs_tools.workspace.tasks.xml_merge import merge_properties
        from crs_tools.workspace.tasks.task_merge import supported
        row, folder, _ = self.xml_at('primary', 9)
        base = (folder / 'Configuration.xml').read_bytes()
        mine = base.replace(b'title', b'mine')
        for bad in (base.replace(row['root_id'].encode(), str(uuid.uuid4()).encode()),
                    base.replace(b'Main', b'Renamed'), base.replace(b'urn:test', b'urn:other'),
                    base.replace(b'Configuration', b'Catalog'), base.replace(b'<ChildObjects/>', b''),
                    base.replace(b'</Properties>', b'<Comment/></Properties>'),
                    base.replace(b'<Version>1</Version>', b''), base[:-1],
                    base.replace(b'UTF-8', b'windows-1251'), b'<Form/>', b'\xff',
                    base.replace(b'<MetaDataObject ', b'<!DOCTYPE root><MetaDataObject ')):
            with self.subTest(bad=bad[:60]), self.assertRaises(ValueError):
                merge_properties(base, mine, bad)
        self.assertTrue(supported('src/cf/CommonForms/Test/Ext/Form.xml'))
        self.assertFalse(supported('src/cfe/X/Roles/One/Ext/Rights.xml'))

    def modules_at(self, profile, number, content, extension=None):
        row, directory, files = self.make(profile, number, extension)
        name = next(p for p in files if p.endswith('.bsl'))
        (directory / name).write_bytes(content)
        files[name] = dict(bytes=len(content), sha256=sha256(content).hexdigest())
        row['index_sha256'] = snapshot.index_hash(files)
        return row, directory, files

    def line_checkout(self):
        self.initial = b'\xef\xbb\xbfOne\r\nTwo\r\nThree\r\nFour\r\nFive'
        self.main = self.modules_at('primary', 9, self.initial)
        self.extra = self.modules_at('extra', 2, self.initial, 'Расширение')
        self.task_checkout()
        self.remote = self.initial.replace(b'Two', b'Incoming')
        return self.directory / self.path

    def line_publish(self, both=False):
        extra = self.modules_at('extra', 3, self.remote, 'Расширение') if both else self.extra
        return self.publish(self.modules_at('primary', 10, self.remote), extra, expected=self.head)

    def test_two_tasks_update_independently_on_shared_environment(self):
        from concurrent.futures import ThreadPoolExecutor
        path = self.line_checkout()
        second = agent_worktree.create(self.config, dict(task='Update-2', paths=[self.path]))
        alternate = Path(second['directory']) / self.path
        self.assertFalse(path.samefile(alternate))
        path.write_bytes(self.initial.replace(b'Four', b'Local'))
        conflict = self.initial.replace(b'Two', b'Conflicting')
        alternate.write_bytes(conflict)
        target = self.line_publish(both=True)

        def apply(name):
            request = cli.validate(dict(schema=1, action='workspace.update', profile='test',
                                        params=dict(task=name, sync=False, dry_run=False)))
            return cli.backend(request, self.config)

        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')), \
                ThreadPoolExecutor(max_workers=2) as pool:
            clean, blocked = pool.map(apply, ['Update-1', 'Update-2'])
        self.assertTrue(clean['ready'])
        self.assertEqual(clean['task_commit'], target)
        self.assertEqual(path.read_bytes(), self.remote.replace(b'Four', b'Local'))
        self.assertEqual(blocked['conflicts'], [self.path])
        self.assertEqual(blocked['task_commit'], self.head)
        self.assertEqual(alternate.read_bytes(), conflict)
        self.assertEqual(clean['start_commit'], blocked['start_commit'])
        self.assertEqual(self.git.head(), target)
        self.assertFalse(self.lifecycle('close', dry_run=False, expected_task_commit=target)['closed'])
        self.local('add', self.path)
        self.local('commit', '-m', 'save independent task')
        saved = self.local('rev-parse', 'HEAD').decode()
        self.assertTrue(self.lifecycle('close', dry_run=False, expected_task_commit=saved)['closed'])
        self.assertEqual(self.git.execute('show', saved + ':' + self.path).stdout, self.remote.replace(b'Four', b'Local'))
        self.assertEqual(alternate.read_bytes(), conflict)

    def test_update_lines_dirty_fast_forward_preserves_staging(self):
        path = self.line_checkout()
        path.write_bytes(self.initial.replace(b'Three', b'Staged'))
        self.local('add', self.path)
        path.write_bytes(path.read_bytes().replace(b'Four', b'Working'))
        target = self.line_publish()
        before = path.read_bytes()
        preview = self.update_task()
        self.assertEqual(preview['auto_merged'], [self.path])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        applied = self.update_task(dry_run=False)
        self.assertEqual(applied['task_commit'], target)
        self.assertEqual(applied['auto_merged'], [self.path])
        staged = self.remote.replace(b'Three', b'Staged')
        self.assertEqual(self.local('show', ':' + self.path), staged)
        self.assertEqual(path.read_bytes(), staged.replace(b'Four', b'Working'))
        self.assertEqual(self.local('show', 'HEAD:' + self.path), self.remote)
        self.assertFalse(self.update_task(dry_run=False)['changed'])

    def test_update_lines_committed_and_dirty_across_cf_cfe(self):
        path = self.line_checkout()
        path.write_bytes(self.initial.replace(b'One', b'Committed'))
        self.local('add', self.path)
        self.local('commit', '-m', 'independent adjacent edit')
        prior = self.local('rev-parse', 'HEAD')
        path.write_bytes(path.read_bytes().replace(b'Three', b'Staged'))
        self.local('add', self.path)
        path.write_bytes(path.read_bytes().replace(b'Four', b'Working'))
        other = self.directory / self.other
        other.write_bytes(self.initial.replace(b'Five', b'Extension'))
        target = self.line_publish(both=True)
        result = self.update_task(dry_run=False)
        self.assertEqual(result['auto_merged'], sorted([self.path, self.other]))
        self.assertEqual(self.local('show', '-s', '--format=%P', 'HEAD'), prior + b' ' + target.encode())
        committed = self.remote.replace(b'One', b'Committed')
        staged = committed.replace(b'Three', b'Staged')
        self.assertEqual(self.local('show', 'HEAD:' + self.path), committed)
        self.assertEqual(self.local('show', ':' + self.path), staged)
        self.assertEqual(path.read_bytes(), staged.replace(b'Four', b'Working'))
        self.assertEqual(self.local('show', ':' + self.other), self.remote)
        self.assertEqual(other.read_bytes(), self.remote.replace(b'Five', b'Extension'))

    def test_update_lines_conflict_blocks_every_file(self):
        path = self.line_checkout()
        path.write_bytes(self.initial.replace(b'One', b'Local'))
        other = self.directory / self.other
        other.write_bytes(self.initial.replace(b'Two', b'Competing'))
        self.local('add', self.other)
        self.line_publish(both=True)
        before = self.local('write-tree'), path.read_bytes(), other.read_bytes()
        result = self.update_task(dry_run=False)
        self.assertEqual(result['conflicts'], [self.other])
        self.assertEqual(result['auto_merged'], [self.path])
        self.assertFalse(result['changed'])
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        self.assertEqual(before, (self.local('write-tree'), path.read_bytes(), other.read_bytes()))

    def test_update_lines_failed_ref_restores_checkout(self):
        path = self.line_checkout()
        path.write_bytes(self.initial.replace(b'One', b'Local'))
        self.line_publish(both=True)
        before = self.local('write-tree'), path.read_bytes(), (self.directory / self.other).read_bytes()
        run = agent_worktree.Task.run
        def fail_ref(task, *args, **kwargs):
            if args[0] == 'update-ref':
                raise ValueError('Concurrent update')
            return run(task, *args, **kwargs)
        with patch.object(agent_worktree.Task, 'run', fail_ref), self.assertRaises(cli.CLIError):
            self.update_task(dry_run=False)
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        self.assertEqual(before, (self.local('write-tree'), path.read_bytes(), (self.directory / self.other).read_bytes()))

    def test_update_lines_missing_or_concurrent_input(self):
        path = self.line_checkout()
        self.line_publish()
        path.unlink()
        self.assertEqual(self.update_task()['conflicts'], [self.path])
        path.write_bytes(self.initial.replace(b'One', b'Local'))
        original = agent_worktree.merge.integrate
        def race(*args):
            path.write_bytes(b'changed during update')
            return original(*args)
        with patch.object(agent_worktree.merge, 'integrate', race), self.assertRaises(cli.CLIError):
            self.update_task(dry_run=False)
        self.assertEqual(path.read_bytes(), b'changed during update')
        self.assertEqual(self.local('rev-parse', 'HEAD').decode(), self.head)
        self.assertEqual(self.local('show', ':' + self.path), self.initial)

    def test_update_lines_edits_and_rejections(self):
        from crs_tools.workspace.tasks.module_merge import merge_lines, Conflict
        merge = lambda a, b, c: merge_lines(self.git, a, b, c)
        base = b'a\nb\nc\n'
        self.assertEqual(merge(base, b'a\nc\n', b'a\nb\nx\n'), b'a\nx\n')
        self.assertEqual(merge(base, b'a\n1\nb\nc\n', b'a\nb\nc\n2\n'), b'a\n1\nb\nc\n2\n')
        self.assertEqual(merge(base, b'a\nx\nc\n', b'a\nx\nc\n'), b'a\nx\nc\n')
        for left, right in [(b'a\nx\nc\n', b'a\ny\nc\n'), (b'a\n1\nb\nc\n', b'a\n2\nb\nc\n'),
                            (b'a\nc\n', b'a\ny\nc\n'), (b'a\nb\nc', b'a\nb\nc\nd\n'),
                            (b'a\0b', b'a\nc\n'), (b'\xff', b'x')]:
            with self.assertRaises((Conflict, UnicodeDecodeError)):
                merge(base, left, right)

    def test_update_preview_apply_repeated_and_staged(self):
        self.task_checkout()
        local = self.directory / self.other
        local.write_bytes(b'staged')
        self.local('add', self.other)
        local.write_bytes(b'working')
        new = self.publish(self.make('primary',10), self.extra, expected=self.head)
        preview = self.update_task()
        self.assertTrue(preview['ready'])
        self.assertIn(self.path, preview['incoming'])
        self.assertEqual(preview['task_commit'], self.head)
        self.assertEqual((self.directory/self.path).read_bytes(), b'// 9\r\n')
        result = self.update_task(dry_run=False, expected_commit=new, expected_task_commit=self.head)
        self.assertEqual(result['task_commit'], new)
        self.assertTrue(result['changed'])
        self.assertEqual((self.directory/self.path).read_bytes(), b'// 10\r\n')
        self.assertEqual(self.local('show', ':'+self.other), b'staged')
        self.assertEqual(local.read_bytes(), b'working')
        self.assertFalse(self.update_task(dry_run=False)['changed'])
        self.assertEqual(self.git.head(),new)

    def test_update_conflicts_keep_index_and_working_tree(self):
        self.task_checkout()
        local = self.directory / self.path
        local.write_bytes(b'mine')
        new = self.publish(self.make('primary',10), self.extra, expected=self.head)
        for stage in ('unstaged','staged','committed'):
            if stage == 'staged':
                self.local('add', self.path)
            if stage == 'committed':
                self.local('commit', '-m', 'local')
            before = self.local('rev-parse','HEAD'),self.local('write-tree')
            result = self.update_task(dry_run=False)
            self.assertFalse(result['ready'])
            self.assertEqual(result['conflicts'], [self.path])
            self.assertEqual(before, (self.local('rev-parse','HEAD'),self.local('write-tree')))
            self.assertEqual(local.read_bytes(),b'mine')
            self.assertEqual(self.git.head(),new)

    def test_update_merges_commits_and_leaves_dirty_files_out(self):
        self.task_checkout()
        local = self.directory / self.other
        local.write_bytes(b'mine')
        self.local('add', self.other)
        self.local('commit','-m','task')
        prior = self.local('rev-parse','HEAD').decode()
        local.write_bytes(b'later')
        new = self.publish(self.make('primary',10), self.extra, expected=self.head)
        result = self.update_task(dry_run=False)
        self.assertEqual(self.local('show','-s','--format=%P','HEAD').decode(),prior+' '+new)
        self.assertEqual(self.local('show','HEAD:'+self.other), b'mine')
        self.assertEqual(local.read_bytes(),b'later')
        self.assertTrue(result['changed'])
        self.assertFalse(self.update_task(dry_run=False)['changed'])

    def test_update_rejects_stale_heads_and_another_branch(self):
        self.task_checkout()
        for key in ('expected_task_commit','expected_commit'):
            with self.assertRaisesRegex(cli.CLIError,'expected commit'):
                self.update_task(**{key:'f'*40})
        self.local('switch','-c','codex/alternate')
        with self.assertRaisesRegex(cli.CLIError,'switched branches'):
            self.update_task(dry_run=False)

    def test_update_checks_result_after_sync_before_applying(self):
        self.task_checkout()
        target = self.directory/self.path
        def sync(*,dry_run,expected_commit):
            self.assertEqual(expected_commit,self.head)
            if dry_run:
                return dict(commit=self.head, components=[dict(action='refresh')])
            target.write_bytes(b'mine')
            return dict(commit=self.publish(self.make('primary',10), self.extra, expected=self.head))
        request = dict(task=self.task['task'])
        preview = agent_worktree.update(self.config,request,sync)
        self.assertTrue(preview['pending_sync'])
        self.assertFalse(preview['ready'])
        applied = agent_worktree.update(self.config,dict(request,dry_run=False),sync)
        self.assertEqual(applied['conflicts'],[self.path])
        self.assertEqual(self.local('rev-parse','HEAD').decode(),self.head)
        self.assertNotEqual(self.git.head(), self.head)
        self.assertEqual(target.read_bytes(), b'mine')

    def test_update_rejects_untracked_file_and_directory_collisions(self):
        overlap=agent_worktree._overlap
        self.assertEqual(overlap({'a/one','b','c'},{'A','b/new','c'}),{'a/one','b','c'})
        self.assertFalse(overlap({'a/one'},{'a/two'}))

    def test_module_delta_requires_unchanged_body_and_non_module_outputs(self):
        from crs_tools.workspace import environment_export
        from crs_tools.changes import object_changes
        oid='owner'
        stream=oid+'.0'
        names=['Meta.xml','Meta/Ext/Module.bsl']
        index={name:dict(sha256=sha256(b'old').hexdigest(),owner_ids=[oid]) for name in names}
        coverage=dict(files=index, objects={oid:dict(representation='exported', entries=[oid,stream])},
                      entries={oid:dict(outputs=names[:1]),stream:dict(outputs=names[1:])})
        state=dict(entries={oid:'body',stream:'old'},objects={oid:dict(externals={stream:'version'})})
        native=[dict(name='$body',after=dict(sha256='body')),dict(name=stream,after=dict(sha256='new'))]
        files=[dict(path=path,**object_changes.value(raw)) for path,raw in zip(names,[b'old',b'new'])]
        def proof(rows):
            read=dict(native=dict(streams=native),representation=dict(files=rows))
            return environment_export.module_replacements(coverage,state,oid,{stream},read)
        self.assertEqual(proof(files),{names[1]:b'new'})
        self.assertIsNone(proof(files[1:]))
        self.assertIsNone(proof([dict(files[0],sha256='changed'),files[1]]))
        with self.assertRaisesRegex(ValueError,'differs'):
            proof([files[0],dict(files[1],size=42)])
        native[0]['after']['sha256']='changed'
        self.assertIsNone(proof(files))

    def test_module_delta_updates_only_proven_files_in_the_existing_tree(self):
        head=self.publish(self.main,self.extra,expected=None)
        prior=snapshot.read_snapshot(self.git,head,'test')
        old=prior['src/cf']
        original=old['tree']
        row,_,files=self.make('primary',10,coverage='partial')
        name='CommonModules/Имя модуля/Ext/Module.bsl'
        delta=snapshot.TreeDelta(original,{name:b'// 10\r\n'})
        with self.assertRaisesRegex(ValueError,'Invalid module'):
            self.publish((row,snapshot.TreeDelta(original,{name:b'other'}),files),self.extra,expected=head)
        self.assertEqual(self.git.head(),head)
        new=self.publish((row,delta,files),self.extra,expected=head)
        self.assertEqual(set(self.git.execute('diff','--name-only','-z',head,new).stdout.decode().split('\0')[:-1]),
                         {snapshot.MANIFEST,'src/cf/'+name})
        self.assertEqual(self.git.execute('show',new+':src/cf/'+name).stdout,b'// 10\r\n')

    def task_diff(self):
        request = cli.validate(dict(schema=1, action='workspace.diff', profile='test', params=dict(self.task)))
        with patch.object(cli, 'python_repository_backend', side_effect=AssertionError('unexpected RPC')):
            return cli.backend(request, self.config)

    def test_analysis_excludes_changed_and_deleted_paths_only(self):
        from crs_tools.workspace.tasks.task_changes import _analysis
        edits = {'src/cf': {'old.bsl':(b'old',None), 'new.bsl':(None,b'new'), 'mod.bsl':(b'a',b'b')}}
        binding = dict(commit='1'*40, tree='2'*40, status='ready')
        status = dict(commit=binding['commit'], base_commit=binding['commit'])
        layers = dict(rlm=binding, sources=dict(status='ready'))
        with patch('crs_tools.workspace.tasks.task_changes.local_layers',return_value=layers):
            result = _analysis({},status,{},edits,False)
            self.assertTrue(result['usable'])
            self.assertEqual(result['read'], ['mod.bsl','new.bsl'])
            self.assertEqual(result['exclude'], ['mod.bsl','old.bsl'])
            layers['sources']['status'] = 'pending'
            self.assertFalse(_analysis({},status,{},edits,False)['usable'])

    def test_task_diff_reads_only_changed_originals_in_one_batch(self):
        self.task_checkout()
        commands = []
        command = Git.command

        def capture(git, *args, **kwargs):
            if 'cat-file' in args:
                commands.append(args[args.index('cat-file'):])
            return command(git, *args, **kwargs)

        with patch.object(Git, 'command', capture):
            (self.directory/'src/cf/Added.xml').write_bytes(b'<Added/>')
            self.assertEqual(len(self.task_diff()['files']), 1)
            self.assertFalse(commands)
            (self.directory/self.path).write_bytes(b'changed')
            (self.directory/self.other).unlink()
            result = self.task_diff()
        self.assertEqual(commands, [('cat-file', '--batch', '--buffer')])
        rows = {r['path']: r for r in result['files']}
        self.assertEqual(rows[self.path]['before_sha256'], sha256(b'// 9\r\n').hexdigest())
        self.assertEqual(rows[self.other]['before_sha256'], sha256(b'// 2\r\n').hexdigest())
        self.assertIsNone(rows[self.other]['after_sha256'])
        self.assertIsNone(rows['src/cf/Added.xml']['before_sha256'])

    def test_task_diff_tracks_effective_files_and_separates_incoming(self):
        self.task_checkout()
        self.assertFalse(self.task_diff()['changed'])
        local = self.directory / self.other
        local.write_bytes(b'committed')
        self.local('add', self.other)
        self.local('commit', '-m', 'local')
        local.write_bytes(b'staged')
        self.local('add', self.other)
        local.write_bytes(b'working')
        new = self.directory / 'src/cf/Added.xml'
        new.write_bytes(b'<Added/>')
        before = self.local('status', '--porcelain')
        result = self.task_diff()
        self.assertEqual(self.local('status', '--porcelain'), before)
        self.assertTrue(result['ready'])
        self.assertFalse(result['checked_live'])
        self.assertEqual([r['action'] for r in result['files']], ['added', 'modified'])
        self.assertFalse(result['analysis']['usable'])
        self.assertEqual(result['analysis']['read'], ['Added.xml'])
        self.assertEqual(result['analysis']['outside_index'], [result['files'][1]['component']])
        self.assertIn('+working', result['diff'])
        self.assertNotIn('+staged', result['diff'])
        self.assertEqual(result['files'][1]['after_sha256'], sha256(b'working').hexdigest())
        self.publish(self.make('primary',10), self.extra, expected=self.head)
        stale = self.task_diff()
        self.assertFalse(stale['ready'])
        self.assertEqual(stale['analysis']['status'], 'needs_update')
        self.assertIn(self.path, stale['incoming'])
        self.assertEqual(stale['files'], result['files'])
        self.assertNotEqual(stale['diff_sha256'], result['diff_sha256'])

    def test_task_diff_sparse_unselected_paths_and_deletion(self):
        self.task_checkout(['src/cf/Configuration.xml'])
        self.assertFalse((self.directory / self.path).exists())
        self.assertEqual(self.task_diff()['files'], [])
        (self.directory / 'src/cf/Configuration.xml').unlink()
        change, = self.task_diff()['files']
        self.assertEqual((change['path'], change['action']), ('src/cf/Configuration.xml', 'deleted'))
        (self.directory / 'private.txt').write_bytes(b'ignore')
        with self.assertRaises(cli.CLIError):
            self.task_diff()

    def task_prepare(self, digest, invoke, **extra):
        from crs_tools.workspace.tasks import task_changes as agent_task_changes
        params = dict(task=self.task['task'], output_directory=str(self.work/'out'),
                      expected_diff_sha256=digest, **extra)
        request = cli.validate(dict(schema=1, action='workspace.prepare', profile='test', params=params))
        return agent_task_changes.prepare(self.config, request['params'],
            lambda **kwargs:self.preview(self.main, self.extra), invoke)

    def test_task_diff_live_refresh_required_prevents_preparation(self):
        from crs_tools.workspace.tasks import task_changes as agent_task_changes
        self.task_checkout()
        (self.directory/self.path).write_bytes(b'local change')
        params = dict(task=self.task['task'])
        plan = self.preview(self.make('primary',10),self.extra)
        sync = Mock(return_value=plan)
        result = agent_task_changes.compare(self.config,params,sync)
        sync.assert_called_once_with(dry_run=True,expected_commit=self.head)
        self.assertTrue(result['pending_sync'] and result['checked_live'])
        self.assertFalse(result['ready'])
        with self.assertRaisesRegex(ValueError,'workspace.update'):
            agent_task_changes.prepare(self.config,params,sync,Mock(side_effect=AssertionError))
        self.assertEqual(self.git.head(),self.head)
        self.assertEqual((self.directory/self.path).read_bytes(),b'local change')

    def test_task_prepare_xml_uses_only_changed_file_and_current_object_version(self):
        self.task_checkout()
        path = self.directory/'src/cf/Configuration.xml'
        target = path.read_bytes().replace(b'/>',b'><Properties/></Configuration>')
        path.write_bytes(target)
        digest = self.task_diff()['diff_sha256']
        row = self.main[0]
        def invoke(profile, action, params):
            self.assertEqual(profile,'primary')
            self.assertEqual(params['object_id'],row['root_id'])
            if action == 'objects.describe':
                return dict(repository_version=row['repository_version'],
                            description=dict(id=row['root_id'],deleted=False,version=7))
            self.assertEqual(action,'changes.prepare')
            self.assertEqual(params['expected_version'],7)
            folder = Path(params['directory'])
            self.assertEqual(list(folder.iterdir()),[folder/'Configuration.xml'])
            self.assertEqual((folder/'Configuration.xml').read_bytes(),target)
            Path(params['output_directory']).mkdir()
            return dict(has_changes=False)
        self.assertFalse(self.task_prepare(digest,invoke)['has_changes'])

    def test_task_prepare_group_anchors_on_an_edited_owner(self):
        from crs_tools.workspace.tasks import task_changes as agent_task_changes
        row = self.main[0]
        edits = {f'Catalogs/{name}/Ext/ObjectModule.bsl':(b'old', b'new') for name in ('A','B')}
        owner = str(uuid.uuid4())
        with patch.object(agent_task_changes,'_identity',return_value=owner) as lookup:
            actual = agent_task_changes._anchor(None,dict(commit='target'),row,edits)
            self.assertEqual(actual,owner)
            lookup.assert_called_once_with(None,'target','src/cf/Catalogs/A.xml')
            edits['Configuration.xml'] = (b'old', b'new')
            self.assertEqual(agent_task_changes._anchor(None,{},row,edits),row['root_id'])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_removes_form_from_retained_parent(self):
        self.check_cf_membership(root=False)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_removes_root_catalog(self):
        self.check_cf_membership(root=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_renames_form_with_stable_identity(self):
        self.check_cf_membership(root=False, rename=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_renames_catalog_with_stable_identity(self):
        self.check_cf_membership(root=True, rename=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_owner_rename_carries_form_paths(self):
        self.check_cf_membership(root=True, rename=True, nested=True)

    def check_cf_membership(self, *, root, registration_only=False, rename=False, nested=False):
        from functools import partial
        from crs_tools.agent import objects as agent_object
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import packet_builder
        import test_object_lifecycle

        case = test_object_lifecycle.ObjectLifecycleTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        removed, child = case.add_catalog() if root else case.add_form()
        if nested:
            form_id, form = case.add_form(owner=child)
        case.promote_locally(case.prepare())
        owner = 'Configuration.xml' if root else case.model.name
        source = case.case.sources
        row, folder, files = self.main
        row.update(endpoint='tcp://localhost:1542/'+source['repository'],
                   platform=case.request['platform'], repository_id=source['repository_id'],
                   repository_version=source['repository_version'])
        if root:
            row['root_id'] = case.oid
        paths = []
        for path in case.working.rglob('*'):
            if path.is_file():
                name = path.relative_to(case.working).as_posix()
                data = path.read_bytes()
                (folder/name).parent.mkdir(exist_ok=True, parents=True)
                (folder/name).write_bytes(data)
                files[name] = dict(bytes=len(data), sha256=sha256(data).hexdigest())
                paths.append(name)
        row.update(index_sha256=snapshot.index_hash(files), files=len(files))
        self.task_checkout(['src/cf/'+name for name in paths])
        moved = {}
        if rename:
            old, new = child.stem, 'Renamed' + child.stem
            for name in paths:
                path = case.working/name
                target = name.replace('/'+old, '/'+new, 1)
                raw = path.read_bytes()
                if target != name:
                    moved[name] = target
                    path.unlink()
                dest = case.working/target
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(raw.replace(old.encode(),new.encode()) if name.endswith('.xml') else raw)
        elif root:
            path = case.working/owner
            text = path.read_text(encoding='utf-8-sig')
            from crs_tools.formats import xml_namespaces
            tree, scopes = xml_namespaces.parse(text)
            children = tree[0].find(case.model.inline.q+'ChildObjects')
            children.remove(next(node for node in children if node.text=='AddressedCatalog'))
            path.write_text(xml_namespaces.render(tree,text,scopes), encoding='utf-8')
            child.unlink()
        else:
            case.remove_form(child)
        checkout = self.directory/'src/cf'
        (checkout/owner).write_bytes((case.working/owner).read_bytes())
        for name in paths:
            if name != owner and not registration_only:
                (checkout/name).unlink()
        for name in moved.values():
            (checkout/name).parent.mkdir(parents=True, exist_ok=True)
            (checkout/name).write_bytes((case.working/name).read_bytes())
        digest = self.task_diff()['diff_sha256']
        check = {k:source[k] for k in ('description','repository_id','repository_version')}
        def read(params):
            return case.model.fetch(params['snapshot_ids'],params['streams'])
        def backend(request, config, *, source_scope=None):
            action = request['action']
            if source_scope is not None:
                self.assertEqual(action, 'partial.sources')
                self.assertTrue(callable(source_scope))
                self.assertFalse(request['params']['include_context'])
                self.assertEqual(request['params']['expected_repository_version'], source['repository_version'])
            if action == 'partial.sources':
                return read(request['params'])
            self.assertIn(action, ('objects.check','objects.describe'))
            self.assertEqual(request['params']['object_id'],case.oid)
            return check

        exe = case.request['executable']
        doc = self.config['document']
        doc['runtime'] = dict(ibcmd=exe)
        doc['repositories']['primary'].update(username='reader', password_env='CRS_FAKE_PASSWORD')
        preview = self.preview(self.main, self.extra)
        output = self.work/'out'
        request = cli.validate(dict(schema=1,action='workspace.prepare',profile='test',params=dict(
            task=self.task['task'],expected_diff_sha256=digest,output_directory=str(output))))
        direct = self.work/'direct'
        direct.mkdir()
        fixed = partial(packet_builder.content_version,identifier=uuid.uuid4())
        with patch.object(packet_builder,'content_version',fixed):
            reference = agent_object.prepare(dict(directory=str(case.working),object_id=case.oid,
                expected_version=case.request['expected_version'],output_directory=str(direct)),
                dict(ibcmd=exe,url=row['endpoint'],platform=row['platform']), read, lambda _:check)
            if rename:
                self.assertEqual(reference['plan']['renamed_paths'], moved)
            def indexed(*args):
                if not registration_only:
                    raise AssertionError('unexpected indexed route')
                return False
            with patch.dict(os.environ, CRS_FAKE_PASSWORD=''), patch.object(cli,'update_environment',return_value=preview), \
                    patch.object(cli,'python_repository_backend',side_effect=backend), \
                    patch('crs_tools.agent.indexed.available',side_effect=indexed):
                if registration_only:
                    with self.assertRaisesRegex(cli.CLIError, 'reviewed UUIDs'):
                        cli.backend(request,self.config)
                    self.assertFalse(output.exists())
                    return
                result = cli.backend(request,self.config)
        self.assertFalse(result['captured'] or result['committed'])
        packet = commit_artifacts.artifact(output,result['prepared_sha256'])['packet']
        if rename:
            self.assertFalse(packet['removed_ids'] or packet['new_ids'])
            self.assertIn(removed,packet['changed_ids'])
            self.assertEqual(result['plan']['renamed_paths'], moved)
            if nested:
                self.assertIn(form.relative_to(case.working).as_posix(), moved)
                self.assertFalse(any(row['object_id']==form_id and row['action']==1 for row in packet['externals']))
        else:
            self.assertEqual(packet['removed_ids'],[removed])
            self.assertEqual(packet['changed_ids'],[case.oid])
        self.assertEqual((direct/'packet.bin').read_bytes(),(output/'packet.bin').read_bytes())

    def test_cf_removals_require_complete_review_and_matching_packet(self):
        from crs_tools.workspace.tasks import task_changes as changes
        from crs_tools.compiler import export_xml
        from types import SimpleNamespace
        root, owner, child = (str(uuid.uuid4()) for _ in range(3))
        def xml(kind, oid, name, children=''):
            return (f'<MetaDataObject xmlns="{export_xml.Q[1:-1]}"><{kind} uuid="{oid}">'
                    f'<Properties><Name>{name}</Name></Properties><ChildObjects>{children}</ChildObjects>'
                    f'</{kind}></MetaDataObject>').encode()
        cf, catalog = 'Configuration.xml','Catalogs/A.xml'
        form = 'Catalogs/A/Forms/B.xml'
        layout = 'Catalogs/A/Forms/B/Ext/Form.xml'
        original = {cf:xml('Configuration',root,'Demo','<Catalog>A</Catalog>'),
                    catalog:xml('Catalog',owner,'A','<Form>B</Form>'), form:xml('Form',child,'B'), layout:b'<Form/>'}
        tree = self.git.tree(original)
        row = dict(kind="cf",tree=tree,repository_id=str(uuid.uuid4()),repository_version=str(uuid.uuid4()),platform='8.5.1.1529')
        task = SimpleNamespace(git=self.git)
        edits = {name:(data,None) for name,data in original.items()}
        edits[cf] = original[cf],xml('Configuration',root,'Demo')
        def check(values):
            return changes._retired_paths(task,row,values,{k for k,(_,v) in values.items() if v is None})
        expected = check(edits)
        self.assertEqual(set(expected), {owner,child})
        self.assertCountEqual(expected[child]['files'], [form,layout])
        for missing in (cf,catalog,form,layout):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                check({k:v for k,v in edits.items() if k != missing})
        for altered in ({cf:(original[cf],original[cf])},
                        {cf:(original[cf],xml('Configuration',owner,'Demo'))},
                        {form:(xml('Form',child,'Other'),None)},
                        {'Ext/Other.bin':(b'x',None)}):
            with self.subTest(paths=list(altered)),self.assertRaises(ValueError):
                check({**edits,**altered})
        with self.assertRaisesRegex(ValueError,'Missing prepared'):
            changes._verify_packet(None,dict(has_changes=False),row,expected)
        for ids in ([owner], [owner,child,root]):
            proof = dict(binding=row,packet=dict(removed_ids=ids,repository_version=row['repository_version']))
            with patch('crs_tools.changes.commit_artifacts.artifact', return_value=proof), self.assertRaisesRegex(ValueError,'reviewed UUIDs'):
                changes._verify_packet(None,dict(has_changes=True,prepared_sha256='0'*64),row,expected)

        # Moving an owner changes descendant paths even when the form's native
        # service path is inherited and has no separate body in the packet.
        paths = {p:p.replace('/A','/Next',1) for p in (catalog,form,layout)}
        moved = dict(edits)
        moved[cf] = original[cf], xml('Configuration',root,'Demo','<Catalog>Next</Catalog>')
        moved[paths[catalog]] = None,xml('Catalog',owner,'Next','<Form>B</Form>')
        moved[paths[form]] = None,original[form]
        moved[paths[layout]] = None,original[layout]
        def verify_move(files, mapping=paths, **overrides):
            packet = dict(new_ids=[],removed_ids=[],descriptions=[dict(id=owner,name='Next')],
                          repository_version=row['repository_version'])
            packet.update(overrides)
            result = dict(has_changes=True,prepared_sha256='0'*64,plan=dict(renamed_paths=mapping))
            with patch('crs_tools.changes.commit_artifacts.artifact', return_value=dict(binding=row,packet=packet)):
                changes._verify_packet(None,result,row,check(files),edits=files)
        verify_move(moved)
        for missing in (catalog,form,layout):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                verify_move({k:v for k,v in moved.items() if k != paths[missing]})
            with self.subTest(unconfirmed=missing), self.assertRaises(ValueError):
                verify_move(moved, {k:v for k,v in paths.items() if k != missing})
        for altered in (dict(removed_ids=[child]), dict(new_ids=[owner]), dict(descriptions=[]),
                        dict(descriptions=[dict(id=owner,name='A')])):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                verify_move(moved, **altered)
        for target in (xml('Document',owner,'Next'),xml('Catalog',str(uuid.uuid4()),'Next')):
            with self.assertRaises(ValueError):
                verify_move({**moved,paths[catalog]:(None,target)})

        replacement = str(uuid.uuid4())
        revised = {catalog:(original[catalog],xml('Catalog',replacement,'A'))}
        for new_ids, removed, valid in (([replacement],[owner],True), ([root],[owner],False),
                                        ([replacement],[owner,child],False), ([],[owner],False)):
            proof = dict(binding=row,packet=dict(removed_ids=removed,new_ids=new_ids,
                                                repository_version=row['repository_version']))
            with self.subTest(created=new_ids,removed=removed), patch('crs_tools.changes.commit_artifacts.artifact',return_value=proof):
                result=dict(has_changes=True,prepared_sha256='0'*64)
                if valid:
                    changes._verify_packet(None,result,row,edits=revised)
                else:
                    with self.assertRaisesRegex(ValueError,'reviewed UUIDs'):
                        changes._verify_packet(None,result,row,edits=revised)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_rejects_implicit_form_removal(self):
        self.check_cf_membership(root=False,registration_only=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_task_rejects_implicit_catalog_removal(self):
        self.check_cf_membership(root=True,registration_only=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_removed_bsl_matches_explicit_stream_plan(self):
        from functools import partial
        import base64
        from crs_tools.changes import commit_artifacts
        from crs_tools.formats import native_metadata
        from crs_tools.changes import packet_builder
        from crs_tools.repository import repository_metadata
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        import test_agent_mcp as protocol
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects
        from test_repository_xml_view import ReadRepository

        case=ObjectLifecycleTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        owner,key,path=case.metadata_module_group(root_edit=False,owner_edit=False,with_common=True)
        other='CommonModules/AddressedBatch/Ext/Module.bsl'
        version=repository_metadata.cached_stream_versions(case.case.objects[owner][0])[key]
        repo=ReadRepository(case.case.objects,case.model.image)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic',
                 'DevDepot_versionObjects','DevDepot_updateInfo','DevDepot_updateObjects')
        with protocol.repository_socket('tcp',dict.fromkeys(methods,repo.reply)) as (url,calls), \
                patch.dict(os.environ,CRS_FAKE_PASSWORD=''):
            row,folder,files=self.main
            for name in (case.model.name,path,other,'CommonModules/AddressedBatch.xml'):
                raw=(case.root_view.frozen/name).read_bytes()
                (folder/name).parent.mkdir(parents=True,exist_ok=True)
                (folder/name).write_bytes(raw)
                files[name]=dict(bytes=len(raw),sha256=sha256(raw).hexdigest())
            row.update(endpoint=url,root_id=case.oid,platform=case.request['platform'],
                       repository_id=repo.repository_id,repository_version=repo.version,
                       index_sha256=snapshot.index_hash(files),files=len(files))
            self.task_checkout(['src/cf/'+path,'src/cf/'+other])
            doc=self.config['document']
            doc['repositories']['primary'].update(username='reader',password_env='CRS_FAKE_PASSWORD')
            doc['runtime']=dict(ibcmd=case.request['executable'])
            working=self.directory/'src/cf'
            (working/path).unlink()
            (working/other).write_bytes((case.working/other).read_bytes())
            direct=self.work/'direct'
            (direct/other).parent.mkdir(parents=True)
            (direct/other).write_bytes((working/other).read_bytes())
            (direct/ROOT_RESOURCE_PLAN).write_text(json.dumps(dict(schema=1,remove={path:version})))
            output=self.work/'out'
            digest=self.task_diff()['diff_sha256']
            request=cli.validate(dict(schema=1,action='workspace.prepare',profile='test',params=dict(
                task=self.task['task'],expected_diff_sha256=digest,output_directory=str(output))))
            control=cli.validate(dict(schema=1,action='changes.prepare',profile='primary',params=dict(
                object_id=owner,expected_version=int(native_metadata.val(case.case.objects[owner][0][5])),
                directory=str(direct),output_directory=str(self.work/'control'))))
            fixed=partial(packet_builder.content_version,identifier=uuid.uuid4())
            with patch.object(packet_builder,'content_version',fixed), \
                    patch.object(packet_builder,'external_version',return_value=packet_builder.external_version()), \
                    patch.object(cli,'update_environment',return_value=self.preview(self.main,self.extra)):
                with patch.dict(repo.image,{key:repo.image[case.common_module_id+'.0']}):
                    with self.assertRaisesRegex(cli.CLIError,'Reviewed module differs'):
                        cli.backend(request,self.config)
                    self.assertFalse(output.exists())
                result=cli.backend(request,self.config)
                cfg=cli.configuration(self.config['config_path'],'primary','changes.prepare',control['params'],document=doc)
                cli.run_configured(control,cfg)
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual(result['plan']['module_removals'],{path:version})
            self.assertFalse((working/ROOT_RESOURCE_PLAN).exists())
            packet=(output/'packet.bin').read_bytes()
            self.assertEqual(packet,(self.work/'control/packet.bin').read_bytes())
            sent=packet_objects(dict(data=base64.b64encode(packet)))
            self.assertNotIn(key,repository_metadata.stream_versions(sent[owner][0][0]))
            self.assertEqual(set(sent),{owner,case.common_module_id})
            self.assertEqual(commit_artifacts.artifact(output)['packet']['removed_ids'],[])

    def test_module_removal_needs_exact_review_and_separate_stream(self):
        from crs_tools.workspace.tasks import task_changes as changes
        row=dict(kind='cf')
        form='Catalogs/Example/Forms/Item/Ext/Form/Module.bsl'
        with self.assertRaisesRegex(ValueError,'layout stream'):
            changes._inputs(None,{},row,{form:(b'original',None)},self.work,{},None)
        name='CommonModules/Example/Ext/Module.bsl'
        for actual,expected in (({},[name]),({name:'v'},[])):
            with self.assertRaisesRegex(ValueError,'reviewed paths'):
                changes._verify_packet(None,dict(has_changes=True,plan=dict(module_removals=actual)),
                                       row,modules=expected)

    def test_task_prepare_rejects_stale_review_ambiguous_selection_and_removal(self):
        self.task_checkout()
        (self.directory / 'src/cf/Configuration.xml').unlink()
        digest = self.task_diff()['diff_sha256']
        (self.directory / self.other).write_bytes(b'other')
        invoke = Mock(side_effect=AssertionError('unexpected preparation'))
        with self.assertRaisesRegex(ValueError, 'reviewed'):
            self.task_prepare(digest, invoke)
        digest = self.task_diff()['diff_sha256']
        with self.assertRaisesRegex(ValueError, 'one changed component'):
            self.task_prepare(digest, invoke)
        with self.assertRaisesRegex(ValueError, 'removals'):
            self.task_prepare(digest, invoke, component='src/cf')
        self.assertFalse((self.work/'out').exists())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def extension_fixture(self):
        import subprocess
        from crs_tools.exports import configuration_export
        from crs_tools.changes import extension_commit
        from crs_tools.changes import extension_image
        from crs_tools.build import extension_preparation
        from crs_tools.repository import external_data
        from crs_tools.formats.native_storage_file import FileStorage
        from test_extension_repository_base import archive_for_cfe

        exe = os.environ['CRS_IBCMD_TEST_EXE']
        source = Path(__file__).with_name('fixtures') / 'cfe_adopted_catalog_modules_851.cfe'
        row = dict(self.extra[0], platform='8.5.1.1529', root_id=extension_image.read(source).manifest.root_id)
        xml = self.work / 'export'
        subprocess.run([exe, 'cf', 'export', str(source), str(xml), '--platform', row['platform'], '--index'],
                       capture_output=True, check=True)
        files = extension_preparation.extension_files(xml)
        _, _, objects, _ = configuration_export.inventory(xml, file_backed=True, files=files)
        archive = self.work / 'version.bin'
        archive_for_cfe(source, archive, names={oid:obj['name'] for oid,obj in objects.items()})
        repo = Mock()
        repo.session.platform = row['platform']
        repo.session.alias = row['profile']
        repo.session.version.return_value = row['repository_version']
        repo.repository_id.return_value = row['repository_id']
        repo.version_storage.return_value = archive
        repo.descriptions.return_value = {oid:extension_commit.source_description(docs[0])
            for oid,docs,_,_ in external_data.iter_native(external_data.version_index(FileStorage(archive)))}
        index = {name:dict(bytes=len(data), sha256=sha256(data).hexdigest()) for name,data in files.items()}
        self.extra = git_baseline.component(profile='extra', endpoint=row['endpoint'], number=row['number'],
            binding=row, directory=xml, files=index, extension=row['path'].split('/')[-1], coverage='complete')
        paths = [row['path']+'/'+name for name in files if name.endswith('.bsl')]
        self.assertGreaterEqual(len(paths), 2)
        return source, row, paths, repo, files, xml

    def test_task_prepare_rebuilds_cfe_from_one_archive(self):
        source, row, paths, repo, files, xml = self.extension_fixture()
        exe = os.environ['CRS_IBCMD_TEST_EXE']
        case, module, _, invoke = self.module_fixture()
        self.task_checkout(['src/cf/' + module])
        self.lifecycle('edit', paths=paths, expected_task_commit=self.head)
        (self.directory/'src/cf'/module).write_bytes(case.request['module_text'].encode())
        for name in paths:
            path = self.directory / name
            path.write_bytes(path.read_bytes()+b'\r\n')
        self.assertTrue(self.update_task(dry_run=False)['ready'])
        review = self.task_diff()
        self.assertEqual(review['changed_components'], ['src/cf', row['path']])
        digest = review['diff_sha256']
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.task_prepare(digest, self.fail)
        with patch.object(Driver, 'execute', autospec=True, side_effect=case.pack):
            main = self.task_prepare(digest, invoke, component='src/cf')
        self.assertEqual(main['task_files'], [module])
        self.assertEqual(main['other_components'], [row['path']])
        self.assertEqual(main['workspace_diff_sha256'], digest)
        self.assert_local_plan(main, self.main[0])
        doc = self.config['document']
        doc['runtime'] = dict(ibcmd=exe)
        doc['repositories']['extra'].update(username='reader', password_env='CRS_FAKE_PASSWORD')
        preview = self.preview(self.main, self.extra)
        def run(name, *, cached=False, **options):
            output = self.work / name
            params = dict(task=self.task['task'], component=row['path'], output_directory=str(output),
                          expected_diff_sha256=digest, **options)
            request = cli.validate(dict(schema=1, action='workspace.prepare', profile='test', params=params))
            repo.reset_mock()
            with patch.dict(os.environ, CRS_FAKE_PASSWORD=''), patch.object(cli, 'update_environment', return_value=preview), \
                    patch('crs_tools.repository.repository_connection.RepositorySession'), patch('crs_tools.repository.repository_objects.RepositoryObjects',return_value=repo):
                result = cli.backend(request, self.config)
            self.assertTrue(result['has_changes'])
            self.assertEqual(result['plan']['repository_version'],row['repository_version'])
            self.assertEqual(result['workspace_diff_sha256'], digest)
            self.assertEqual(result['environment_commit'], main['environment_commit'])
            self.assertEqual(result['other_components'], ['src/cf'])
            self.assertEqual(result['task_files'], sorted(name[len(row['path'])+1:] for name in paths))
            self.assert_local_plan(result, row)
            if cached:
                repo.version_storage.assert_not_called()
            else:
                repo.version_storage.assert_called_once_with(row['repository_version'])
            repo.context_graph.assert_not_called()
            self.assertFalse(list(output.rglob('*.cfe')))
            return (output/'packet.bin').read_bytes()

        # Only the random object-version UUID varies between preparations.
        from functools import partial
        from crs_tools.changes import packet_builder
        fixed = partial(packet_builder.content_version, identifier=uuid.uuid4())
        with patch.object(packet_builder, 'content_version', fixed):
            explicit = run('explicit',base_cfe=str(source))
            self.assertEqual(run('automatic'), explicit)
            primary = doc['repositories'][self.config['components']['src/cf']]
            with patch.dict(primary,shared_native_directory=str(self.work/'pool')):
                self.assertEqual(run('populate'), explicit)
                self.assertEqual(run('cached',cached=True), explicit)
        # A stale Git export must fail even when the version identifiers match.
        from crs_tools.agent import preparation as agent_preparation
        prepared = self.work/'mismatch'
        prepared.mkdir()
        original = dict(files)
        name = paths[0][len(row['path'])+1:]
        original[name] = b''
        with self.assertRaisesRegex(ValueError, 'differs from Git baseline'):
            agent_preparation.prepare_extension(repo, dict(directory=str(xml), output_directory=str(prepared)),
                dict(ibcmd=exe, workspace_extension=(row, original)))
        self.assertFalse(list(prepared.iterdir()))
        repo.session.version.return_value = str(uuid.uuid4())
        with self.assertRaisesRegex(cli.CLIError, 'changed after workspace.diff'):
            run('stale')
        repo.version_storage.assert_not_called()
        self.assertFalse((self.work/'stale').exists())

    def test_task_prepare_extension_uses_complete_tree_and_rechecks_edits(self):
        root = self.extra[0]['path']
        self.task_checkout([root + '/Configuration.xml'])
        added = self.directory / root / 'Added.xml'
        added.write_bytes(b'<Added/>')
        digest = self.task_diff()['diff_sha256']
        def invoke(profile, action, params, *, workspace_extension):
            component, original = workspace_extension
            self.assertEqual(component['path'], root)
            self.assertNotIn('Added.xml', original)
            self.assertEqual((profile, action), ('extra','changes.prepare'))
            source = Path(params['directory'])
            self.assertEqual((source/'Added.xml').read_bytes(), b'<Added/>')
            self.assertEqual((source/self.other[len(root)+1:]).read_bytes(), b'// 2\r\n')
            added.write_bytes(b'<New/>')
            return dict(has_changes=False)
        with self.assertRaisesRegex(ValueError, 'changed during preparation'):
            self.task_prepare(digest, invoke, base_cfe='base.cfe')
        self.assertFalse((self.work/'out').exists())

    def module_fixture(self):
        from crs_tools.agent import preparation as agent_preparation
        import test_module_commit as sample
        case = sample.ModuleCommitTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        row, folder, files = self.main
        name = 'Catalogs/Example/Ext/ObjectModule.bsl'
        for path, data in {name: case.source_text.encode('utf-8-sig'),
                'Catalogs/Example.xml': f'<MetaDataObject><Catalog uuid="{sample.CHILD}"/></MetaDataObject>'.encode()}.items():
            (folder/path).parent.mkdir(exist_ok=True, parents=True)
            (folder/path).write_bytes(data)
            files[path] = dict(bytes=len(data), sha256=sha256(data).hexdigest())
        row.update(index_sha256=snapshot.index_hash(files), files=len(files), platform=case.request['platform'],
                   repository_id=sample.REPO, repository_version=sample.OLD)
        repository = Mock()
        repository.session.platform = row['platform']
        repository.session.alias = case.request['repository']
        repository.session.version.return_value = sample.OLD
        descriptor = dict(sample.snapshot_descriptor(sample.CHILD,case.saved),deleted=False)
        repository.descriptions.return_value = {sample.CHILD:descriptor}
        repository.repository_id.return_value = sample.REPO
        repository.read_snapshot.return_value = case.file_index({case.name:case.streams[case.name]})
        def invoke(profile, action, params):
            self.assertEqual((profile, action, params['object_id']), ('primary','modules.prepare',sample.CHILD))
            req = cli.validate(dict(schema=1, action=action, profile=profile, params=params))
            cfg = dict(ibcmd=str(case.exe), url=row['endpoint'], limits={})
            with patch.object(cli, 'python_repository_backend',
                    side_effect=lambda r,c: agent_preparation.prepare_module(repository,r['params'],c)):
                return cli.run_configured(req, cfg)
        return case, name, repository, invoke

    def assert_local_plan(self, result, row):
        from crs_tools.changes import commit_artifacts
        out = Path(result['prepared_directory'])
        packet = commit_artifacts.artifact(out, result['prepared_sha256'])
        self.assertEqual(packet['packet']['repository_version'], row['repository_version'])
        probe = Mock(return_value=dict(repository_id=row['repository_id'], user_id=str(uuid.uuid4()),
                     configuration_version='Test', captures=[], ready=True, conflicts=[]))
        plan = commit_artifacts.make_plan(
            dict(prepared_directory=result['prepared_directory'],comment='Local test'),
            dict(url=row['endpoint'],platform=row['platform'],username='test',state_directory=str(self.work/'state')),
            probe)
        self.assertEqual(probe.call_args.args[0],'commit.inspect')
        self.assertTrue(plan['plan']['ready'])
        self.assertEqual(plan['plan']['packet_sha256'],packet['packet_sha256'])
        self.assertFalse(plan['executed'] or plan['captured'] or plan['committed'])


    def test_task_prepare_uses_verified_module_and_publishes_plannable_artifact(self):
        import test_module_commit as sample
        from unittest import mock
        case, name, repository, invoke = self.module_fixture()
        row = self.main[0]
        self.task_checkout(['src/cf/'+name])
        (self.directory/'src/cf'/name).write_bytes(case.request['module_text'].encode())
        digest = self.task_diff()['diff_sha256']
        with mock.patch.object(Driver, 'execute', autospec=True, side_effect=case.pack):
            repository.repository_id.return_value = str(uuid.uuid4())
            with self.assertRaisesRegex(ValueError, 'another repository'):
                self.task_prepare(digest, invoke)
            self.assertFalse((self.work/'out').exists())
            repository.repository_id.return_value = sample.REPO
            result = self.task_prepare(digest, invoke)
        self.assertEqual(result['workspace_diff_sha256'], digest)
        self.assertFalse(result['committed'] or result['captured'])
        out = self.work/'out'
        packet = sample.commit_artifacts.artifact(out, result['prepared_sha256'])
        self.assertEqual(packet['packet']['repository_version'], sample.OLD)
        review, _ = sample.commit_artifacts.read_document(out/'review.json')
        self.assertEqual(sample.commit_artifacts.review_diff(out,review)['diff_sha256'],result['diff_sha256'])
        self.assertEqual(result['prepared_directory'], str(out))
        self.assertEqual(result['target_profile'], 'primary')
        self.assert_local_plan(result, row)

    def test_export_reviewed_cf_and_cfe_together(self):
        import base64
        from contextlib import nullcontext
        from crs_tools.formats import cf_records
        from crs_tools.workspace import environment_export
        from crs_tools.exports import export_coverage
        from crs_tools.changes import extension_image
        from crs_tools.cache import shared_native
        import test_repository_cache as fx
        from crs_tools.formats.native_storage_file import FileStorage
        source, row, paths, extra, _, _ = self.extension_fixture()
        main = source.with_name('cf_adopted_catalog_main_data_851.cf')
        packed, _ = cf_records.record_fingerprints(main)
        image = cf_records.read_records(main,set(packed))
        versions = fx.cache.versions(image['versions'])
        root = fx.s.val(fx.s.Parser(image['root'].decode('utf-8-sig')).documents()[0][1])
        oid = '7354b83b-032a-4af7-9ac6-43cf483c0db2'
        key = oid+'.0'
        primary, folder, files = self.main
        primary.update(root_id=root,platform=row['platform'])
        path = 'CommonModules/CRSAPI_TestModule/Ext/Module.bsl'
        text = export_coverage._module(image[key])
        for name, value in {
                'Configuration.xml':f'<MetaDataObject><Configuration uuid="{root}"/></MetaDataObject>',
                'CommonModules/CRSAPI_TestModule.xml':f'<MetaDataObject><CommonModule uuid="{oid}"/></MetaDataObject>',
                path:text}.items():
            (folder/name).parent.mkdir(exist_ok=True,parents=True)
            data = value.encode('utf-8-sig')
            (folder/name).write_bytes(data)
            files[name] = dict(bytes=len(data),sha256=sha256(data).hexdigest())
        primary.update(index_sha256=snapshot.index_hash(files),files=len(files))
        self.task_checkout(['src/cf/'+path,*paths])
        new_text = text.replace('CRS API updated','Workspace export')
        (self.directory/'src/cf'/path).write_bytes(new_text.encode('utf-8-sig'))
        for name in paths:
            file = self.directory/name
            file.write_bytes(file.read_bytes()+b'\r\n')
        review = self.task_diff()
        doc = self.config['document']
        designer = os.environ.get('CRS_TEST_DESIGNER_851')
        doc['runtime'] = dict(ibcmd=os.environ['CRS_IBCMD_TEST_EXE'], designer=designer or 'designer.exe')
        for profile in doc['repositories'].values():
            profile.update(username='reader',password_env='CRS_FAKE_PASSWORD')
        directory, pool = self.work/'cache',self.work/'shared'
        doc['repositories']['primary'].update(cache_directory=str(directory),shared_native_directory=str(pool))
        # Supply local repository metadata over the complete fixture, with no external server.
        objects = {k:fx.docs(k,fx.s.ZERO if k==root else root,versions[k],
                   {s:versions[s] for s in image if s.startswith(k+'.')})
                   for k in image if '.' not in k and k not in fx.cache.SERVICE}
        objects[oid][0][2] = fx.s.atom(fx.metadata_identifiers.class_id('CommonModule'))
        descriptor = dict(fx.snapshot_descriptor(oid,objects[oid]),deleted=False)
        binding = {k:primary[k] for k in ('platform','repository_version','repository_id')}
        fx.cache.Cache(directory).initialize(dict(binding,seed_cf=str(main),context=fx.context(objects)))
        repo = Mock(spec=['session','repository_id','read_snapshot','check_version','descriptions','work'])
        repo.work = self.work
        repo.session.platform = primary['platform']
        repo.session.alias = primary['profile']
        repo.session.version.return_value = primary['repository_version']
        repo.repository_id.return_value = primary['repository_id']
        repo.descriptions.return_value = {oid:descriptor}
        saved = self.work/'module.bin'
        saved.write_bytes(base64.b64decode(fx.snapshot(oid,objects[oid],image[oid],{key:image[key]})))
        repo.read_snapshot.return_value = fx.external_data.VersionIndex(FileStorage(saved))
        shared_native.refresh(repo,directory,pool,binding=binding)
        preview = self.preview(self.main,self.extra)
        output = self.work/'combined'
        params = dict(task=self.task['task'],output_directory=str(output),expected_diff_sha256=review['diff_sha256'])
        request = cli.validate(dict(schema=1,action='workspace.export_cf',profile='test',params=params))
        check = nullcontext() if designer else patch.object(environment_export,'check_extensions')
        with patch.dict(os.environ, CRS_FAKE_PASSWORD=''), patch.object(cli, 'update_environment', return_value=preview), \
                patch('crs_tools.repository.repository_connection.RepositorySession'), patch('crs_tools.repository.repository_objects.RepositoryObjects',side_effect=[repo,extra]), \
                check as check_call:
            result = cli.backend(request,self.config)
        if not designer:
            check_call.assert_called_once()
            rejected = self.work/'not-published'
            failure = dict(request,params=dict(request['params'],output_directory=str(rejected)))
            with patch.dict(os.environ, CRS_FAKE_PASSWORD=''), patch.object(cli, 'update_environment', return_value=preview), \
                    patch('crs_tools.repository.repository_connection.RepositorySession'), patch('crs_tools.repository.repository_objects.RepositoryObjects',side_effect=[repo,extra]), \
                    patch.object(environment_export,'check_extensions',side_effect=ValueError('incompatible')) as refused:
                with self.assertRaises(cli.CLIError):
                    cli.backend(failure,self.config)
                refused.assert_called_once()
            self.assertFalse(rejected.exists())
        cf, cfe = result['files']
        self.assertEqual([cf['version'],cfe['version']],[primary['number'],row['number']])
        self.assertFalse(result['captured'] or result['committed'])
        self.assertEqual(set(output.iterdir()),{Path(cf['file']),Path(cfe['file'])})
        for item in result['files']:
            self.assertEqual(sha256(Path(item['file']).read_bytes()).hexdigest(),item['sha256'])
        after = cf_records.read_records(Path(cf['file']), set(image),expected_names=set(image))
        self.assertEqual({k for k in image if image[k]!=after[k]},{key,'versions'})
        updated_versions = fx.cache.versions(after['versions'])
        self.assertEqual(versions.keys(),updated_versions.keys())
        self.assertEqual({k for k in versions if versions[k]!=updated_versions[k]}, {'','versions',oid,key})
        self.assertEqual(export_coverage._module(after[key]),new_text)
        self.assertEqual(set(extension_image.read(Path(cfe['file'])).records),set(extension_image.read(source).records))

    def test_export_cf_from_reviewed_module(self):
        self._export_reviewed_module(with_feature=True)

    def test_export_cf_without_original_root_feature(self):
        self._export_reviewed_module(with_feature=False)

    def _export_reviewed_module(self, *, with_feature):
        from crs_tools.workspace import workspace_export as export
        import test_module_commit as sample
        import test_shared_native
        from crs_tools.cache import shared_native
        case, name, _, invoke = self.module_fixture()
        row, folder, files = self.main
        row.update(root_id=sample.ROOT)
        path = folder / 'Configuration.xml'
        path.write_bytes(f'<MetaDataObject><Configuration uuid="{sample.ROOT}"/></MetaDataObject>'.encode())
        files[path.name] = dict(bytes=path.stat().st_size, sha256=sha256(path.read_bytes()).hexdigest())
        row.update(index_sha256=snapshot.index_hash(files))
        self.task_checkout(['src/cf/'+name])
        (self.directory/'src/cf'/name).write_bytes(case.request['module_text'].encode())
        fixture = test_shared_native.SharedNativeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        image = dict(fixture.fixture.image, **case.streams)
        image[sample.CHILD] = case.body
        # A reviewed module edit must retain the root stream absent from Designer XML.
        import test_repository_cache as cache_fixture
        key = sample.ROOT+'.d'
        sibling = sample.ROOT+'.10'
        image[sibling] = b'independent data'
        streams = {sibling:cache_fixture.OLD}
        if with_feature:
            image[key] = b'\xef\xbb\xbf{0,"YQ==","Yg=="}'
            streams[key] = cache_fixture.OLD
        versions = shared_native.cache.versions(image['versions'])
        versions.update(streams)
        image['versions'] = shared_native.cache.version_bytes(versions)
        objects = fixture.fixture.objects
        objects[sample.ROOT] = cache_fixture.docs(sample.ROOT,cache_fixture.s.ZERO,streams=streams)
        fixture.directory = self.work/'cache'
        fixture.store = shared_native.SharedCache(fixture.directory,fixture.pool)
        source = self.work/'source.cf'
        sample.cf_records.write_cf(source,image)
        shared_native.cache.Cache(fixture.directory).initialize(dict(fixture.fixture.request,seed_cf=str(source),
                                                                    context=cache_fixture.context(objects)))
        fixture.refresh()
        before = fixture.store.load_metadata()
        self.config['document']['repositories']['primary'].update(cache_directory=str(fixture.directory),
                                                                  shared_native_directory=str(fixture.pool))
        output = self.work/'images'
        digest = self.task_diff()['diff_sha256']
        request = cli.validate(dict(schema=1, action='workspace.export_cf', profile='test',
            params=dict(task=self.task['task'], output_directory=str(output),expected_diff_sha256=digest)))
        preview = self.preview(self.main,self.extra)
        def sync(**options):
            self.assertTrue(options['dry_run'])
            return preview
        with patch.object(Driver, 'execute', autospec=True, side_effect=case.pack):
            with self.assertRaisesRegex(ValueError, 'reviewed'):
                export.run(self.config, dict(request['params'],expected_diff_sha256='0'*64),sync,self.fail)
            with self.assertRaisesRegex(ValueError, 'outside'):
                export.run(self.config, dict(request['params'],output_directory=str(self.directory/'unsafe')),sync,self.fail)
            self.assertFalse(output.exists())
            result = export.run(self.config, request['params'],sync,invoke)
        report, = result['files']
        self.assertEqual(report['version'],row['number'])
        self.assertFalse(result['captured'] or result['committed'])
        target = Path(report['file'])
        self.assertEqual(sha256(target.read_bytes()).hexdigest(),report['sha256'])
        restored = sample.cf_records.read_records(target,set(image),expected_names=set(image))
        self.assertEqual({k for k in image if image[k]!=restored[k]}, {case.name,'versions'})
        self.assertIn(case.request['module_text'].encode(),restored[case.name])
        stamps = shared_native.cache.versions(restored['versions'])
        self.assertEqual(key in stamps,with_feature)
        for name in streams:
            self.assertEqual(stamps[name],versions[name])
            self.assertEqual(sample.cf_records.record_fingerprints(source)[0][name],
                             sample.cf_records.record_fingerprints(target)[0][name])
        exact = self.work/'original.cf'
        export._assemble(self.config,row,exact)
        self.assertEqual(sample.cf_records.read_cf(exact),image)
        self.assertEqual(fixture.store.load_metadata(),before)
        with self.assertRaisesRegex(ValueError, 'Native cache'):
            export._assemble(self.config,dict(row,repository_version=str(uuid.uuid4())),self.work/'bad.cf')
        self.assertFalse((self.work/'bad.cf').exists())

    def test_update_defaults_and_boundaries(self):
        request = dict(schema=1, action='workspace.update', profile='test', params=dict(task='KA-1'))
        self.assertEqual(cli.validate(request)['params'],dict(task='KA-1',dry_run=True,sync=True))
        for bad in (dict(task='../other'), dict(task='storage/dev'),dict(expected_task_commit='HEAD'),
                    dict(sync=0),dict(dry_run=1),dict(paths=['src/cf/Configuration.xml'])):
            with self.assertRaises(cli.CLIError):
                cli.validate(dict(request,params=dict(request['params'],**bad)))

    def test_update_refuses_untracked_overwrite(self):
        self.task_checkout()
        local=self.directory/'src/cf/Notes.xml'
        local.write_bytes(b'local')
        row,folder,files=self.make('primary',10)
        (folder/'Notes.xml').write_bytes(b'incoming')
        files['Notes.xml']=dict(bytes=8,sha256=sha256(b'incoming').hexdigest())
        row.update(index_sha256=snapshot.index_hash(files),files=len(files))
        self.publish((row,folder,files),self.extra,expected=self.head)
        result=self.update_task(dry_run=False)
        self.assertEqual(result['conflicts'],['src/cf/Notes.xml'])
        self.assertEqual(local.read_bytes(),b'local')
        self.assertEqual(self.local('rev-parse','HEAD').decode(),self.head)

    def test_update_accepts_identical_committed_change(self):
        self.task_checkout()
        (self.directory/self.path).write_bytes(b'// 10\r\n')
        self.local('add', self.path)
        self.local('commit','-m','same')
        self.publish(self.make('primary',10), self.extra, expected=self.head)
        result=self.update_task(dry_run=False)
        self.assertEqual(result['conflicts'],[])
        self.assertTrue(result['changed'])
        self.assertFalse(self.local('status','--porcelain'))

    def test_identity_change_and_untrusted_url(self):
        with self.assertRaisesRegex(ValueError, 'credentials'):
            snapshot.snapshot_endpoint('tcp://login:password@localhost:1542/db')
        head = self.publish(self.main, expected=None)
        replacement = self.make('other', 10)
        with self.assertRaisesRegex(ValueError, 'binding changed'):
            self.publish(replacement, expected=head)
        self.assertEqual(self.git.head(), head)
