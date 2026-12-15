"""Local-only RLM publication and retry tests."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import agent_cli
import configuration_export
import partial_snapshot
import repository_baseline
import repository_cache
import rlm_workspace as rlm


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
        with mock.patch.object(agent_cli, 'backend', return_value=self.result.copy()):
            return agent_cli.run_configured(dict(action='workspace.init', params=dict(directory=str(self.base/'work'))), self.cfg)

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
            with self.assertRaises(ValueError):
                agent_cli.run_configured(dict(action='workspace.init', params=dict(directory=str(self.base/'work'))), self.cfg)
        del self.cfg['rlm']
        self.assertNotIn('rlm', self.invoke())
        self.assertFalse(self.root.exists())

    def test_rebind_index_on_extension_only_publication(self):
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
            repo['rlm']['compact'] = 1
            with self.assertRaises(agent_cli.CLIError):
                config()

    def test_complete_export_and_incomplete_database_retry(self):
        self.publish(complete=True)
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')
        db = sqlite3.connect(self.db)
        db.execute('DELETE FROM modules')
        db.commit()
        db.close()
        self.assertEqual(self.invoke()['rlm']['operation'], 'build')

    def test_mcp_waits_for_configured_indexer_only_on_init(self):
        from agent_mcp import CLIRunner
        path = self.base/'config.json'
        path.write_text(json.dumps(dict(repositories={'ka':self.cfg})))
        runner = CLIRunner(path, self.base, timeout=100)
        self.assertEqual(runner._time_budget(dict(action='workspace.init', profile='ka')), 130)
        self.assertEqual(runner._time_budget(dict(action='workspace.init', profile='other')), 100)
        self.assertEqual(runner._time_budget(dict(action='connect', profile='ka')), 100)
