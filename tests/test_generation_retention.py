"""Retire only local indexes of a completely published workspace."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from crs_tools.workspace import sync as agent_sync
from crs_tools.workspace.maintenance import generation_retention as retention
from crs_tools.cache import baseline_state as baseline
from crs_tools.cache import repository_cache as native
from crs_tools.storage import workspace_index as index


class GenerationRetentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = native.Cache(self.root)
        self.config = dict(cache_directory=self.root, shared_native_directory=self.root/'shared',
                           environment_sync={'source_directory': self.root/'src'})
        self.old = 'a'*32
        self.new = 'b'*32
        self.bid = 'c'*32
        self.head = 'e'*40
        self.meta = dict(schema=1, repository_id='repo', platform='8.5', root_id='root',
                         repository_version='v2', cf_sha256=None)
        self.old_state = dict(self.meta, generation=self.old, objects={'shared':1,'old':2},
                              entries={'stream': 'v1'}, repository_version='v1')
        self.active = dict(self.meta, generation=self.new, objects={'shared':1}, entries={'stream':'v2'})
        for row in (self.old_state,self.active):
            self.path(row['generation']).parent.mkdir(parents=True)
            self.cache.publish_index(row)
        self.manifest = dict(self.meta, baseline_id=self.bid, cache_generation=self.new,
                             git_xml={'commit':self.head}, workspace_layout='git')
        self.pointer = baseline.git_pointer(self.manifest)
        baseline.activate(self.cache,self.pointer)
        self.layers = dict(cache=dict(status='ready', generation=self.new),
                           xml=dict(status='ready',baseline_id=self.bid),
                           sources=dict(status='ready'),rlm=dict(status='ready'))
        self.git = Mock()
        self.git.head.return_value = self.head
        self.git.execute.return_value.stdout = b''
        for module, name, result in [(retention.agent_environment, 'local_snapshot',(self.git,self.head,{})),
                                     (retention.workspace_layers, 'local_layers', self.layers)]:
            p = patch.object(module, name, return_value=result)
            p.start()
            self.addCleanup(p.stop)

    def path(self, key):
        return self.root/'generations'/key/index.NATIVE

    def finish(self, ready=True):
        result = {}
        agent_sync.finish_workspace(self.config, result, self.bid, ready)
        return result['generation_cleanup']

    def test_manual_cleanup_rechecks_the_exact_candidates(self):
        from crs_tools.workspace.maintenance import storage as agent_storage
        env = dict(self.config['environment_sync'],config_path=self.root/'crs.config.json',
                   environment='demo', components={'src/cf':'demo'},
                   document={'repositories':{'demo':dict(cache_directory=str(self.root),
                                                          shared_native_directory='shared')}})
        def run(**params):
            return agent_storage.run(env,'workspace.cleanup',params)
        plan = run(dry_run=True)
        self.assertEqual(plan['candidates'],[self.old])
        extra = 'd'*32
        self.path(extra).parent.mkdir()
        index.store(self.path(extra), dict(self.old_state, generation=extra))
        with self.assertRaisesRegex(agent_storage.StorageError,'cleanup_plan_changed'):
            run(dry_run=False,plan_sha256=plan['plan_sha256'])
        self.assertTrue(self.path(self.old).exists())
        self.assertTrue(self.path(extra).exists())
        plan = run(dry_run=True)
        out = run(dry_run=False,plan_sha256=plan['plan_sha256'])
        self.assertEqual(out['removed'],2)
        self.assertTrue(self.path(self.new).exists())
        self.assertEqual(run(dry_run=True)['status'],'unchanged')

    def test_manual_cleanup_of_receipt_without_obsolete_generations(self):
        from crs_tools.workspace.git_repository import Git
        from crs_tools.cache import shared_native
        from crs_tools.workspace.maintenance import storage, checkpoint_retention as points
        self.assertEqual(self.finish()['removed'], 1)
        git = Git(self.root/'xml.git', 'storage/demo')
        git.initialize()
        tree = git.tree({'a':b'a'})
        head = git.execute('commit-tree', tree, '-m', 'test').stdout.decode().strip()
        git.execute('update-ref', git.source_ref, head)
        env = dict(self.config['environment_sync'], config_path=self.root/'crs.config.json',
                   git_directory=git.directory, environment='demo', components={'src/cf':'demo'},
                   document={'repositories':{'demo':dict(cache_directory=str(self.root),
                                                          shared_native_directory='shared')}})
        self.manifest['git_xml']['commit'] = head
        baseline.activate(self.cache, baseline.git_pointer(self.manifest))
        store = shared_native.SharedCache(self.root, self.root/'shared')
        ref = points._prefix('demo','sync') + 'c'*64 + '-' + 'd'*32
        binding = dict(environment='demo',baseline=self.bid,ref=ref)
        with shared_native.database(store.path, write=True) as db:
            db.execute("INSERT INTO snapshots VALUES(?,?,x'00',x'00')",(store.env,self.new))
        with shared_native.database(store.path, checkpoints=True) as db:
            db.commit()
            reader = shared_native._HistoryReader(db, store.env, dict(self.active,objects={}), None,
                                                  lambda *a, **k:None, store.path)
            link = reader.save_point(binding, {}, {'name':b'unique'})
        git.execute('update-ref',ref,tree)
        claims = {ref:dict(oid=tree, native=link)}
        points._seal(git,head,'demo',claims,dict(points._basis('demo',head,self.manifest,
                        self.cache.index_checksum(self.new)),claims=claims))
        with patch.object(retention.agent_environment, 'local_snapshot',return_value=(git,head,{})):
            preview = storage.run(env,'workspace.cleanup',dict(dry_run=True))
            self.assertEqual(preview['checkpoint_cleanup']['logical_bytes'], 6)
            self.assertEqual(points.inspect(git,'demo')['receipts'],1)
            with self.assertRaisesRegex(storage.StorageError,'cleanup_plan_changed'):
                storage.run(env,'workspace.cleanup',dict(dry_run=False,plan_sha256='0'*64))
            out = storage.run(env,'workspace.cleanup',dict(dry_run=False,plan_sha256=preview['plan_sha256']))
            self.assertEqual(out['status'],'removed')
            self.assertEqual(out['checkpoint_cleanup'],preview['checkpoint_cleanup'])
            self.assertEqual(out['bytes_removed'],0)
            self.assertEqual(points.inspect(git,'demo')['receipts'],0)
            self.assertEqual(storage.run(env,'workspace.cleanup',dict(dry_run=True))['status'],'unchanged')

    def test_complete_indexes_follow_their_generations(self):
        for state, bid in [(self.old_state, 'd'*32), (self.active, self.bid)]:
            gen = state['generation']
            data = dict(self.meta, kind='complete-types', repository_version=state['repository_version'],
                        cache_generation=gen, cache_index_sha256=native.digest(self.path(gen).read_bytes()),
                        type_owners={'type':['shared']})
            index.write_coverage(self.root/'baselines'/bid, data, inline=True)
        self.assertEqual(self.finish()['released_snapshots'], 2)
        with index._database(self.root) as db:
            self.assertEqual(set(db.execute('SELECT id FROM snapshots')),
                             {('generations/'+self.new,), ('baselines/'+self.bid,)})

    def test_release_index_and_coverage_preserves_shared_blocks_and_next_refresh(self):
        for gen, bid in [(self.old,'d'*32),(self.new,self.bid)]:
            data = dict(self.meta,cache_generation=gen,files={'one':1},
                        cache_index_sha256=native.digest(self.path(gen).read_bytes()))
            del data['platform']
            index.write_coverage(self.root/'baselines'/bid, data, inline=True)
        old = self.path(self.old)
        size = old.stat().st_size
        before = self.path(self.new).read_bytes()
        preview = retention.finish(self.config,self.bid,dry_run=True)
        self.assertEqual(preview['bytes_planned'],size)
        self.assertTrue(old.exists())
        self.assertEqual(self.finish(),dict(status='removed',removed=1,bytes_removed=size,released_snapshots=2))
        self.assertFalse(old.parent.exists())
        self.assertEqual(self.path(self.new).read_bytes(),before)
        self.assertEqual(self.cache.load_index(),self.active)
        self.assertEqual(self.finish()['status'],'unchanged')
        with index._database(self.root) as db:
            self.assertEqual(set(db.execute('SELECT id FROM snapshots')),
                             {('generations/'+self.new,),('baselines/'+self.bid,)})
            self.assertFalse(db.execute('SELECT id FROM blocks EXCEPT SELECT block FROM parts').fetchall())
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(),('ok',))
        self.path('f'*32).parent.mkdir()
        self.cache.publish_index(dict(self.active, generation='f'*32))
        self.assertEqual(self.finish()['status'],'deferred')
        self.assertTrue(self.path(self.new).exists())

    def test_receipt_protects_source_even_when_published_and_failed_recovery_is_possible(self):
        token = '6'*32
        folder = self.root/'pending'/token
        folder.mkdir(parents=True)
        receipt = dict(schema=1, receipt_id=token, baseline_id='7'*32, source_version='v1',
                       repository_id='repo', platform='8.5', root_id='root')
        for raw in ('{', json.dumps(dict(receipt, repository_id='foreign')), json.dumps(receipt)):
            (folder/'receipt.json').write_text(raw)
            for dry in (True, False):
                report = retention.finish(self.config, self.bid, dry_run=dry)
                self.assertEqual(report['status'], 'deferred', report)
                self.assertTrue(self.path(self.old).is_file())
                self.assertEqual((folder/'receipt.json').read_text(), raw)
        self.assertEqual(report['reason'], 'pending_receipt')
        (folder/'receipt.json').write_text(json.dumps(dict(receipt, source_version='v2')))
        self.assertEqual(self.finish()['removed'], 1)
        self.assertTrue(self.path(self.new).is_file())

    def test_damaged_last_candidate_blocks_entire_batch(self):
        extra = 'f'*32
        self.path(extra).parent.mkdir()
        index.store(self.path(extra), dict(self.old_state, generation=extra))
        data = dict(self.meta, cache_generation=extra, files={}, cache_index_sha256='0'*64)
        index.write_coverage(self.root/'baselines'/('d'*32), data, inline=True)
        for dry in (True, False):
            with patch.object(retention, '_candidates', return_value=[self.path(self.old), self.path(extra)]):
                report = retention.finish(self.config, self.bid, dry_run=dry)
            self.assertEqual(report['reason'], 'unexpected_coverage_binding')
            self.assertTrue(self.path(self.old).exists() and self.path(extra).exists())

    def test_batch_rollback_recovers_all_renamed_indexes(self):
        extra = 'f'*32
        self.path(extra).parent.mkdir()
        index.store(self.path(extra), dict(self.old_state, generation=extra))
        with patch.object(index, '_release', side_effect=ValueError('failed')):
            self.assertEqual(self.finish()['status'], 'deferred')
        with index._database(self.root) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM snapshots').fetchone()[0], 3)
        preview = retention.finish(self.config, self.bid, dry_run=True)
        self.assertEqual(preview['snapshots_planned'], 2)
        self.assertEqual(self.finish()['released_snapshots'], 2)
        self.assertEqual(self.cache.load_index(), self.active)

    def test_preview_counts_only_last_references_and_never_takes_write_lock(self):
        extra = 'e'*32
        self.path(extra).parent.mkdir()
        index.store(self.path(extra), dict(self.old_state, generation=extra))
        def totals():
            with index._database(self.root) as db:
                return db.execute('SELECT count(*),sum(length(payload)) FROM blocks').fetchone()
        def contents():
            return {file: file.read_bytes() for file in self.root.rglob('*') if file.is_file()}
        before = totals()
        files = contents()
        with patch.object(native.Cache, 'locked', side_effect=AssertionError):
            preview = retention.finish(self.config, self.bid, dry_run=True)
        self.assertEqual(preview['candidates'], [self.old, extra])
        self.assertEqual(preview['snapshots_planned'], 2)
        self.assertEqual(contents(), files)
        self.assertEqual(self.finish()['removed'], 2)
        after = totals()
        self.assertGreater(after[0], 0)
        self.assertGreater(before[0], after[0])
        self.assertEqual(preview['blocks_planned'], before[0] - after[0])
        self.assertEqual(preview['sqlite_payload_bytes'], before[1] - after[1])

    def test_preview_refuses_competing_writer_and_changed_branch(self):
        lock = self.root/'write.lock'
        lock.write_bytes(b'owner')
        self.assertEqual(retention.finish(self.config, self.bid, dry_run=True)['status'], 'deferred')
        self.assertEqual(lock.read_bytes(), b'owner')
        lock.unlink()
        self.git.head.side_effect = [self.head, '9'*40]
        result = retention.finish(self.config, self.bid, dry_run=True)
        self.assertEqual(result['status'], 'deferred')
        self.assertNotIn('bytes_planned', result)
        self.assertTrue(self.path(self.old).exists())

    def test_status_opt_in_does_not_read_server_or_change_local_readiness(self):
        from crs_tools.agent import cli as agent_cli
        from crs_tools.workspace import workspace_status as status
        env = dict(self.config['environment_sync'], config_path=self.root/'crs.config.json',
                   git_directory=self.root/'xml.git', environment='lab',
                   components={'src/cf':'lab'}, tasks_directory=self.root/'tasks',
                   task_branch_prefix='task/', document=dict(repositories={'lab':self.config}))
        with patch.object(status, '_tasks', return_value={}), patch.object(status, '_components', return_value=[]):
            before = status.status(env, {}, self.fail)
            self.assertNotIn('generation_cleanup', before)
            after = status.status(env, {'preview_cleanup':True}, self.fail)
            self.assertEqual(after.pop('generation_cleanup')['status'], 'preview')
            self.assertEqual(before, after)
        with self.assertRaisesRegex(agent_cli.CLIError, 'preview_cleanup'):
            agent_cli.validate(dict(schema=1, action='workspace.status', profile='lab', params={'preview_cleanup':1}))

    def test_legacy_and_protected_entries(self):
        legacy = self.path('1'*32)
        legacy.parent.mkdir()
        legacy.write_text(json.dumps(dict(self.old_state,generation=legacy.parent.name)))
        cf = self.path(self.old).with_name('base.cf')
        cf.write_bytes(b'keep')
        self.assertEqual(self.finish()['removed'],1)
        self.assertFalse(legacy.exists())
        self.assertTrue(self.path(self.old).is_file())
        cf.rename(cf.with_name('notes.txt'))
        self.assertEqual(self.finish()['removed'],0)
        self.assertTrue(self.path(self.old).is_file())

    def test_optional_analysis_and_incomplete_layers(self):
        old = self.path(self.old)
        for key in tuple(self.layers):
            layer = self.layers.pop(key)
            self.assertEqual(self.finish()['status'], 'deferred')
            self.layers[key] = layer
        for state in ('pending', 'invalid', 'missing', 'stale', 'locked'):
            with self.subTest(state=state):
                self.layers['rlm']['status'] = state
                self.assertEqual(retention.finish(self.config, self.bid, dry_run=True)['status'], 'deferred')
                self.assertEqual(self.finish()['status'], 'deferred')
                self.assertTrue(old.exists())
        self.layers['rlm']['status'] = 'not_configured'
        self.assertEqual(retention.finish(self.config, self.bid, dry_run=True)['candidates'], [self.old])
        self.assertEqual(self.finish()['removed'], 1)
        self.assertFalse(old.exists())
        self.assertEqual(self.cache.load_index(), self.active)

    def test_no_collection_on_failed_or_superseded_publication(self):
        self.assertEqual(self.finish(False)['status'],'deferred')
        for layer in self.layers.values():
            layer['status']='pending'
            self.assertEqual(self.finish()['status'],'deferred')
            layer['status']='ready'
        self.git.head.return_value='0'*40
        self.assertEqual(self.finish()['status'],'deferred')
        self.git.head.return_value=self.head
        baseline.activate(self.cache,dict(self.pointer,pending_cf=[self.pointer]))
        self.assertEqual(self.finish()['status'],'deferred')
        self.assertTrue(self.path(self.old).is_file())

    def test_reject_foreign_generation_and_linked_index(self):
        other = self.path('1'*32)
        other.parent.mkdir()
        other.write_text(json.dumps(dict(self.old_state,generation=other.parent.name,repository_id='other')))
        self.assertEqual(self.finish()['status'],'deferred')
        other.unlink()
        os.link(self.path(self.new), other)
        self.assertEqual(self.finish()['status'],'deferred')
        self.assertTrue(self.path(self.old).is_file())
        self.assertTrue(other.is_file())

    def test_physical_snapshots_and_file_mode_unchanged(self):
        (self.root/'baselines').mkdir()
        self.assertEqual(self.finish()['status'],'deferred')
        (self.root/'baselines').rmdir()
        self.config.pop('shared_native_directory')
        report = {}
        agent_sync.finish_workspace(self.config, report, self.bid, True)
        self.assertNotIn('generation_cleanup',report)
        self.assertTrue(self.path(self.old).is_file())

    def test_pending_initial_export_prevents_retirement(self):
        checkpoint = self.root/'initial-xml'
        checkpoint.mkdir()
        self.assertEqual(self.finish()['reason'], 'initial_export_pending')
        self.assertTrue(self.path(self.old).exists())
        checkpoint.rmdir()
        self.assertEqual(self.finish()['removed'], 1)

    def test_retire_only_old_accelerators(self):
        index.remember_sources(self.root, self.old, {'old':b'x'}, [('old', ['data'])])
        index.remember_descriptions(self.root, self.new, [('new', ['active'])])
        self.assertEqual(self.finish()['removed'], 1)
        self.assertEqual(index.descriptions(self.root,self.new,['new']), {'new':['active']})
        self.assertEqual(index.preparation_sources(self.root,self.old,['old']), {})

    def test_broken_current_and_changed_candidate_block_cleanup(self):
        path = self.path(self.new)
        prior = path.read_bytes()
        path.write_bytes(b'{}')
        self.assertEqual(self.finish()['status'],'deferred')
        path.write_bytes(prior)
        original = retention._inspect
        def mutate(candidate, current):
            proof = original(candidate,current)
            candidate.write_bytes(b'changed')
            return proof
        with patch.object(retention, '_inspect', mutate):
            self.assertEqual(self.finish()['status'],'deferred')
        self.assertEqual(self.path(self.old).read_bytes(),b'changed')

    def test_retry_after_database_rollback(self):
        with patch.object(index, '_release', side_effect=ValueError('failed')):
            self.assertEqual(self.finish()['status'],'deferred')
        self.assertEqual(self.finish()['released_snapshots'],1)
        self.assertEqual(self.cache.load_index(),self.active)

    def test_different_coverage_checksum_keeps_both_snapshots(self):
        bid = 'd'*32
        data = dict(self.meta,cache_generation=self.old,files={},cache_index_sha256='0'*64)
        index.write_coverage(self.root/'baselines'/bid,data,inline=True)
        self.assertEqual(retention.finish(self.config,self.bid,dry_run=True)['reason'],'unexpected_coverage_binding')
        self.assertEqual(self.finish()['reason'],'unexpected_coverage_binding')
        self.assertTrue(self.path(self.old).is_file())
        with index._database(self.root) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM snapshots').fetchone(),(3,))
        self.assertEqual(self.cache.load_index(),self.active)

    def test_prior_cleanup_must_finish_and_pinned_baseline_must_match(self):
        self.config['auto_remove_previous_cf'] = True
        with patch('crs_tools.cache.cf_retention.finish',return_value=dict(status='deferred')):
            self.assertEqual(self.finish()['status'],'deferred')
        self.assertEqual(retention.finish(self.config,'0'*32)['status'],'deferred')
        self.assertTrue(self.path(self.old).is_file())

    def test_retry_after_database_commit_before_unlink(self):
        unlink = Path.unlink
        def fail_retiring(path, *args, **kwargs):
            if path.name.startswith('.retiring-'):
                raise PermissionError()
            return unlink(path,*args,**kwargs)
        with patch.object(Path,'unlink',fail_retiring):
            self.assertEqual(self.finish()['status'],'deferred')
        self.assertEqual(self.cache.load_index(),self.active)
        self.assertEqual(self.finish()['removed'],1)
        self.assertFalse(self.path(self.old).parent.exists())
        self.assertEqual(self.finish()['removed'],0)
