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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'Сериализация'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import agent_cli as cli
import agent_sync
import agent_environment
import agent_worktree
import environment_snapshot as snapshot
import environment_sources
from xml_git import Git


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
        return snapshot.component(profile=profile, endpoint='tcp://localhost:1542/' + profile,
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

        def backend(request, settings):
            if request['action'] == 'workspace.init':
                return dict(current)
            row = sources[request['profile']]
            if 'target' in request['params']:
                return row, {}
            return self.heads(row)[request['profile']]

        def run():
            return cli.run_configured(dict(action='workspace.init', profile='primary', params={}), settings)

        with patch.dict(os.environ, TEST_ENV_SECRET=''), patch.object(cli, 'python_repository_backend', backend), \
                patch('repository_baseline.header', return_value=current), \
                patch('cf_retention.finish', return_value=dict(status='unchanged')) as cleanup, \
                patch('xml_retention.finish', return_value=dict(status='unchanged')) as xml_cleanup, \
                patch('rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('rlm_workspace.refresh', return_value=dict(status='ready')):
            settings = cli.configuration(config['config_path'], 'primary', 'workspace.init', {}, document=document)
            env = settings['environment_sync']
            preview = cli.run_configured(dict(action='workspace.sync', profile='test', params={}), env)
            self.assertTrue(preview['dry_run'])
            self.assertFalse(source.exists())
            cleanup.assert_not_called()
            xml_cleanup.assert_not_called()
            first = run()['sync']
            self.assertEqual(first['status'], 'ready', first)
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
            self.assertEqual(run()['sync']['sources']['extension_files_changed'], 0)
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
            self.assertEqual(retry['sources']['path_counts']['src/cfe/Расширение'],
                             dict(added=0, modified=1, removed=0))
            self.assertEqual(target.read_bytes(), b'// 3\r\n')
            self.assertEqual(self.git.execute('diff', '--name-only', first['commit'], retry['commit'],
                                              '--', 'src/cf').stdout, b'')
            sources['primary'] = self.make('primary', 10)
            self.assertEqual(run()['sync']['status'], 'failed')
            self.assertEqual(self.git.head(), retry['commit'])

    def test_managed_commands_share_plan_and_retry_after_index_failure(self):
        config = self.registry(self.main, self.extra)
        document = config['document']
        document['environments']['test']['source_directory'] = 'src'
        for row in document['repositories'].values():
            row.update(username='test', password_env='TEST_ENV_SECRET')
        document['repositories']['primary'].update(cache_directory='cache', sync_environment='test',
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
                patch('repository_baseline.header', return_value=current), \
                patch('rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('rlm_workspace.refresh', side_effect=[dict(status='failed', error='index failed'),
                       dict(status='ready'), dict(status='ready')]), patch('cf_retention.finish') as cleanup:
            main = cli.configuration(config['config_path'], 'primary', 'workspace.init', {}, document=document)
            env = main['environment_sync']
            self.assertTrue(sync()['dry_run'])
            with self.assertRaisesRegex(cli.CLIError, 'expected_commit'):
                sync(dry_run=False, expected_commit='0'*40)
            self.assertNotIn('baseline', calls)
            calls.clear()
            failed = sync(dry_run=False)
            self.assertEqual(calls, ['probe:primary', 'probe:extra', 'baseline', 'export:extra',
                                     'probe:primary', 'probe:extra'])
            self.assertEqual(failed['failed_stage'], 'rlm')
            self.assertFalse(failed['ready'])
            self.assertEqual(failed['cf_cleanup']['status'], 'deferred')
            cleanup.assert_not_called()
            calls.clear()
            retry = cli.run_configured(dict(action='workspace.init', profile='primary', params={}), main)['sync']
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
                patch('repository_baseline.header', return_value=current), \
                patch('rlm_workspace._inventory', return_value=(self.main[2], {})), \
                patch('rlm_workspace.refresh', return_value=dict(status='ready')):
            self.assertEqual(publish('workspace.init'), publish('workspace.sync'))

    def test_analysis_rejects_another_projection_and_unmanaged_directories(self):
        with patch('rlm_workspace._inventory', return_value=({'Configuration.xml':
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
        with patch('repository_baseline.header', return_value=prior):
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
        with patch('partial_baseline.verify', return_value=dict(files=initial[2])), \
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
    def heads(*sources):
        return {r['profile']: {key: r[key] for key in ('number', 'repository_id', 'repository_version')}
                for r, _, _ in sources}

    def checkpoints(self):
        refs = self.git.execute('for-each-ref', '--format=%(refname) %(objectname)', 'refs/crs-sync/').stdout
        return dict(line.split() for line in refs.decode().splitlines())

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
                return_value=dict(limits={}, designer=__file__)):
            with self.assertRaisesRegex(cli.CLIError, 'interrupted'):
                apply(dry_run=False)
            self.assertIsNone(self.git.head())
            before = self.checkpoints()
            self.assertEqual(len(before), 2)
            self.assertTrue(apply()['dry_run'])
            self.assertEqual(before, self.checkpoints())
            result = apply(dry_run=False)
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
        self.assertEqual(self.checkpoints(), {other: oid})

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

    def test_resume_module_delta_and_recheck_after_last_export(self):
        head = self.publish(self.main, expected=None)
        prior = snapshot.read_snapshot(self.git, head, 'test')['src/cf']
        meta, _, files = self.make('primary', 10, coverage='partial')
        name = 'CommonModules/Имя модуля/Ext/Module.bsl'
        main = meta, snapshot.TreeDelta(prior['tree'], {name:b'// 10\r\n'}), files
        config = self.registry(main, self.extra)
        heads = self.heads(main, self.extra)
        export = Mock(side_effect=[(main, dict(mode='module_delta')), (self.extra, {})])
        probe = Mock(side_effect=[heads['primary'], heads['extra'], heads['primary'],
                                  dict(heads['extra'], number=3)])
        with self.assertRaisesRegex(cli.CLIError, 'Source changed'):
            agent_sync.synchronize(config, dict(dry_run=False), probe, export, cli.CLIError)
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
        with self.assertRaisesRegex(cli.CLIError, 'Source changed'):
            apply(advance)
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
        import partial_baseline
        import resource_limits
        folder = self.main[1]
        self.assertIn('Configuration.xml', partial_baseline.scan(folder, file_backed=True))
        with resource_limits.scope(dict(export_file_bytes=1)):
            with self.assertRaisesRegex(ValueError, 'limits'):
                partial_baseline.scan(folder, file_backed=True)

    def test_existing_full_cf_is_verified_and_does_not_run_the_compiler(self):
        import configuration_export
        import environment_export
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
        with patch('repository_cache.repository_binding',return_value=binding), \
                patch('repository_baseline.header',return_value=header):
            source, _ = environment_export.export_component(None, row, config, self.work)
            self.assertEqual(source[0], row)
            (folder/'xml/Configuration.xml').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                environment_export.export_component(None, row, config, self.work)

    def test_missing_cf_baseline_uses_workspace_initialization(self):
        import environment_export
        row, _, _ = self.main
        cache = self.work / 'cache'
        config = dict(platform=row['platform'], cache_directory=str(cache), url=row['endpoint'])
        binding = {key: row[key] for key in ('repository_version', 'repository_id', 'platform')}
        repository = Mock()
        with patch('repository_cache.repository_binding', return_value=binding), \
                patch('repository_baseline.initialize_workspace', return_value={'baseline_id': 'verified'}) as init, \
                patch('environment_snapshot.partial_component', return_value=self.main) as component:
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
        self.publish(partial, expected=head, confirmed_deletions=['src/cf/CommonModules/Имя модуля/Ext/Module.bsl'])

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
        main = snapshot.component(profile=row['profile'], endpoint=row['endpoint'], binding=row, number=9,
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
            rlm=dict(directory='src/cf', executable='indexer', index_directory='index'))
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
        info = dict(binding, schema=1, baseline_id=baseline, kind='partial', cache_generation=generation)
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
        index = self.work / 'index' / 'rlm.db'
        index.parent.mkdir()
        index.touch()
        profile = dict(index_directory=str(index.parent), executable=str(self.work/'indexer'), compact=False)
        side = source / '.cf.crs.json'
        state = dict(info, profile=profile, status='ready', index_file=str(index), counts=dict(modules=1, methods=2))
        for invalid in ({}, {'commit':'0'*40}, {'tree':'1'*40}, {'index_sha256':'2'*64}):
            side.write_text(json.dumps(dict(state, **invalid)))
            self.assertEqual(self.environment_status(config)['rlm']['status'], 'stale')
            state.update(commit=head, tree=rows['src/cf']['tree'], index_sha256=rows['src/cf']['index_sha256'])
        side.write_text(json.dumps(state))
        read = Path.read_bytes
        def guarded(path):
            self.assertNotIn(path.name, ('base.cf', 'repository-state.json', 'rlm.db'))
            return read(path)
        with patch.object(Path, 'read_bytes', guarded):
            result = self.environment_status(config)
        self.assertTrue(result['local_ready'], result)
        self.assertEqual(result['rlm']['methods'], 2)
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
        base = (b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21">'
                b'<Width>10</Width>\r\n\t<Attributes/></Form>')
        new = base.replace(b'<Attributes/>', b'<ChildItems><Button id="4" name="New"/></ChildItems>\r\n\t<Attributes/>')
        wider = lambda raw: raw.replace(b'>10<', b'>20<')
        self.assertEqual(merge_properties(base, new, wider(base), form=True), wider(new))
        self.assertEqual(merge_properties(new, base, wider(new), form=True), wider(base))

    def test_update_form_tree_cycle_and_disjoint_reorders(self):
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
        from xml_compare import indent_element_containers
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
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
        from agent_xml_merge import merge_properties
        from agent_task_merge import supported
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
        from agent_module_merge import merge_lines, Conflict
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
        import environment_export
        import object_changes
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
        from agent_task_changes import _analysis
        edits = {'src/cf': {'old.bsl':(b'old',None), 'new.bsl':(None,b'new'), 'mod.bsl':(b'a',b'b')}}
        binding = dict(commit='1'*40, tree='2'*40, status='ready')
        status = dict(commit=binding['commit'], base_commit=binding['commit'])
        layers = dict(rlm=binding, sources=dict(status='ready'))
        with patch('agent_workspace_status.local_layers',return_value=layers):
            result = _analysis({},status,{},edits,False)
            self.assertTrue(result['usable'])
            self.assertEqual(result['read'], ['mod.bsl','new.bsl'])
            self.assertEqual(result['exclude'], ['mod.bsl','old.bsl'])
            layers['sources']['status'] = 'pending'
            self.assertFalse(_analysis({},status,{},edits,False)['usable'])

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
        import agent_task_changes
        params = dict(task=self.task['task'], output_directory=str(self.work/'out'),
                      expected_diff_sha256=digest, **extra)
        request = cli.validate(dict(schema=1, action='workspace.prepare', profile='test', params=params))
        return agent_task_changes.prepare(self.config, request['params'],
            lambda **kwargs:self.preview(self.main, self.extra), invoke)

    def test_task_diff_live_refresh_required_prevents_preparation(self):
        import agent_task_changes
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
        import agent_task_changes
        row = self.main[0]
        edits = {f'Catalogs/{name}/Ext/ObjectModule.bsl':(b'old', b'new') for name in ('A','B')}
        owner = str(uuid.uuid4())
        with patch.object(agent_task_changes,'_identity',return_value=owner) as lookup:
            actual = agent_task_changes._anchor(None,dict(commit='target'),row,edits)
            self.assertEqual(actual,owner)
            lookup.assert_called_once_with(None,'target','src/cf/Catalogs/A.xml')
            edits['Configuration.xml'] = (b'old', b'new')
            self.assertEqual(agent_task_changes._anchor(None,{},row,edits),row['root_id'])

    def test_task_prepare_rejects_stale_review_ambiguous_selection_and_removal(self):
        self.task_checkout()
        (self.directory / self.path).unlink()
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

    def test_task_prepare_extension_uses_complete_tree_and_rechecks_edits(self):
        root = self.extra[0]['path']
        self.task_checkout([root + '/Configuration.xml'])
        added = self.directory / root / 'Added.xml'
        added.write_bytes(b'<Added/>')
        digest = self.task_diff()['diff_sha256']
        def invoke(profile, action, params):
            self.assertEqual((profile, action), ('extra','changes.prepare'))
            source = Path(params['directory'])
            self.assertEqual((source/'Added.xml').read_bytes(), b'<Added/>')
            self.assertEqual((source/self.other[len(root)+1:]).read_bytes(), b'// 2\r\n')
            added.write_bytes(b'<New/>')
            return dict(has_changes=False)
        with self.assertRaisesRegex(ValueError, 'changed during preparation'):
            self.task_prepare(digest, invoke, base_cfe='base.cfe')
        self.assertFalse((self.work/'out').exists())

    def test_task_prepare_uses_verified_module_and_publishes_plannable_artifact(self):
        import agent_preparation
        import test_module_commit as sample
        from unittest import mock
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
        self.task_checkout(['src/cf/'+name])
        (self.directory/'src/cf'/name).write_bytes(case.request['module_text'].encode())
        digest = self.task_diff()['diff_sha256']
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
        with mock.patch.object(sample.ibcmd_backend.Compiler, 'execute', autospec=True, side_effect=case.overlay):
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
        probe = Mock(return_value=dict(repository_id=sample.REPO, user_id=str(uuid.uuid4()),
                     configuration_version='Test', captures=[], ready=True, conflicts=[]))
        plan = sample.commit_artifacts.make_plan(
            dict(prepared_directory=result['prepared_directory'],comment='Local test'),
            dict(url=row['endpoint'],platform=row['platform'],username='test',state_directory=str(self.work/'state')),
            probe)
        self.assertEqual(probe.call_args.args[0],'commit.inspect')
        self.assertTrue(plan['plan']['ready'])
        self.assertEqual(plan['plan']['packet_sha256'],packet['packet_sha256'])
        self.assertFalse(plan['executed'] or plan['captured'] or plan['committed'])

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
