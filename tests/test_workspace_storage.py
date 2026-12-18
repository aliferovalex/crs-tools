"""Offline workspace accounting and maintenance, including the shared database."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from crs_tools.agent import cli as agent_cli
from crs_tools.agent import mcp as agent_mcp
from crs_tools.cache import shared_native
from crs_tools.workspace.maintenance import workspace_compact
from crs_tools.storage import workspace_index
from crs_tools.workspace.maintenance import usage


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root/'cache'
        self.cache.mkdir()
        self.settings = dict(cache_directory=self.cache, shared_native_directory=self.root)
        self.config = self.root/'crs.config.json'
        self.config.write_text(json.dumps(dict(schema=1, repositories={'repo':dict(
            cache_directory='cache', shared_native_directory='shared')},
            environments={'demo':dict(configuration='repo', extensions={}, git_directory='mirror')})))

    def request(self, name, **params):
        return agent_cli.validate(dict(schema=1, action='workspace.'+name, profile='demo', params=params))

    def test_contract(self):
        for name in ('storage','compact','cleanup'):
            tool = agent_mcp.tool_definitions()['crs_workspace_'+name]
            self.assertEqual(tool['annotations']['readOnlyHint'], name=='storage')
            self.assertEqual(tool['annotations']['destructiveHint'], name!='storage')
            self.assertEqual(set(tool['inputSchema']['properties']), agent_cli.ACTIONS['workspace.'+name] | {'profile'})
            if name != 'storage':
                self.assertTrue(self.request(name)['params']['dry_run'])
                for args in [dict(dry_run=False),dict(dry_run=1),dict(plan_sha256='bad')]:
                    with self.assertRaises(agent_cli.CLIError):
                        self.request(name, **args)
        for action,args in [('storage',dict(scope='other')),('compact',dict(database='path')),
                            ('cleanup',dict(path='.'))]:
            with self.assertRaises(agent_cli.CLIError):
                self.request(action,**args)

    def test_usage(self):
        d = self.root/'second'
        d.mkdir()
        p = self.cache/'original'
        p.write_bytes(b'a'*12000)
        os.link(p,d/'link')
        report = usage.measure([('a',self.cache),('b',d)])
        self.assertEqual((report['files'],report['unique_files'],report['logical_bytes']),(2,1,24000))
        self.assertGreater(report['allocated_bytes'],0)
        self.assertEqual(report['allocated_bytes'],report['repeated_bytes'])
        self.assertEqual(report['components'][1]['allocated_bytes'],0)
        self.assertEqual(usage.measure([('one',p)])['allocated_bytes'],report['allocated_bytes'])

    def test_linked_directory_is_not_followed(self):
        target = self.root/'outside'
        target.mkdir()
        (target/'private').write_bytes(b'data')
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target),str(self.cache/'external'))
        else:
            (self.cache/'external').symlink_to(target, target_is_directory=True)
        report = usage.measure([('cache',self.cache)])
        self.assertEqual((report['skipped_links'],report['files']),(1,0))

    def database(self, kind):
        path = workspace_compact.location(self.settings,kind)
        if kind == 'workspace':
            with workspace_index._database(self.cache,write=True) as db:
                db.execute("INSERT INTO blocks(hash,payload) VALUES(?,zeroblob(1048576))",(b'x',))
                db.execute("DELETE FROM blocks")
        else:
            with shared_native.database(path,write=True) as db:
                for i in range(3):
                    db.execute('INSERT INTO snapshots VALUES(?,?,?,?)',(str(i),'gen',b's',b'p'))
                    db.execute('INSERT INTO blobs VALUES(?,?,?)',(i,bytes([i]),1))
                    db.execute('INSERT INTO records VALUES(?,?,?,?,?)',(str(i),'module',i,b'd',b'a'))
                    db.execute('INSERT INTO chunks VALUES(?,?,?)',(i,0,b'x'))
                db.execute("DELETE FROM records WHERE blob=1")
                db.execute("INSERT INTO chunks VALUES(1,1,zeroblob(1048576))")
                db.execute("DELETE FROM blobs WHERE id=1")
        return path

    def test_compact_via_mcp_runner(self):
        path = self.database('workspace')
        runner = agent_mcp.CLIRunner(self.config,self.root)
        before = path.read_bytes()
        response = runner(self.request('compact'))
        self.assertTrue(response['ok'],response)
        plan = response['result']
        self.assertEqual(before,path.read_bytes())
        out = runner(self.request('compact',dry_run=False,plan_sha256=plan['plan_sha256']))['result']
        self.assertEqual(out['status'],'compacted')
        self.assertEqual(out['bytes_released'],len(before)-path.stat().st_size)
        self.assertGreater(out['bytes_released'],0)
        self.assertEqual(runner(self.request('compact'))['result']['status'],'unchanged')
        self.assertFalse((self.cache/'write.lock').exists())

    def test_shared_bindings_preserved(self):
        path = self.database('native')
        def bindings():
            with shared_native.database(path) as db:
                return [list(db.execute('SELECT * FROM '+t)) for t in ('snapshots','records','blobs','chunks')]
        before = bindings()
        plan = workspace_compact.compact(self.settings,'native')
        result = workspace_compact.compact(self.settings,'native',plan['plan_sha256'])
        self.assertEqual(result['after']['free_pages'],0)
        self.assertEqual(before,bindings())

    def test_stale_plan_no_space_and_busy(self):
        path = self.database('workspace')
        compact = workspace_compact.compact
        plan = compact(self.settings,'workspace')['plan_sha256']
        before = path.read_bytes()
        with patch.object(workspace_compact,'_space',return_value=dict(sufficient=False)):
            with self.assertRaisesRegex(ValueError,'insufficient_disk_space'):
                compact(self.settings,'workspace',plan)
        with closing(sqlite3.connect(path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):
                compact(self.settings,'workspace',plan)
            db.rollback()
        self.assertEqual(before,path.read_bytes())
        with workspace_index._database(self.cache,write=True) as db:
            db.execute('INSERT INTO snapshots VALUES(?,?)',('another',b'header'))
        with self.assertRaisesRegex(ValueError,'compact_plan_changed'):
            compact(self.settings,'workspace',plan)

    def test_preview_leaves_no_sqlite_sidecars(self):
        path = self.database('workspace')
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
        before = {p.name:p.read_bytes() for p in self.cache.iterdir()}
        self.assertEqual(workspace_compact.inspect(path, 'workspace')['status'], 'unavailable')
        with self.assertRaisesRegex(ValueError, 'unsupported_journal_mode'):
            workspace_compact.compact(self.settings, 'workspace')
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.cache.iterdir()})

    def test_foreign_or_linked_database(self):
        path = self.cache/workspace_index.DATABASE
        with closing(sqlite3.connect(path)) as db:
            db.execute('pragma user_version=1')
        with self.assertRaisesRegex(ValueError,'unknown_database_schema'):
            workspace_compact.compact(self.settings,'workspace')
        os.link(path,self.root/'second')
        with self.assertRaisesRegex(ValueError,'unsafe'):
            workspace_compact.compact(self.settings,'workspace')
