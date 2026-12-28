"""Cross-process status of local fixtures, without a Git checkout or live endpoints."""
from contextlib import closing, contextmanager
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

from crs_tools.agent import mcp
from crs_tools.repository import file_exchange
from crs_tools.workspace import sync_report, timing, workspace_status


class ProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.git = self.root/'offline.git'
        self.git.mkdir()
        self.config = dict(git_directory=self.git, environment='test', components={'src/cf':'main'})
        self.params = dict(dry_run=False)
        self.path = sync_report._path(self.config).with_suffix('.sqlite3')
        self.row = dict(path='src/cf', profile='main', previous_number=7, number=10, action='refresh',
                        repository_version='SECRET_UUID', revisions=[dict(comment='SECRET_AUTHOR')])

    def status(self, config=None):
        with patch.object(workspace_status.agent_environment,'local_snapshot',side_effect=AssertionError):
            return workspace_status.status(config or self.config, dict(last_sync_only=True), None)

    def test_history_selection_and_call_counts_on_success_and_failure(self):
        def run(config, params, **kwargs):
            with timing.reserve(8, {'owner'}, {'owner.0'}, 'unproven_form_projection'):
                timing.history_call('rows_dir')
                if params.get('interrupt'):
                    raise ValueError('Historical rows differ from verified form edits')
            return dict(sync=dict(ready=True))

        result = sync_report.track(run, self.config, self.params, init_request={})
        routes = result['sync']['history_projection']
        self.assertEqual(routes['recent'][0]['number'], 8)
        self.assertEqual(routes['calls'], {'rows_dir':1})
        self.assertNotIn('history_projection', sync_report.last(self.config))
        with self.assertRaises(ValueError) as err:
            sync_report.track(run, self.config, dict(self.params, interrupt=True))
        self.assertTrue(err.exception.diagnostic['history_projection']['recent'][0]['failed'])
        self.assertEqual(sync_report.last(self.config)['reason'], 'Historical rows differ from verified form edits')

    def test_another_cli_process_observes_init_without_git_or_credentials(self):
        config = self.root/'config.json'
        config.write_text(json.dumps(dict(schema=1, environments=dict(test=dict(git_directory='offline.git',
            configuration='main',extensions={})), repositories=dict(main=dict(url='tcp://localhost:1542/Test',
            platform='8.3.27.1936')))),encoding='utf-8')
        runner = mcp.CLIRunner(config, self.root, timeout=120)
        def run(*args, **kwargs):
            timing.plan([self.row], 'per_revision')
            timing.prepared(self.row, restored=True)
            with timing.stage('component',dict(self.row, number=9, preceding=dict(number=8))):
                with timing.stage('xml.project'):
                    request = dict(schema=1,action='workspace.status',profile='test',params=dict(last_sync_only=True))
                    result = runner(request)
                    self.assertTrue(result['ok'],result)
                    status = result['result']
                    self.assertIsNone(status['last_sync'])
                    active, = status['sync_progress']
                    self.assertEqual(active['action'],'workspace.init')
                    self.assertEqual(active['status'],'running')
                    self.assertEqual(active['stage'],'xml.project')
                    self.assertEqual(active['targets']['src/cf'],dict(previous_number=7,number=10,
                                     total_versions=3,prepared_versions=1))
                    self.assertEqual(active['component'],'src/cf')
                    self.assertEqual((active['previous_number'],active['number']),(8,9))
                    self.assertEqual((active['prepared_versions'],active['total_versions'],active['restored_versions']),(1,3,1))
                    self.assertGreater(self.status()['sync_progress'][0]['elapsed_seconds'],active['elapsed_seconds'])
                    self.assertNotIn('SECRET',json.dumps(status))
                self.assertEqual(self.status()['sync_progress'][0]['stage'],'component')
            return dict(sync=dict(ready=True))
        result = sync_report.track(run,self.config,self.params,init_request={'params':{}})
        status = self.status()
        self.assertEqual(status['sync_progress'],[])
        self.assertEqual(status['last_sync'],result['sync']['diagnostic'])
        done, = status['sync_history']
        self.assertEqual(done['operation_id'],status['last_sync']['operation_id'])
        self.assertEqual(done['status'],'ready')
        self.assertIn('xml.project',done['stages_seconds'])
        self.assertAlmostEqual(sum(done['stages_seconds'].values()),done['elapsed_seconds'],places=2)
        self.assertNotIn(b'SECRET',self.path.read_bytes())

    def test_completed_rpc_counts_response_bytes_without_trace_or_payload(self):
        response = Mock(status=200)
        response.getheaders.return_value = []
        response.getheader.side_effect = lambda name,default=None:default
        response.read.side_effect = io.BytesIO(b'SECRET').read
        def run(*args):
            with timing.stage('native.refresh',self.row):
                file_exchange.receive_rpc('http://localhost/SECRET','DevDepot_depotInfo',b'SECRET',lambda _:None,timeout=5)
            with timing.stage('native.context'):
                item, = self.status()['sync_progress']
                self.assertEqual((item['received_bytes'],item['temporary_cf_contexts']),(6,1))
            return dict(ready=True)
        with patch.dict(os.environ,CRS_RPC_TRACE=''), patch.object(file_exchange.http.client,'HTTPConnection') as conn:
            conn.return_value.getresponse.return_value = response
            sync_report.track(run,self.config,self.params)
        self.assertEqual(self.status()['sync_history'][0]['received_bytes'],6)
        self.assertNotIn(b'SECRET',self.path.read_bytes())
        self.assertIsNone(file_exchange.received_counter.get())

    def test_load_time_and_live_counter_follow_nested_stages(self):
        @contextmanager
        def resource():
            self.assertEqual(self.status()['sync_progress'][0]['stage'],'platform.load')
            yield 'available'
        def run(*args):
            with timing.stage('baseline',self.row):
                with timing.entering('platform.load', resource()) as item:
                    self.assertEqual(item,'available')
                    file_exchange.received_counter.get()(1024)
                    observed, = self.status()['sync_progress']
                    self.assertEqual((observed['stage'],observed['received_bytes']),('baseline',1024))
            return dict(ready=True)
        from itertools import count
        with patch('crs_tools.workspace.sync_progress.monotonic',side_effect=count()):
            sync_report.track(run,self.config,self.params)

    def test_bindings_survive_secondary_enoent_and_cli_mcp(self):
        from crs_tools.exports.xml_inventory import BindingMismatch
        def run(*args, **kwargs):
            with timing.stage('xml.bindings', self.row):
                try:
                    raise BindingMismatch({'Ext/A.bin', 'Ext/B.bin', 'Ext/C.bin', 'Ext/D.bin',
                                           '../SECRET.xml', 'https://SECRET/file.xml',
                                           'C:/SECRET.xml'}, {'Reports/Example.xml'})
                finally:
                    raise FileNotFoundError(2, 'SECRET')
        with self.assertRaises(FileNotFoundError):
            sync_report.track(run, self.config, self.params, init_request={'params':{}})
        config = self.root/'config.json'
        config.write_text(json.dumps(dict(schema=1, environments=dict(test=dict(git_directory='offline.git',
            configuration='main',extensions={})), repositories=dict(main=dict(url='tcp://localhost:1542/Test',
            platform='8.3.27.1936')))),encoding='utf-8')
        response = mcp.CLIRunner(config, self.root, timeout=120)(
            dict(schema=1,action='workspace.status',profile='test',params=dict(last_sync_only=True)))
        report = response['result']['last_sync']
        self.assertEqual(report['next_action'], 'inspect_xml_bindings')
        self.assertEqual(report['unbound_files'], dict(count=7, paths=['Ext/A.bin','Ext/B.bin','Ext/C.bin']))
        self.assertEqual(report['missing_files'], dict(count=1, paths=['Reports/Example.xml']))
        self.assertNotIn('SECRET', json.dumps(report))
        self.assertNotIn('errno', report)

    def test_writer_and_orphan_platform_child_block_second_writer(self):
        from crs_tools.runtime import operation_lock
        import time
        config = dict(self.config, source_directory=self.root/'src')
        code = """
import os,sys,subprocess,time
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from crs_tools.workspace import sync_report
from crs_tools.runtime import operation_lock
def run(*a):
    root = Path(sys.argv[2])
    (root/'running').touch()
    deadline = time.monotonic() + 30
    while not (root/'release').exists() and time.monotonic() < deadline:
        time.sleep(.05)
    with operation_lock.child_options() as options:
        subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(3)'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    os._exit(17)
sync_report.track(run,dict(git_directory=Path(sys.argv[2]),environment='test',source_directory='src',
                           components={}),dict(dry_run=False))
"""
        def apply():
            return sync_report.track(lambda *a: dict(ready=True), config, self.params)
        with subprocess.Popen([sys.executable,'-I','-B','-c',code,
                str(Path(__file__).resolve().parents[1]/'src'),str(self.git)]) as proc:
            deadline = time.monotonic()+60
            while not (self.git/'running').exists():
                self.assertIsNone(proc.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.05)
            try:
                with patch('crs_tools.workspace.sync_progress._live', return_value='unknown'):
                    with self.assertRaises(operation_lock.Busy) as busy:
                        apply()
                    self.assertEqual(busy.exception.diagnostic['next_action'], 'wait_for_sync')
                    self.assertIsNone(self.status()['last_sync'])
            finally:
                (self.git/'release').touch()
            self.assertEqual(proc.wait(timeout=60),17)
        with self.assertRaises(operation_lock.Busy):
            apply()
        deadline = time.monotonic()+15
        while True:
            try:
                self.assertTrue(apply()['ready'])
                break
            except operation_lock.Busy:
                if time.monotonic() > deadline:
                    raise
                time.sleep(.1)

    def test_exit_without_finally_is_not_running(self):
        code = """
import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from crs_tools.workspace import sync_report,timing
def run(*a):
    with timing.stage('git.publish'):
        os._exit(17)
sync_report.track(run,dict(git_directory=Path(sys.argv[2]),environment='test',components={}),dict(dry_run=False))
"""
        result = subprocess.run([sys.executable,'-I','-B','-c',code,str(Path(__file__).resolve().parents[1]/'src'),
                                 str(self.git)],timeout=120)
        self.assertEqual(result.returncode,17)
        before = self.path.read_bytes()
        status = self.status()
        self.assertEqual(status['sync_progress'],[])
        item, = status['sync_history']
        self.assertEqual((item['status'],item['stage']),('interrupted','git.publish'))
        self.assertIsNone(status['last_sync'])
        self.assertEqual(before,self.path.read_bytes())

    def test_parallel_runs_and_replanning_do_not_mix(self):
        def inner(*args):
            timing.plan([self.row], 'combined')
            with timing.stage('git.publish'):
                items = self.status()['sync_progress']
                self.assertEqual(len({i['operation_id'] for i in items}),2)
                self.assertEqual({i['stage']:i['total_versions'] for i in items},{'git.publish':1,'baseline':3})
                self.assertEqual(self.status(dict(self.config,environment='other'))['sync_progress'],[])
            return dict(ready=True)
        def outer(*args):
            timing.plan([self.row], 'per_revision')
            with timing.stage('baseline'):
                sync_report.track(inner,self.config,self.params)
                timing.prepared(self.row,restored=False)
                self.assertEqual(self.status()['sync_progress'][0]['prepared_versions'],1)
                timing.plan([dict(self.row,number=11)],'per_revision')
                with timing.stage('xml.verify'):
                    current, = self.status()['sync_progress']
                    self.assertEqual((current['attempt'],current['prepared_versions'],current['total_versions']),(2,0,4))
                    raise ValueError('SECRET')
        with self.assertRaises(ValueError):
            sync_report.track(outer,self.config,self.params)
        result = self.status()
        self.assertEqual([r['status'] for r in result['sync_history']],['failed','ready'])
        self.assertEqual(result['sync_history'][0]['stage'],'xml.verify')
        self.assertNotIn('SECRET',json.dumps(result))

    def test_read_only_preview_retention_and_bad_database(self):
        def ok(*args):
            return dict(ready=True)
        sync_report.track(ok,self.config,{})
        self.assertEqual(self.status()['sync_history'],[])
        self.assertEqual(list(self.git.iterdir()),[])
        for _ in range(7):
            sync_report.track(ok,self.config,self.params)
        self.assertEqual(len(self.status()['sync_history']),5)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0],5)
            db.execute('BEGIN EXCLUSIVE')
            self.assertTrue(sync_report.track(ok,self.config,self.params)['ready'])
            self.assertEqual(self.status()['monitoring'],'unavailable')
        self.path.write_bytes(b'bad database')
        result = sync_report.track(ok,self.config,self.params)
        self.assertEqual(self.status()['monitoring'],'unavailable')
        self.assertEqual(self.status()['last_sync'],result['diagnostic'])
