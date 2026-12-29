"""Isolated Git/SQLite retirement at each publication boundary."""
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import patch

import test_native_revision as native
from crs_tools.cache import shared_native
from crs_tools.workspace.environment_resume import Exports
from crs_tools.workspace.git_repository import Git
from crs_tools.workspace.maintenance import checkpoint_retention as retention


class RetirementTests(TestCase):
    def setUp(self):
        fixture = native.HistoryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.store = fixture.store
        self.state = fixture.state
        self.gen = fixture.state['generation']
        self.git = Git(fixture.folder/'xml.git', 'storage/test')
        self.git.initialize()
        self.tree = self.git.tree({'published':b'unchanged'})
        self.head = self.git.execute('commit-tree', self.tree, '-m', 'test').stdout.decode().strip()
        self.git.execute('update-ref', self.git.source_ref, self.head)
        self.current = dict(baseline_id='base', cache_generation=self.gen, git_xml=dict(commit=self.head))
        self.settings = dict(cache_directory=self.store.directory, shared_native_directory=self.store.path.parent)
        self.config = dict(environment='test', git_directory=self.git.directory, checkpoint_claims={})
        self.result = dict(commit=self.head, branch='storage/test')
        self.store.directory.mkdir(exist_ok=True)
        (self.store.directory/'current.json').write_text(json.dumps(dict(generation=self.gen,state_sha256='sum')))

    def save(self, exports, records, *, publish=True):
        ref = exports.prefix + 'c'*64 + '-' + exports.identity
        binding = dict(environment='test', baseline='base', ref=ref)
        with self.store.history_reader(self.state, checkpoints=True) as reader:
            link = reader.save_point(binding, dict(generation=self.gen), records)
        if publish:
            self.git.execute('update-ref',ref,self.tree)
            exports._claim(ref,self.tree,dict(native=link))
        return ref, link, binding

    def complete(self, finish=lambda *_:None):
        with patch('crs_tools.cache.baseline_state.header', return_value=self.current):
            return retention.complete(self.config,self.settings,self.result,self.current,finish)

    def plan(self):
        return retention.pending(self.git,'test',self.head,self.current,'sum')

    def test_only_used_attempt_shared_blocks_and_unpublished_gap(self):
        first = Exports(self.git,self.config,None)
        earlier = self.save(first,{'old':b'one','shared':b'two'})
        current = Exports(self.git,self.config,None)
        self.assertIn(earlier[0],current.refs)
        self.assertFalse(current.claims)
        mine = self.save(current,{'private':b'three','repeat':b'three','shared':b'two','other':b'four'})
        gap = self.save(Exports(self.git,self.config,None),{'gap':b'gap'},publish=False)
        self.config['checkpoint_claims'] = current.claims
        with shared_native.database(self.store.path,write=True) as db:
            db.execute("INSERT INTO snapshots SELECT 'other',generation,state,proof FROM snapshots WHERE env=?",
                       (self.store.env,))
            db.execute("INSERT INTO records SELECT 'other','keep',blob,x'00',x'00' FROM history_parts "
                       "WHERE point=? AND name='other'",(mine[1]['id'],))
            for table, index in [('records','record_users'),('history_parts','history_users')]:
                trace = db.execute('EXPLAIN QUERY PLAN SELECT 1 FROM '+table+' WHERE blob=?',(1,)).fetchall()
                self.assertIn(index,str(trace))
        removed = self.complete()
        self.assertEqual((removed['points'],removed['blobs'],removed['logical_bytes']),(1,1,5))
        self.assertEqual(Exports(self.git,self.config,None).refs,{earlier[0]:self.tree})
        with self.store.history_reader(self.state) as read:
            self.assertIsNone(read.load_point(*mine[1:]))
            self.assertEqual(read.load_point(*earlier[1:])[1]['shared'],b'two')
            self.assertEqual(read.load_point(*gap[1:])[1]['gap'],b'gap')
        with shared_native.database(self.store.path) as db:
            self.assertEqual(db.execute("SELECT data FROM records JOIN chunks USING(blob) WHERE env='other'").fetchone(),(b'four',))
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.git.execute('show',self.head+':published').stdout,b'unchanged')

    def test_untrusted_basis_cannot_release_git_or_sqlite(self):
        attempt = Exports(self.git,self.config,None)
        ref,link,binding = self.save(attempt,{'x':b'keep'})
        self.config['checkpoint_claims'] = attempt.claims
        attempt.claims[ref]['native'] = dict(link,sha256='0'*64)
        self.assertEqual(self.complete()['status'],'deferred')
        attempt.claims[ref]['native'] = link
        with patch.dict(self.current, cache_generation='0'*32):
            self.assertEqual(self.complete()['status'],'deferred')
        replacement = self.git.execute('commit-tree',self.tree,'-m','replacement').stdout.decode().strip()
        self.git.execute('update-ref',self.git.source_ref,replacement,self.head)
        self.assertEqual(self.complete()['status'],'deferred')
        self.assertEqual(self.git.head(),replacement)
        self.assertEqual(Exports(self.git,self.config,None).refs,{ref:self.tree})
        self.assertEqual(retention.inspect(self.git,'test')['receipts'],0)
        with self.store.history_reader(self.state) as read:
            self.assertEqual(read.load_point(link,binding)[1]['x'],b'keep')

    def test_receipt_resumes_before_and_after_sqlite_commit(self):
        attempt = Exports(self.git,self.config,None)
        ref, link, binding = self.save(attempt,{'x':b'checkpoint'})
        self.config['checkpoint_claims'] = attempt.claims
        def broken(*args):
            raise OSError('interrupted after Git')
        self.assertEqual(self.complete(broken)['status'],'deferred')
        plan = self.plan()
        self.assertEqual(len(plan[0]),1)
        self.assertNotIn(ref,Exports(self.git,self.config,None).refs)
        def run(**kwargs):
            return retention.collect(self.settings,self.git,self.head,self.current,plan,**kwargs)
        preview = run(dry_run=True)
        self.assertEqual(preview['logical_bytes'],10)
        with self.assertRaisesRegex(ValueError,'cleanup_plan_changed'):
            run(expected=dict(preview,blobs=0))
        self.assertEqual(run(dry_run=True),preview)
        self.git.execute('update-ref',ref,self.head)
        with self.assertRaises(ValueError):
            run()
        self.git.execute('update-ref','-d',ref,self.head)
        with self.assertRaisesRegex(ValueError,'basis_changed'):
            retention.pending(self.git,'test',self.head,dict(self.current,cache_generation='other'),'sum')
        with self.assertRaisesRegex(ValueError,'basis_changed'):
            retention.pending(self.git,'test','a'*40,self.current,'sum')
        with self.store.history_reader(self.state) as read:
            self.assertEqual(read.load_point(link,binding)[1]['x'],b'checkpoint')
        prepare = retention._prepared
        @contextmanager
        def crash(*args):
            with prepare(*args):
                yield
                raise RuntimeError('interrupted after SQLite')
        with patch.object(retention,'_prepared',crash), self.assertRaisesRegex(RuntimeError,'SQLite'):
            run()
        self.assertEqual(self.plan(),plan)
        self.assertEqual(run()['blobs'],0)
        self.assertFalse(self.plan()[0])
        self.assertEqual(self.git.head(),self.head)
