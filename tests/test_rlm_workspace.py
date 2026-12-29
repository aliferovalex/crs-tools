"""Local-only RLM publication and retry tests."""
import json
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from crs_tools.agent import cli as agent_cli
from crs_tools.exports import configuration_export
from crs_tools.storage import partial_snapshot
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.workspace import rlm_workspace as rlm


class RlmWorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cache = self.base/'cache'
        self.root = self.base/'analysis'
        self.db = self.base/'index'/'methods.db'
        self.db.parent.mkdir()
        self.cfg = dict(limits={}, cache_directory=str(self.cache),
                        rlm=dict(directory=str(self.root), executable='rlm-test',
                                 index_directory=str(self.db.parent), compact=True, timeout_seconds=30))
        self.module = 'CommonModules/Example/Ext/Module.bsl'
        self.files = {'Configuration.xml': b'<Configuration/>', self.module: b'abc'}
        self.generation = 0
        self.actions = []
        self.failure = None
        probe = mock.patch.object(rlm.tool_version, 'require', return_value=(1, 53, 0))
        self.version = probe.start()
        self.addCleanup(probe.stop)
        command = mock.patch.object(rlm, '_run', side_effect=self.cli)
        command.start()
        self.addCleanup(command.stop)

    def cli(self, settings, operation):
        self.actions.append(operation)
        if self.failure:
            raise self.failure
        db = sqlite3.connect(self.db)
        try:
            db.executescript('CREATE TABLE IF NOT EXISTS index_meta(key,value);'
                             'CREATE TABLE IF NOT EXISTS modules(rel_path);'
                             'CREATE TABLE IF NOT EXISTS methods(name); DELETE FROM modules;')
            db.executemany('INSERT INTO modules VALUES(?)',
                           [(f.relative_to(self.root).as_posix(),) for f in self.root.rglob('*.bsl')])
            db.commit()
        finally:
            db.close()
        return f'  DB path:  {self.db}' if operation == 'build' else 'Updated'

    def publish(self, *, shared=False, complete=False):
        self.generation += 1
        key = f'{self.generation:032x}'
        folder = self.cache/'baselines'/key
        source = folder/'xml'
        source.mkdir(parents=True)
        branches = {}
        if shared:
            branches['CommonModules'] = self.result['baseline_id']
            partial_snapshot._join(self.source/'CommonModules', source/'CommonModules')
        rows = {}
        for name, raw in self.files.items():
            f = source/name
            if not f.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(raw)
            rows[name] = dict(bytes=len(raw), sha256=repository_cache.digest(raw), owner_ids=['owner'])
        meta = dict(repository_id='repo', repository_version=key, cache_generation=key,
                    cf_sha256='cf', root_id='root')
        manifest = dict(meta, schema=1, baseline_id=key, working_directory=str(self.base/'work'))
        if complete:
            manifest['xml_fingerprint'] = configuration_export.fingerprint(self.files)
        else:
            data = json.dumps(dict(meta, files=rows, shared_directories=branches)).encode()
            (folder/'coverage.json').write_bytes(data)
            manifest.update(kind='partial', coverage_sha256=repository_cache.digest(data))
            (source/'.crs-partial.json').write_text(json.dumps(dict(schema=1, baseline_id=key,
                                                    coverage_sha256=manifest['coverage_sha256'])))
        raw = json.dumps(manifest).encode()
        (folder/'manifest.json').write_bytes(raw)
        (self.cache/'baseline.json').write_text(json.dumps(dict(baseline_id=key,
                                                manifest_sha256=repository_cache.digest(raw))))
        self.source = source
        self.result = repository_baseline.header(self.cache)

    def invoke(self):
        from crs_tools.workspace import sync as agent_sync
        return agent_sync.finish_initialization(self.cfg, self.result.copy())

    def test_short_exclusive_stage_survives_collision_failure_and_retry(self):
        source=self.base/'s'
        root=self.base/'cf'
        state=self.base/'state.json'
        source.mkdir()
        occupied=self.base/'ab'
        occupied.mkdir()
        (occupied/'keep').write_bytes(b'other')
        # A file at MAX_PATH-1, with a shorter directory tree.
        prefix='Subsystems/'+'a'*70+'/Subsystems/'
        length=259-len(str(root))-1-len(prefix)-4
        self.assertGreater(length,0)
        name=prefix+'b'*length+'.xml'
        (source/name).parent.mkdir(parents=True)
        (source/name).write_bytes(b'file')
        args=source,root,{name:dict(bytes=4)},{},state,{}
        def fail(path,data):
            self.assertTrue((self.base/'cd'/name).is_file())
            raise OSError('interrupted')
        with mock.patch.object(rlm.uuid,'uuid4',side_effect=[mock.Mock(hex=s) for s in ('ab','cd')]), \
                mock.patch.object(rlm,'_save',side_effect=fail), self.assertRaisesRegex(OSError,'interrupted'):
            rlm._first(*args)
        self.assertFalse(root.exists())
        self.assertFalse((self.base/'cd').exists())
        self.assertFalse(state.exists())
        self.assertEqual((occupied/'keep').read_bytes(),b'other')
        rlm._first(*args)
        self.assertEqual((root/name).read_bytes(),b'file')
        self.assertEqual(json.loads(state.read_bytes())['status'],'pending')
        with self.assertRaisesRegex(ValueError,'new or managed'):
            rlm._first(*args)

    def test_create_change_delete_reuse_and_recover_missing_index(self):
        self.publish()
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        original = self.source
        self.assertTrue(os.path.samefile(original/self.module, self.root/self.module))
        self.assertEqual(self.invoke()['rlm']['operation'], 'reuse')
        self.files.update({'Configuration.xml': b'<Other/>', 'New.xml': b'new'})
        self.publish(shared=True)
        report = self.invoke()['rlm']
        self.assertEqual(report['changed_files'], 2)
        self.assertEqual(report['path_counts'], dict(added=1, modified=1, removed=0))
        self.assertEqual((self.root/'CommonModules').resolve(), self.root/'CommonModules')
        self.assertTrue(os.path.samefile(original/self.module, self.root/self.module))
        self.assertEqual((original/'Configuration.xml').read_bytes(), b'<Configuration/>')
        del self.files['New.xml']
        self.publish()
        report = self.invoke()['rlm']
        self.assertEqual(report['operation'], 'update')
        self.assertEqual(report['path_counts'], dict(added=0, modified=0, removed=1))
        self.assertFalse((self.root/'New.xml').exists())
        self.db.unlink()
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        self.assertEqual(self.actions, ['build', 'update', 'update', 'build'])

    def test_first_generation_with_shared_directories(self):
        self.publish()
        self.publish(shared=True)
        self.assertEqual(self.invoke()['rlm']['status'], 'ready')
        self.assertEqual((self.root/self.module).resolve(), self.root/self.module)
        self.assertTrue(os.path.samefile(self.source/self.module, self.root/self.module))

    def test_same_size_and_mtime_needs_rebuild(self):
        self.publish()
        self.invoke()
        stamp = (self.root/self.module).stat().st_mtime
        self.files[self.module] = b'xyz'
        self.publish()
        os.utime(self.source/self.module, (stamp, stamp))
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        self.assertEqual((self.root/self.module).read_bytes(), b'xyz')

    def test_index_failure_is_reported_and_retried_on_same_baseline(self):
        self.publish()
        self.failure = OSError('external command failed')
        result = self.invoke()
        self.assertEqual(result['baseline_id'], self.result['baseline_id'])
        self.assertEqual(result['rlm']['status'], 'failed')
        self.failure = None
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        self.assertEqual(self.invoke()['rlm']['operation'], 'reuse')

    def test_no_option_and_no_publication_after_failed_backend(self):
        self.publish()
        with mock.patch.object(agent_cli, 'backend', side_effect=ValueError('not published')):
            with self.assertRaisesRegex(agent_cli.CLIError, 'sync_environment'):
                agent_cli.run_configured(dict(action='workspace.init', params=dict(directory=str(self.base/'work'))), self.cfg)
        del self.cfg['rlm']
        self.assertNotIn('rlm', self.invoke())
        self.version.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_minimum_release_checked_before_build_reuse_and_update(self):
        self.publish()
        self.version.side_effect = ValueError('rlm-bsl-index 1.53.0 or newer is required. Found 1.52.9')
        self.assertIn('1.53.0', self.invoke()['rlm']['error'])
        self.assertFalse(self.root.exists())
        self.version.side_effect = None
        self.assertEqual(self.invoke()['rlm']['version'], '1.53.0')
        self.version.side_effect = ValueError('Cannot verify rlm-bsl-index version')
        self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.files[self.module] = b'changed'
        self.publish()
        self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.assertEqual((self.root/self.module).read_bytes(), b'abc')
        self.assertEqual(self.actions, ['build'])
        self.version.side_effect = None
        self.version.return_value = (1, 54, 0)
        report = self.invoke()['rlm']
        self.assertEqual((report['version'], report['operation']), ('1.54.0', 'update'))

    def test_newer_release_still_offers_verified_paths(self):
        self.version.return_value = (1, 54, 0)
        report, run = self.sync_git(self.git_projection())
        self.assertEqual(report['mode'], 'git_delta')
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['release'], '1.54.0')

    def test_rebind_index_on_commit_without_tree_changes(self):
        self.publish()
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        side = self.base/'.analysis.crs.json'
        binding = dict(commit='1'*40, tree='2'*40, index_sha256='3'*64)
        for commit in ('1'*40, '4'*40):
            binding['commit'] = commit
            result = rlm.refresh(self.cfg, dict(self.result, analysis_binding=binding))
            self.assertEqual(result['operation'], 'reuse')
            marker = json.loads(side.read_bytes())
            self.assertEqual({k:marker[k] for k in binding}, binding)
        self.assertEqual(self.actions, ['build'])
        marker['files'][self.module] = '5'*64
        marker.pop('tree')
        rlm._save(side, marker)
        self.assertEqual(rlm.refresh(self.cfg, dict(self.result, analysis_binding=binding))['status'], 'failed')
        self.assertNotIn('tree', json.loads(side.read_bytes()))

    def test_foreign_directory_and_unmanaged_changes(self):
        self.publish()
        self.root.mkdir()
        self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.root.rmdir()
        self.assertEqual(self.invoke()['rlm']['status'], 'ready')
        foreign = self.root/'New.xml'
        foreign.write_bytes(b'local')
        self.files['New.xml'] = b'new'
        self.publish()
        self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.assertEqual(foreign.read_bytes(), b'local')

    def test_reject_replaced_directory(self):
        self.publish()
        self.invoke()
        outside = self.base/'outside'
        (self.root/'CommonModules').rename(outside)
        partial_snapshot._join(outside, self.root/'CommonModules')
        self.files[self.module] = b'updated'
        self.publish()
        self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.assertEqual((outside/'Example/Ext/Module.bsl').read_bytes(), b'abc')

    def test_completeness_check(self):
        self.publish()
        self.invoke()
        with self.assertRaises(ValueError):
            rlm._check(self.db, ['other.bsl'])
        db = sqlite3.connect(self.db)
        db.execute("INSERT INTO index_meta VALUES('build_in_progress','1')")
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            rlm._check(self.db, self.files)

    def test_interrupted_delta_followed_by_another_generation(self):
        self.publish()
        self.invoke()
        self.files.update({'A.xml': b'one', 'B.xml': b'two'})
        self.publish()
        real = os.replace
        def fail_second(src, dest):
            if dest == self.root/'B.xml':
                raise OSError('busy')
            real(src, dest)
        with mock.patch.object(os, 'replace', side_effect=fail_second):
            self.assertEqual(self.invoke()['rlm']['status'], 'failed')
        self.assertTrue((self.root/'A.xml').exists())
        del self.files['A.xml']
        self.files['B.xml'] = b'three'
        self.publish()
        self.assertEqual(self.invoke()['rlm']['status'], 'ready')
        self.assertFalse((self.root/'A.xml').exists())
        self.assertEqual((self.root/'B.xml').read_bytes(), b'three')

    def test_profile_only_settings(self):
        repo = dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529', username='a',
                    password_env='RLM_TEST_PASS', cache_directory='cache',
                    rlm=dict(directory='analysis', executable='bin/index', index_directory='index'))
        with mock.patch.dict(os.environ, RLM_TEST_PASS=''):
            def config():
                return agent_cli.configuration(self.base/'config.json', 'demo', 'workspace.init', {},
                    document=dict(schema=1, repositories={'demo':repo}))
            self.assertEqual(config()['rlm']['directory'], str(self.root))
            self.assertEqual(config()['rlm']['index_directory'], str(self.base/'index'))
            repo['rlm'].pop('index_directory')
            self.assertEqual(config()['rlm']['index_directory'], str(self.base/'shared/rlm/index'))
            repo['rlm']['compact'] = 1
            with self.assertRaises(agent_cli.CLIError):
                config()

    def test_workspace_index_follows_mirror_and_protects_tasks(self):
        from crs_tools.workspace import environment as agent_environment
        path = self.base/'profiles.json'
        document = dict(schema=1, repositories={}, environments={})
        for name, space in [('dev','first'), ('test','first'), ('other','second')]:
            document['repositories'][name] = dict(
                url='tcp://localhost:1542/Test', platform='8.5.1.1529', username='a',
                password_env='RLM_TEST_PASS', cache_directory=name+'/cache', sync_environment=name,
                rlm=dict(directory=name+'/src/cf', executable='bin/index'))
            document['environments'][name] = dict(configuration=name, extensions={},
                source_directory=name+'/src', git_directory=space+'/xml.git')
        def resolve(name):
            with mock.patch.dict(os.environ, RLM_TEST_PASS=''):
                return agent_cli.configuration(path, name, 'workspace.init', {}, document=document)
        first = self.base/'first/shared/rlm/index'
        self.assertEqual(resolve('dev')['rlm']['index_directory'], str(first))
        self.assertEqual(resolve('test')['rlm']['index_directory'], str(first))
        self.assertEqual(resolve('other')['rlm']['index_directory'], str(self.base/'second/shared/rlm/index'))
        self.assertFalse(first.exists())
        self.assertNotIn('index_directory', document['repositories']['dev']['rlm'])
        document['environments']['other']['tasks_directory'] = str(first/'tasks')
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            agent_environment.settings(document, path, 'other')
        del document['environments']['other']['tasks_directory']
        repo = document['repositories']['dev']
        for invalid in ('', None):
            repo['rlm']['index_directory'] = invalid
            with self.assertRaises(agent_cli.CLIError):
                resolve('dev')
        repo.pop('rlm')
        self.assertNotIn('rlm', resolve('dev'))

    def test_complete_export_and_incomplete_database_retry(self):
        self.publish(complete=True)
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        db = sqlite3.connect(self.db)
        db.execute('DELETE FROM modules')
        db.commit()
        db.close()
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')

    def git_projection(self):
        self.root = self.base/'src/cf'
        self.root.parent.mkdir()
        venv = self.base/'venv'
        exe = venv/'bin'/'rlm-bsl-index'
        exe.parent.mkdir(parents=True)
        (venv/'pyvenv.cfg').touch()
        exe.with_name('python.exe' if os.name == 'nt' else 'python').touch()
        exe.touch()
        self.cfg['rlm'].update(directory=str(self.root), executable=str(exe))
        self.publish()
        self.binding = dict(commit='1'*40, tree='a'*40, index_sha256='before')
        self.assertEqual(rlm.refresh(self.cfg, dict(self.result, analysis_binding=self.binding))['operation'], 'build')
        with closing(sqlite3.connect(self.db)) as db:
            db.executemany('INSERT INTO index_meta VALUES(?, ?)', [
                ('git_head_commit', '1'*40), ('git_dirty_paths', '[]')])
            db.commit()
        self.binding = dict(commit='2'*40, tree='b'*40, index_sha256='after')
        self.files[self.module] = b'changed'
        self.publish()
        self.inventory = rlm._inventory(self.source.parent, self.result)
        source = mock.Mock(spec=rlm.git_baseline.Source)
        source.git = mock.Mock()
        source.git.execute.side_effect = lambda *a: mock.Mock(stdout={'1':b'a','2':b'b'}[a[-1][0]]*40)
        source.tree = self.binding['tree']
        source.changed.return_value = {self.module}
        def read_files(rows, consume):
            for name in rows:
                consume(name, self.files[name])
        source.read_files.side_effect = read_files
        return source

    def sync_git(self, source, code=0, *, extensions=None, response=None):
        response = dict(response or {}, delta=dict(format_source='git', sqlite='optimize'))
        reply = mock.Mock(returncode=code, stdout=json.dumps(response).encode())
        with mock.patch.object(rlm.git_baseline, 'source', return_value=source), \
                mock.patch.object(rlm.subprocess, 'run', return_value=reply) as run:
            report = rlm.refresh(self.cfg, dict(self.result, analysis_inventory=self.inventory,
                                                analysis_extensions=extensions,
                                                analysis_binding=self.binding))
            return report, run

    def test_publish_scans_only_in_ready_marker(self):
        source = self.git_projection()
        scans = {'ext':dict(rows=[], sha256='digest')}
        stats = dict(scanned=1, reused=0)
        report, run = self.sync_git(source, extensions={'ext':'tree'}, response=dict(scans=scans, stats=stats))
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['extensions'], {'ext':'tree'})
        self.assertEqual(report['overrides'], stats)
        self.assertNotIn('override_scans', report)
        marker = json.loads((self.root.parent/'.cf.crs.json').read_bytes())
        self.assertEqual(marker['override_scans'], scans)
        self.assertNotIn('override_stats', marker)
        self.assertNotIn('delta_stats', marker)

    def extension_projection(self):
        source = self.git_projection()
        self.files[self.module] = b'abc'
        self.publish()
        self.inventory = rlm._inventory(self.source.parent, self.result)
        source.tree = self.binding['tree'] = 'a'*40
        source.changed.return_value = set()
        source.git.execute.side_effect = lambda *a: mock.Mock(stdout=b'a'*40)
        return source

    def test_extension_only_updates_reuse_scans_and_skip_unchanged_trees(self):
        source = self.extension_projection()
        scans = {'ext': dict(rows=[], sha256='digest')}
        response = dict(scans=scans, stats=dict(scanned=1, reused=0))
        trees = {'ext':'first'}
        report, run = self.sync_git(source, extensions=trees, response=response)
        self.assertEqual(report['mode'], 'git_delta', report)
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertEqual(plan['paths'], [])
        self.assertEqual(plan['tree'], plan['previous_tree'])
        self.assertEqual(plan['previous_scans'], {})
        self.assertNotIn('listing', plan)
        self.binding['commit'] = '3'*40
        report, run = self.sync_git(source, extensions=trees)
        self.assertEqual(report['operation'], 'reuse')
        run.assert_not_called()
        self.binding['commit'] = '4'*40
        report, run = self.sync_git(source, extensions={'ext':'next'}, response=response)
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['previous_scans'], scans)
        self.assertEqual(report['changed_files'], 0)
        report, run = self.sync_git(source, extensions={}, response=dict(scans={}, stats={}))
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['extensions'], {})
        self.assertEqual(self.actions, ['build'])

    def test_declined_extension_only_refresh_rebuilds_instead_of_empty_cli_update(self):
        report, _ = self.sync_git(self.extension_projection(), code=78, extensions={'ext':'new'})
        self.assertEqual(report['operation'], 'build')
        self.assertEqual(self.actions, ['build', 'build'])

    def test_declined_mixed_delta_cannot_skip_changed_extensions(self):
        report, run = self.sync_git(self.git_projection(), code=78, extensions={'ext':'new'})
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertTrue(plan['paths'])
        self.assertTrue(plan['extensions_changed'])
        self.assertEqual(report['operation'], 'build')
        self.assertEqual(self.actions, ['build', 'build'])

    def test_mixed_delta_includes_removal_of_last_extension(self):
        source = self.git_projection()
        side = self.root.parent/'.cf.crs.json'
        old = json.loads(side.read_bytes())
        side.write_text(json.dumps(dict(old, extension_trees={'ext':'old'})))
        report, run = self.sync_git(source, extensions={}, response=dict(scans={}, stats={}))
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertTrue(plan['extensions_changed'])
        self.assertEqual(plan['extensions'], {})
        self.assertEqual(report['mode'], 'git_delta')

    def test_extension_refresh_failure_requires_recovery_before_reuse(self):
        source = self.extension_projection()
        trees = {'ext':'new'}
        report, _ = self.sync_git(source, code=1, extensions=trees)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(json.loads((self.root.parent/'.cf.crs.json').read_bytes())['status'], 'pending')
        report, run = self.sync_git(source, extensions=trees)
        run.assert_not_called()
        self.assertEqual(report['operation'], 'build')
        self.assertEqual(self.sync_git(source, extensions=trees)[0]['operation'], 'reuse')

    def test_xml_change_forces_new_extension_scan(self):
        source = self.git_projection()
        self.files['Configuration.xml'] = b'<Changed/>'
        self.publish()
        self.inventory = rlm._inventory(self.source.parent, self.result)
        source.changed.return_value.add('Configuration.xml')
        report, run = self.sync_git(source, extensions={'ext':'tree'}, response=dict(scans={}, stats={}))
        self.assertEqual(report['mode'], 'git_delta')
        self.assertNotIn('previous_scans', json.loads(run.call_args.kwargs['input']))
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertEqual(plan['listing']['modules'], 1)
        self.assertEqual(plan['navigation'], rlm.rlm_delta.navigation_digest(self.files))

    def test_inventory_and_existing_module_keep_navigation_and_previous_scans(self):
        self.files['ConfigDumpInfo.xml'] = b'old inventory'
        source = self.git_projection()
        self.files['ConfigDumpInfo.xml'] = b'new inventory'
        self.publish()
        self.inventory = rlm._inventory(self.source.parent, self.result)
        source.changed.return_value.add('ConfigDumpInfo.xml')
        report, run = self.sync_git(source, extensions={'ext':'tree'}, response=dict(scans={}, stats={}))
        self.assertEqual(report['mode'], 'git_delta', report)
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertTrue(plan['module_delta'])
        self.assertIn('previous_scans', plan)
        self.assertEqual(plan['navigation'], rlm.rlm_delta.navigation_digest(self.files))
        self.assertEqual(set(plan['paths']), {self.module, 'ConfigDumpInfo.xml'})

    def test_verified_paths_reach_delta_and_target_commit(self):
        source = self.git_projection()
        report, run = self.sync_git(source)
        self.assertEqual(report['mode'], 'git_delta')
        self.assertEqual(self.actions, ['build'])
        run.assert_called_once()
        plan = json.loads(run.call_args.kwargs['input'])
        self.assertEqual(plan['paths'], [self.module])
        from crs_tools.workspace import rlm_delta
        self.assertEqual(run.call_args.args[0][1:], ['-I', '-B', rlm_delta.__file__])
        declined = subprocess.run([sys.executable, *run.call_args.args[0][1:]],
                                  input=b'{"release":"incompatible"}', capture_output=True, cwd=self.base)
        self.assertEqual(declined.returncode, 78, declined.stderr)
        self.assertEqual(plan['listing']['modules'], 1)
        self.assertEqual(report['delta'], dict(format_source='git', sqlite='optimize'))
        self.assertEqual(plan['counts'], dict(added=0, changed=1, removed=0))
        self.assertEqual((plan['head'], plan['commit']), ('1'*40, '2'*40))
        self.assertEqual(self.sync_git(source)[0]['operation'], 'reuse')

    def test_prior_publication_recorded_as_dirty_must_match_previous_tree(self):
        source = self.git_projection()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE index_meta SET value=? WHERE key='git_head_commit'", ('3'*40,))
            db.execute("UPDATE index_meta SET value=? WHERE key='git_dirty_paths'", (json.dumps([self.module]),))
            db.commit()
        source.git.execute.side_effect = lambda *a: mock.Mock(stdout={'1':b'a','2':b'b','3':b'c'}[a[-1][0]]*40)
        with mock.patch.object(rlm.git_baseline.Tree, 'changed', return_value={self.module}) as prior:
            report, run = self.sync_git(source)
        prior.assert_called_once_with('c'*40)
        self.assertEqual(report['mode'], 'git_delta')
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['head'], '3'*40)

    def test_worker_checks_snapshot_under_lock_before_any_write(self):
        from crs_tools.workspace import rlm_delta
        plan = dict(root=str(self.root), database=str(self.db), compact=True, head='1'*40, dirty='[]')
        meta = dict(base_path=str(self.root), version='19', builder_version='19', git_dirty_paths='[]',
                    git_head_commit='1'*40, git_dirty_unreliable='0',
                    has_calls='0', has_metadata='0', has_fts='1', has_synonyms='1')
        self.assertTrue(rlm_delta.compatible(meta, plan))
        for key, value in dict(base_path='other', version='18', builder_version='20',
                               git_dirty_paths='["other.bsl"]', git_head_commit='2'*40,
                               git_dirty_unreliable='1', build_in_progress='1', has_calls='1').items():
            with self.subTest(key=key):
                self.assertFalse(rlm_delta.compatible(dict(meta, **{key:value}), plan))

    def test_unrelated_dirty_path_disables_delta(self):
        source = self.git_projection()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE index_meta SET value=? WHERE key='git_dirty_paths'", ('["foreign.bsl"]',))
            db.commit()
        report, run = self.sync_git(source)
        run.assert_not_called()
        self.assertEqual(report['mode'], 'cli')
        self.assertEqual(self.actions, ['build', 'update'])

    def test_delta_declined_before_writes_uses_cli(self):
        report, run = self.sync_git(self.git_projection(), 78)
        run.assert_called_once()
        self.assertEqual(report['mode'], 'cli')
        self.assertEqual(self.actions, ['build', 'update'])

    def test_resume_from_verified_previous_index_and_reject_dirty_or_foreign_binding(self):
        source = self.git_projection()
        side = self.root.parent/'.cf.crs.json'
        old = json.loads(side.read_bytes())
        recovery = rlm.rlm_recovery
        data = {k:dict(bytes=3 if k == self.module else len(self.files[k]), sha256=v)
                for k,v in old['files'].items()}
        old['index_sha256'] = recovery.snapshot.index_hash(data)
        rlm._save(side, old)
        with closing(sqlite3.connect(self.db)) as db:
            db.executemany('INSERT INTO index_meta VALUES(?, ?)', dict(
                base_path=str(self.root), git_dirty_unreliable='0', builder_version='19', version='19',
                has_calls='0', has_metadata='0', has_fts='0', has_synonyms='0').items())
            db.commit()
        failed, _ = self.sync_git(source, code=1)
        self.assertEqual(failed['status'], 'failed')
        state = json.loads(side.read_bytes())
        saved = state['previous_index']
        def restore(evidence):
            return recovery.previous(evidence, source, state, self.inventory[0], self.root, rlm._delta_plan)
        with mock.patch.object(rlm.git_baseline.Tree, 'inventory_after', return_value=data):
            self.assertIsNone(restore(dict(saved, checksum='foreign')))
            self.assertEqual(restore(saved)[1], {self.module})
            with closing(sqlite3.connect(self.db)) as db:
                db.execute("UPDATE index_meta SET value='1' WHERE key='git_dirty_unreliable'")
                db.commit()
                self.assertIsNone(restore(saved))
                db.execute("UPDATE index_meta SET value='0' WHERE key='git_dirty_unreliable'")
                db.commit()
            report, worker = self.sync_git(source)
            worker.assert_called_once()
            self.assertEqual(report['mode'], 'git_delta')
            self.assertEqual(report['changed_files'], 0)
            self.assertEqual(self.actions, ['build'])

    def test_recover_committed_extension_receipt_without_worker(self):
        source = self.git_projection()
        extensions = {'ext': '9'*40}
        report, _ = self.sync_git(source, code=1, extensions=extensions)
        self.assertEqual(report['status'], 'failed')
        side = self.root.parent/'.cf.crs.json'
        pending = json.loads(side.read_bytes())
        self.assertEqual(pending['source_status'], 'ready')
        self.assertNotIn('files', pending['previous_index']['binding'])
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE index_meta SET value=? WHERE key='git_head_commit'", (self.binding['commit'],))
            db.executemany('INSERT INTO index_meta VALUES(?, ?)', dict(
                base_path=str(self.root), git_dirty_unreliable='0', builder_version='19', version='19',
                has_calls='0', has_metadata='0', has_fts='0', has_synonyms='0').items())
            db.execute('CREATE TABLE extension_overrides(name)')
            db.execute("INSERT INTO extension_overrides VALUES('hook')")
            proof = rlm.rlm_delta.receipt(db, rlm.rlm_recovery.token(pending))
            db.execute("INSERT INTO index_meta VALUES('crs_publication', ?)", (proof,))
            db.commit()
        self.assertFalse(rlm.rlm_recovery.confirmed(self.db, self.root, dict(pending, extension_trees={})))
        report, worker = self.sync_git(source, extensions=extensions)
        self.assertEqual(report['mode'], 'recovered')
        worker.assert_not_called()
        self.assertEqual(self.actions, ['build'])
        self.assertEqual(source.read_files.call_count, 1)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE extension_overrides SET name='wrong'")
            db.commit()
        self.assertFalse(rlm.rlm_recovery.confirmed(self.db, self.root, pending))
        report, _ = self.sync_git(source, extensions=extensions)
        self.assertEqual(report['operation'], 'build')

    def test_recover_initial_stage_only_by_identity_and_contents(self):
        folder = self.base/'ab'
        folder.mkdir()
        (folder/'Configuration.xml').write_bytes(b'xml')
        info = folder.stat()
        journal = dict(status='pending', tree='target', stage=['ab', info.st_dev, info.st_ino],
                       files={'Configuration.xml':repository_cache.digest(b'xml')})
        with self.assertRaises(ValueError):
            rlm.resume_stage(self.root, dict(journal, stage=['ab', info.st_dev, -1]), 'target')
        with self.assertRaises(ValueError):
            rlm.resume_stage(self.root, dict(journal, files={}), 'target')
        rlm.resume_stage(self.root, journal, 'target')
        self.assertEqual((self.root/'Configuration.xml').read_bytes(), b'xml')

    def test_failed_delta_stays_pending_until_rebuild(self):
        source = self.git_projection()
        report, run = self.sync_git(source, 1)
        run.assert_called_once()
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(self.actions, ['build'])
        self.assertEqual(json.loads((self.root.parent/'.cf.crs.json').read_bytes())['status'], 'pending')
        report, run = self.sync_git(source)
        run.assert_not_called()
        self.assertEqual(report['operation'], 'build')

    def test_inconsistent_git_paths_rejected_before_projection(self):
        source = self.git_projection()
        source.changed.return_value = {'extra.bsl'}
        report, run = self.sync_git(source)
        run.assert_not_called()
        self.assertEqual(report['status'], 'failed')
        self.assertEqual((self.root/self.module).read_bytes(), b'abc')

    def test_mcp_waits_only_for_commands_that_run_the_indexer(self):
        from crs_tools.agent.mcp import CLIRunner
        path = self.base/'config.json'
        env = dict(configuration='ka', source_directory='src')
        settings = dict(repositories=dict(ka=self.cfg, slow=dict(rlm={}), plain={}),
                        environments=dict(test=env, other=dict(env, configuration='slow'),
                                          bare=dict(configuration='ka'), plain=dict(env, configuration='plain')))
        path.write_text(json.dumps(settings))
        runner = CLIRunner(path, self.base, timeout=100)
        apply = dict(dry_run=False)
        for action, profile, params, timeout in [
                ('workspace.sync','test',apply,130),('workspace.update','test',apply,130),
                ('workspace.update','other',apply,7300),('workspace.sync','plain',apply,100),
                ('workspace.sync','bare',apply,100),('workspace.sync','test',{},100),
                ('workspace.update','test',dict(dry_run=False,sync=False),100),
                ('workspace.update','test',dict(dry_run=True),100),('workspace.diff','test',{},100),
                ('workspace.prepare','test',{},100),('workspace.sync','missing',apply,100)]:
            with self.subTest(action=action, profile=profile, params=params):
                with mock.patch('crs_tools.agent.mcp.subprocess.run',side_effect=OSError()) as run:
                    runner(dict(action=action, profile=profile, params=params))
                    self.assertEqual(run.call_args.kwargs['timeout'],timeout)

    def test_mcp_waits_for_configured_indexer_on_init(self):
        from crs_tools.agent.mcp import CLIRunner
        path = self.base/'config.json'
        path.write_text(json.dumps(dict(repositories={'ka':self.cfg})))
        runner = CLIRunner(path, self.base, timeout=100)
        self.assertEqual(runner._time_budget(dict(action='workspace.init', profile='ka')), 130)
        self.assertEqual(runner._time_budget(dict(action='workspace.init', profile='other')), 100)
        self.assertEqual(runner._time_budget(dict(action='connect', profile='ka')), 100)


class FormatAndStatisticsTests(unittest.TestCase):
    def setUp(self):
        from crs_tools.workspace import rlm_delta
        self.delta = rlm_delta
        self.plan = dict(root='main', paths=['Module.bsl'], counts=dict(changed=1),
                         listing=dict(modules=3, directories=['Ext', 'Catalogs', 'Ignored']))
        self.meta = dict(source_format='cf', has_configuration_xml='1', shallow_bsl_count='3')

    def test_listing_matches_rlm_depth_and_case_rules(self):
        files = ['Configuration.xml', 'Root.bsl', 'Catalogs/Item/Ext/Module.bsl',
                 'CommonModules/Example/Ext/Upper.BSL', 'a/b/c/d/Deep.bsl']
        result = rlm._cf_listing(files)
        self.assertEqual(result['modules'], 2)
        self.assertIn('Ext', result['directories'])
        self.assertNotIn('d', result['directories'])
        self.assertIsNone(rlm._cf_listing(files[1:]))
        self.assertIsNone(rlm._cf_listing(['Configuration.xml', 'a/b/c/Ext/Module.bsl']))

    def test_scoped_detector_uses_verified_count_and_restores_after_failure(self):
        from types import SimpleNamespace
        def original(base_path):
            return 'walk ' + base_path
        detector = SimpleNamespace(_detect_format_listing=original, FormatInfo=SimpleNamespace,
                                   SourceFormat=SimpleNamespace(CF='cf'), METADATA_CATEGORIES={'Catalogs'})
        package = SimpleNamespace(format_detector=detector)
        details = {}
        with mock.patch.dict('sys.modules', rlm_tools_bsl=package):
            with self.assertRaises(RuntimeError):
                with self.delta._format_context(self.plan, self.meta, details):
                    info = detector._detect_format_listing('main')
                    self.assertEqual((info.primary_format, info.bsl_file_count), ('cf', 3))
                    self.assertEqual(info.metadata_categories_found, ['Catalogs'])
                    self.assertEqual(detector._detect_format_listing('another'), 'walk another')
                    raise RuntimeError
            self.assertIs(detector._detect_format_listing, original)
            self.assertEqual(details['format_source'], 'git')
            mixed = dict(self.plan, previous_modules=1)
            with self.delta._format_context(mixed, dict(self.meta, shallow_bsl_count='1'), {}):
                self.assertEqual(detector._detect_format_listing('main').bsl_file_count, 3)
            with self.delta._format_context(mixed, self.meta, {}):
                self.assertIs(detector._detect_format_listing, original)
            for invalid in [dict(source_format='edt'), dict(shallow_bsl_count='4'), dict(has_configuration_xml='0')]:
                with self.delta._format_context(self.plan, dict(self.meta, **invalid), {}):
                    self.assertIs(detector._detect_format_listing, original)
            detector._detect_format_listing = lambda new_signature: 'native'
            with self.delta._format_context(self.plan, self.meta, {}):
                self.assertEqual(detector._detect_format_listing('main'), 'native')

    def test_selector_proofs_bind_both_file_versions_and_delta(self):
        path = 'Roles/Buyer/Ext/Rights.xml'
        proofs = {path:('old', 'new', ['A.X', 'A.Y'])}
        for before, after, paths, ok in [('old', 'new', {path}, True), ('stale', 'new', {path}, False),
                                         ('old', 'other', {path}, False), ('old','new',set(),False)]:
            selected = rlm._verified_selectors(proofs, paths, {path:before}, {path:after})
            self.assertEqual(selected, {path:['A.X','A.Y']} if ok else {})

    def test_navigation_reuses_verified_listing_and_falls_back_on_hidden_gap(self):
        from types import SimpleNamespace
        def walk(base_path):
            return ['fallback']
        bsl = SimpleNamespace(_collect_file_paths=walk, _FILE_NAV_EXTENSIONS={'.bsl','.xml','.mdo'},
                              _SKIP_DIRS_NAV=set())
        with closing(sqlite3.connect(':memory:')) as db, tempfile.TemporaryDirectory() as work:
            db.execute('CREATE TABLE file_paths(rel_path,extension,dir_path,filename,depth,size,mtime)')
            db.executemany("INSERT INTO file_paths VALUES(?, '.xml', '', ?, 1, 0, 0)",
                           [('A.xml','A.xml'),('B.xml','B.xml')])
            (Path(work)/'C.bsl').write_bytes(b'test')
            plan = dict(root=work,paths=['B.xml','C.bsl'],
                        navigation=self.delta.navigation_digest(['A.xml','C.bsl','file.png']))
            details = {}
            with self.delta._navigation_context(bsl, db, plan, details):
                rows = bsl._collect_file_paths(work)
                self.assertEqual([(r[0],r[5]) for r in rows], [('A.xml',0),('C.bsl',4)])
                self.assertEqual(details,dict(navigation='git'))
                db.execute("DELETE FROM file_paths WHERE rel_path='A.xml'")
                self.assertEqual(bsl._collect_file_paths(work), ['fallback'])
            self.assertIs(bsl._collect_file_paths,walk)

    def test_verified_role_reuses_only_unaffected_rows_in_scope(self):
        from types import SimpleNamespace
        path = 'Roles/Buyer/Ext/Rights.xml'
        item = ('Buyer', Path('cf')/path)
        native = mock.Mock(return_value='parsed')
        def original(base, item):
            return native(base, item)
        bsl = SimpleNamespace(_rights_file_data=original, _RoleData=lambda r,f,e:(r,f,e))
        details = {}
        plan = dict(root='cf', role_selectors={path:['A.X','A.Y']})
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE role_flags(id,role_name,set_for_new_objects,file)')
            for table in ('role_rights','role_exclusions'):
                db.execute('CREATE TABLE '+table+'(id,role_name,object_name,right_name,file)')
            db.execute("INSERT INTO role_flags VALUES(1,'Buyer',1,?)", (path,))
            db.execute("INSERT INTO role_rights VALUES(1,'Buyer','A.B','View',?)", (path,))
            with self.delta._role_context(bsl, db, plan, details):
                db.execute('DELETE FROM role_rights')
                rows = bsl._rights_file_data(Path('cf'),item)
                self.assertEqual(rows, ([('Buyer','A.B','View',path)],[('Buyer',1,path)],[]))
                self.assertEqual(bsl._rights_file_data(Path('other'),item), 'parsed')
            self.assertIs(bsl._rights_file_data, original)
            db.execute("INSERT INTO role_exclusions VALUES(2,'Buyer','A.X','View',?)",(path,))
            with self.delta._role_context(bsl, db, plan, details):
                self.assertEqual(bsl._rights_file_data(Path('cf'),item), 'parsed')
            self.assertEqual(details,dict(roles_reused=1))

    def test_selective_statistics_require_existing_stats_and_compatible_sqlite(self):
        bsl = mock.Mock()
        for version, ready, changed, expected in [
                ((3, 45, 3), True, 1, 'ANALYZE'), ((3, 46, 0), False, 1, 'ANALYZE'),
                ((3, 46, 0), True, 0, 'ANALYZE'), ((3, 46, 0), True, 1, 'PRAGMA optimize')]:
            with self.subTest(version=version, ready=ready, changed=changed), \
                    mock.patch.object(sqlite3, 'sqlite_version_info', version):
                conn = mock.Mock()
                bsl._planner_stats_present.return_value = ready
                self.plan['counts']['changed'] = changed
                self.delta._maintain(bsl, conn, self.plan)
                conn.execute.assert_called_once_with(expected)

    def test_sqlite_failure_propagates(self):
        conn = mock.Mock()
        conn.execute.side_effect = sqlite3.OperationalError('failed')
        with self.assertRaises(sqlite3.OperationalError):
            self.delta._maintain(mock.Mock(), conn, self.plan)


class ModuleDeltaTests(unittest.TestCase):
    module = 'CommonModules/Пример/Ext/Module.bsl'
    inventory = 'ConfigDumpInfo.xml'

    def test_only_verified_replacements_are_eligible(self):
        current = {'Configuration.xml', self.module, self.inventory, 'Documents/A.xml'}
        template = 'Documents/A/Templates/Печать.xml'
        mixed = {self.module, self.inventory, template}
        for release, before, after, paths in [
                ('1.53.0', current, current, {self.inventory}),
                ('1.53.0', current, current | {template}, mixed),
                ('1.53.0', current | {template}, current, mixed),
                ('1.53.0', current | {template}, current | {template}, mixed),
                ('1.53.0', current, current, {self.module, 'Documents/A.xml'}),
                ('1.53.0', current, current, {self.module, 'Configuration.xml'}),
                ('1.53.0', current - {self.inventory}, current, {self.module, self.inventory}),
                ('1.53.0', current - {self.module}, current, {self.module, self.inventory}),
                ('1.53.0', current, current - {self.module}, {self.module, self.inventory}),
                ('1.54.0', current, current, {self.module, self.inventory})]:
            with self.subTest(release=release, paths=paths):
                plan = dict(release=release)
                rlm._listing_plan(plan, after, before, paths)
                self.assertNotIn('module_delta', plan)

    def test_failed_phase_is_timed_and_restores_original_hook(self):
        from types import SimpleNamespace
        read = mock.Mock(side_effect=RuntimeError('metadata unavailable'))
        bsl = SimpleNamespace(_collect_metadata_tables=read)
        details = dict(seconds={})
        with self.assertRaisesRegex(RuntimeError, 'metadata unavailable'):
            with rlm.rlm_delta._profile(bsl, details):
                bsl._collect_metadata_tables()
        self.assertIs(bsl._collect_metadata_tables, read)
        self.assertGreaterEqual(details['seconds']['metadata'], 0)

    def run_delta(self, change='', *, managers=None, expected_scan=False, version='1.53.0',
                  migrated='1', mixed=False):
        from types import SimpleNamespace
        from crs_tools.workspace import rlm_delta
        with tempfile.TemporaryDirectory() as work, closing(sqlite3.connect(':memory:')) as db:
            path = Path(work).resolve()/'index.db'
            db.executescript('CREATE TABLE index_meta(key TEXT PRIMARY KEY,value TEXT);'
                             'CREATE TABLE modules(id,rel_path,object_name,category,module_type);'
                             'CREATE TABLE methods(module_id,name,is_export);'
                             "INSERT INTO methods VALUES(1,'Вызов',1),(1,'Внутри',0);")
            db.execute("INSERT INTO modules VALUES(1,?,'Пример','CommonModules','Module')", (self.module,))
            meta = dict(base_path=work, builder_version='19', version='19', git_dirty_unreliable='0',
                        git_head_commit='old', git_dirty_paths='[]', has_calls='1', has_metadata='1',
                        has_fts='0', has_synonyms='0', has_configuration_xml='1', source_format='cf',
                        qualified_callers_reresolved=migrated)
            db.executemany('INSERT INTO index_meta VALUES(?,?)', meta.items())
            db.commit()
            paths = {self.module, self.inventory}
            if mixed:
                paths.add('Documents/A.xml')
            files = paths | {'Configuration.xml'}
            plan = dict(root=work, database=str(path), release=version, compact=False, commit='new',
                        counts=dict(added=0, changed=1, removed=0), paths=sorted(paths), head='old', dirty='[]')
            rlm._listing_plan(plan, files, files, paths)
            calls = mock.Mock()

            class Lock:
                def acquire(self):
                    calls.lock()

            class Index:
                def update(self, root):
                    Lock().acquire()
                    return self._update_locked(root, path, db)

                def _update_git_fast(self, conn, base_path, base, git_changed, git_head, prefix,
                                     build_calls, has_metadata, has_fts, has_synonyms, reusable_dirty):
                    calls.update(git_changed, has_metadata)
                    if has_metadata:
                        bsl._collect_metadata_tables()
                        bsl._insert_metadata_tables_selective()
                    if change:
                        conn.execute(change)
                    self._reresolve_qualified_callers(conn, {'пример'}, managers or set())
                    self._refresh_call_resolution_stats(conn)
                    conn.execute("UPDATE index_meta SET value='new' WHERE key='git_head_commit'")
                    return plan['counts']

                def _update_locked(self, base_path, db_path, conn, operation=None):
                    raise AssertionError('unexpected fallback')

                _reresolve_qualified_callers = staticmethod(calls.resolve)
                _refresh_call_resolution_stats = staticmethod(calls.stats)

            bsl = SimpleNamespace(BUILDER_VERSION=19, IndexBuilder=Index, get_index_db_path=lambda _:path,
                                  _GitDirtyResult=set, remove_snapshot=lambda _:None, _BuildLock=Lock,
                                  _collect_metadata_tables=calls.read, _insert_metadata_tables_selective=calls.write)
            original = Lock.acquire
            result = rlm_delta.update(bsl, plan)
            self.assertIs(Lock.acquire, original)
            details = result['delta']
            seconds = details['seconds']
            self.assertTrue({'lock','commit','sqlite','call_stats','other'} <= seconds.keys())
            self.assertGreaterEqual(details['worker_seconds'], 0)
            self.assertEqual(calls.resolve.call_count, int(expected_scan))
            self.assertEqual(details['callers'], 'rlm' if expected_scan else 'unchanged_exports')
            calls.stats.assert_called_once_with(db)
            metadata = mixed or version != '1.53.0'
            calls.update.assert_called_once_with(paths, metadata)
            self.assertEqual(calls.read.call_count, int(metadata))
            self.assertEqual('metadata_sql' in seconds, metadata)
            self.assertEqual('metadata' in seconds, metadata)
            self.assertEqual('callers' in seconds, expected_scan)

    def test_only_equal_exports_skip_incoming_resolution(self):
        self.run_delta()
        self.run_delta("UPDATE methods SET name='Изменено' WHERE is_export=0")
        self.run_delta("UPDATE methods SET name='ВЫЗОВ' WHERE is_export=1")
        for change in ["UPDATE methods SET is_export=0", "UPDATE methods SET is_export=1",
                       "UPDATE methods SET name='Новое' WHERE is_export=1",
                       "INSERT INTO methods VALUES(1,'ВЫЗОВ',1)",
                       "INSERT INTO modules VALUES(2,'other','ПРИМЕР','CommonModules','Module')",
                       "UPDATE modules SET rel_path='other'", "DELETE FROM modules"]:
            with self.subTest(change=change):
                self.run_delta(change, expected_scan=True)
        self.run_delta(managers={('Documents','a')}, expected_scan=True)
        self.run_delta(version='1.54.0', expected_scan=True)
        self.run_delta(migrated='0', expected_scan=True)
        self.run_delta(mixed=True, expected_scan=True)


class OverrideScanTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(root='main', previous_tree='a', tree='b', release='1.53.0',
                         extensions={'one':'first', 'two':'second'})

    def scan(self, *, complete=True):
        from crs_tools.workspace import rlm_delta
        def original(path, diagnostics, *, main_root):
            self.assertEqual(main_root, 'main')
            diagnostics['complete'] = complete
            return [dict(target_method='Обработка')] if path == 'one' else []
        detector = mock.Mock()
        detector.find_extension_overrides = original
        report = dict(scans={}, stats=dict(scanned=0, reused=0))
        with rlm_delta.reuse_scans(detector, self.plan, report):
            for path in self.plan['extensions']:
                detector.find_extension_overrides(path, main_root='main')
        self.assertIs(detector.find_extension_overrides, original)
        self.plan.update(previous_scans=report['scans'], previous_tree=self.plan['tree'])
        return report

    def test_unmodified_extensions_including_empty_results_reused_across_deltas(self):
        self.assertEqual(self.scan()['stats'], dict(scanned=2, reused=0))
        for tree in ('c', 'd'):
            self.plan['tree'] = tree
            self.assertEqual(self.scan()['stats'], dict(scanned=0, reused=2))
        self.plan['extensions']['two'] = 'updated'
        self.assertEqual(self.scan()['stats'], dict(scanned=1, reused=1))

    def test_cache_identity_and_damage_invalidate_declarations(self):
        self.scan()
        self.plan['previous_scans']['one']['rows'][0]['target_method'] = 'changed'
        self.assertEqual(self.scan()['stats'], dict(scanned=1, reused=1))
        for field in ('previous_tree', 'release'):
            self.plan[field] = 'other'
            self.assertEqual(self.scan()['stats'], dict(scanned=2, reused=0))

    def test_incomplete_scan_cannot_be_reused(self):
        self.assertFalse(self.scan(complete=False)['scans'])
        self.assertEqual(self.scan()['stats']['scanned'], 2)

    def test_replace_only_complete_overrides_and_rollback_on_error(self):
        from crs_tools.workspace import rlm_delta
        bsl = mock.Mock(_EXTENSION_OVERRIDES_INSERT='INSERT INTO extension_overrides VALUES (?)')
        bsl._collect_extension_overrides.return_value = [(2,)]
        self.plan['commit'] = 'c'*40
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript('CREATE TABLE extension_overrides(id INTEGER PRIMARY KEY);'
                             'INSERT INTO extension_overrides VALUES (1);'
                             'CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT);')
            def replace(scans):
                with db:
                    rlm_delta._refresh_overrides(bsl, db, self.plan, dict(scans=scans))
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                replace({'one':{}})
            self.assertEqual(db.execute('SELECT * FROM extension_overrides').fetchall(), [(1,)])
            bsl._collect_extension_overrides.return_value = [(2,), (2,)]
            with self.assertRaises(sqlite3.IntegrityError):
                replace({'one':{}, 'two':{}})
            self.assertEqual(db.execute('SELECT * FROM extension_overrides').fetchall(), [(1,)])
            bsl._collect_extension_overrides.return_value = [(2,)]
            replace({'one':{}, 'two':{}})
            self.assertEqual(db.execute('SELECT * FROM extension_overrides').fetchall(), [(2,)])
            self.assertEqual(dict(db.execute('SELECT * FROM index_meta'))['extension_overrides_count'], '1')
            self.plan['extensions'] = {}
            replace({})
            self.assertEqual(db.execute('SELECT * FROM extension_overrides').fetchall(), [])
            self.assertEqual(dict(db.execute('SELECT * FROM index_meta'))['has_extension_overrides'], '0')

    def test_mixed_override_refresh_requires_all_scans_and_keeps_git_proof(self):
        from crs_tools.workspace import rlm_delta
        self.plan.update(paths=['Picture.png'], commit='new')
        bsl = mock.Mock(_EXTENSION_OVERRIDES_INSERT='INSERT INTO extension_overrides VALUES (?)')
        report = dict(scans={}, stats=dict(scanned=0, reused=0))
        def collect(root, conn):
            report['stats']['scanned'] += 2
            report['scans'].update(one={}, two={})
            return []
        bsl._collect_extension_overrides.side_effect = collect
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript('CREATE TABLE extension_overrides(id INTEGER PRIMARY KEY);'
                             'INSERT INTO extension_overrides VALUES (1);'
                             'CREATE TABLE index_meta(key TEXT PRIMARY KEY, value TEXT);'
                             "INSERT INTO index_meta VALUES ('git_head_commit','actual');")
            rlm_delta._refresh_overrides(bsl, db, self.plan, report)
            self.assertEqual(db.execute('SELECT * FROM extension_overrides').fetchall(), [])
            meta = dict(db.execute('SELECT * FROM index_meta'))
            self.assertEqual((meta['git_head_commit'], meta['extension_overrides_count']), ('actual', '0'))
            rlm_delta._refresh_overrides(bsl, db, self.plan, report)
            for key in ('one', 'two'):
                del report['scans'][key]
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    rlm_delta._refresh_overrides(bsl, db, self.plan, report)
            bsl._collect_extension_overrides.assert_called_once()

    def test_restore_scanner_on_failure(self):
        from crs_tools.workspace import rlm_delta
        detector = mock.Mock()
        original = detector.find_extension_overrides
        with self.assertRaises(RuntimeError):
            with rlm_delta.reuse_scans(detector, self.plan, dict(stats={})):
                raise RuntimeError
        self.assertIs(detector.find_extension_overrides, original)


class IndexerVersionTests(unittest.TestCase):
    def test_version_is_numeric_and_belongs_to_configured_indexer(self):
        for line, expected in [('rlm-bsl-index 1.52.99', None), ('rlm-bsl-index 1.53.0rc1', None),
                               ('ibcmd-rs 2.0.0', None), ('unknown', None),
                               ('rlm-bsl-index 1.53.0', (1, 53, 0)), ('rlm-bsl-index 1.100.0', (1, 100, 0))]:
            result = rlm.subprocess.CompletedProcess([], 0, stdout=line.encode())
            with self.subTest(line=line), mock.patch.object(rlm.subprocess, 'run', return_value=result):
                if expected:
                    self.assertEqual(rlm.tool_version.require('indexer', 'rlm-bsl-index', rlm.MINIMUM_VERSION),
                                     expected)
                else:
                    with self.assertRaisesRegex(ValueError, '1.53.0'):
                        rlm.tool_version.require('indexer', 'rlm-bsl-index', rlm.MINIMUM_VERSION)

    def test_changed_internal_api_declines_before_opening_database(self):
        from crs_tools.workspace import rlm_delta
        for schema in (19, 20):
            with self.subTest(schema=schema):
                bsl = mock.Mock(BUILDER_VERSION=schema)
                bsl.IndexBuilder._update_git_fast = lambda conn, paths: None
                self.assertFalse(rlm_delta.update(bsl, {}))
                bsl.get_index_db_path.assert_not_called()
