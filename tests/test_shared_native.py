"""Offline shared-cache regressions over the existing CF and updateInfo fixtures."""
import base64
import unittest
from unittest import mock

import test_repository_cache as fx
import shared_native as shared
import repository_cache as cache
from test_repository_cache import ROOT, CHILD, OTHER, OLD, NEW, REPO


class SharedNativeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fx.CacheTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.work
        self.directory = self.fixture.cache.directory
        self.pool = self.root/'pool'
        self.store = shared.SharedCache(self.directory, self.pool)
        self.binding = dict(repository_id=REPO, platform=self.fixture.request['platform'], repository_version=OLD)
        self.repo = mock.Mock(work=self.root)
        self.repo.context_graph.side_effect = AssertionError('unexpected full graph')
        self.repo.version_storage.side_effect = AssertionError('unexpected full download')

    def refresh(self, **options):
        return shared.refresh(self.repo, self.directory, self.pool, binding=self.binding, **options)

    def table_counts(self):
        with shared.database(self.store.path) as db:
            return tuple(db.execute('SELECT count(*) FROM '+table).fetchone()[0]
                         for table in ('snapshots','records','blobs','chunks'))

    def test_import_reads_descriptors_once_in_both_formats(self):
        image = dict(root=b'root', version=b'v', versions=b'vs', body=b'content')
        original = shared.cf_container.Document.read
        for wide in (False, True):
            source = self.root/('wide.cf' if wide else 'small.cf')
            limit = 1 if wide else 2**31 - 1
            with mock.patch.object(shared.cf_records, 'FORMAT15_OFFSET_LIMIT', limit):
                shared.cf_records.write_cf(source, image)
            packed, _ = shared.cf_records.record_fingerprints(source)
            reads = []
            def read(doc, file, offset, *args):
                if isinstance(doc.container, shared.cf_container.Container64) == wide:
                    reads.append(offset)
                return original(doc, file, offset, *args)
            with mock.patch.object(shared.cf_container.Document, 'read', read):
                records = {name:(shared.native.inflate(b''.join(parts)), attr)
                           for name, _, parts, attr in shared._import_rows(source, dict(packed_entries=packed))}
            self.assertEqual(len(reads), len(image)+1)
            self.assertEqual(len(set(reads)), len(reads))
            self.assertEqual({name:data for name,(data,_) in records.items()}, image)
            for name, (_, attr) in records.items():
                self.assertEqual(attr[20:].decode('utf-16-le').rstrip('\0'), name)

    def test_late_import_inventory_failure_rolls_back_the_whole_transaction(self):
        state, source = self.fixture.cache.load_state()
        state['packed_entries'] = shared.cf_records.record_fingerprints(source)[0]
        with shared.database(self.store.path, write=True):
            pass
        original = shared.cf_container.Container.iter_members
        for problem in ('missing', 'duplicate', 'size'):
            def changed(reader, *args):
                rows = list(original(reader, *args))
                yield from rows[:-1]
                if problem == 'duplicate':
                    yield rows[0]
                elif problem == 'size':
                    name, size, offset, attr = rows[-1]
                    yield name, size + 1, offset, attr
            with self.subTest(problem=problem), mock.patch.object(shared.cf_container.Container, 'iter_members', changed), \
                    mock.patch.object(shared, '_put', wraps=shared._put) as put:
                with self.assertRaisesRegex(ValueError, 'Shared import inventory mismatch'):
                    shared._write(self.store.path, self.store.env, state, state['entries'], shared._import_rows(source, state))
                self.assertEqual(put.call_count, len(state['entries'])-1)
            self.assertEqual(self.table_counts(), (0,0,0,0))
        self.store.adopt(self.binding)
        self.assertEqual(self.table_counts()[:3], (1,7,7))

    def test_import_identity_reuse_and_fragmentation(self):
        preview = self.refresh(plan_only=True)
        self.assertTrue(preview['plan_only'])
        self.assertFalse(self.store.path.exists())
        with mock.patch.object(shared, 'CHUNK', 3):
            result = self.refresh()
        self.assertNotIn('base_cf', result)
        self.assertEqual(self.table_counts()[:3], (1, 7, 7))
        self.assertGreater(self.table_counts()[3], 7)
        state, _, _ = self.store.load_metadata()
        with shared.database(self.store.path) as db:
            restored = self.root/'restored.cf'
            shared._restore(db, self.store.env, state, restored)
        self.assertEqual(restored.read_bytes(), self.fixture.cache.load_state()[1].read_bytes())
        again = self.refresh(materialize=True)
        self.assertFalse(again['assembled'])
        self.assertEqual(again['generation'], self.fixture.initial['generation'])
        self.binding['repository_id'] = OTHER
        with self.assertRaisesRegex(ValueError, 'another repository'):
            self.refresh()

    def test_bootstrap_without_cf_then_materialize_and_verify(self):
        payload = base64.b64decode(self.fixture.bootstrap_request()['storage'])
        archive = self.root/'archive.bin'
        archive.write_bytes(payload)
        repo = mock.Mock(work=self.root)
        repo.context_graph.return_value = self.fixture.request['context']
        repo.version_storage.return_value = archive
        directory = self.root/'fresh'
        result = shared.refresh(repo, directory, self.pool, binding=self.binding)
        self.assertNotIn('base_cf', result)
        self.assertFalse((directory/'current.json').exists())
        self.assertFalse((directory/'generations').exists())
        self.assertFalse(archive.exists())
        ready = shared.refresh(repo, directory, self.pool, binding=self.binding, materialize=True)
        self.assertTrue(ready['assembled'])
        state, image, path = cache.Cache(directory).load()
        self.assertEqual(state['repository_version'], OLD)
        self.assertEqual(str(path), ready['base_cf'])
        for key in self.fixture.image.keys()-cache.SERVICE:
            self.assertEqual(image[key], self.fixture.image[key])
        repo.context_graph.assert_called_once()
        repo.version_storage.assert_called_once()

    def delta(self):
        self.binding['repository_version'] = NEW
        stream = OTHER+'.0'
        docs = fx.docs(OTHER, ROOT, version=NEW, streams={stream:NEW})
        self.repo.context_delta.return_value = ({OTHER:docs}, [CHILD], 317)
        def snapshots(descriptions, version, fetch, folder):
            self.assertEqual([row['object_id'] for row in fetch], [OTHER])
            path = folder/'objects.bin'
            path.write_bytes(base64.b64decode(fx.snapshot(OTHER, docs, b'new body', {stream:b'new stream'})))
            return {OTHER:fx.external_data.VersionIndex(fx.FileStorage(path))}
        self.repo.cache_snapshots.side_effect = snapshots
        history = mock.patch.object(fx.History, 'versions', return_value=[
            dict(id=OLD, number=518), dict(id=NEW, number=519)])
        history.start()
        self.addCleanup(history.stop)

    def test_git_delta_pins_native_records_until_xml_is_ready(self):
        import repository_baseline as baseline
        self.refresh()
        local = self.fixture.cache
        old, cf = local.load_state()
        def bind(state):
            manifest = dict(schema=1, baseline_id=state['generation'], kind='partial',
                            git_xml={}, **{k:state[k] for k in shared._IDENTITY})
            baseline.activate(local, baseline.git_pointer(manifest))
        bind(old)
        cf.unlink()
        self.delta()
        with mock.patch.object(shared, '_restore', side_effect=AssertionError('unexpected CF')):
            result = self.refresh()
            self.store.publish_index_only(result['shared_generation'], lambda: None)
            current = local.load_index()
            self.assertIsNone(current['cf_sha256'])
            self.assertTrue(shared.available(self.directory, current['generation'], self.pool))
            self.store.release_previous(NEW)
            self.assertEqual(self.table_counts()[0], 2)
            with self.store.reader(old, previous=True) as before, self.store.reader(current) as after:
                self.assertEqual(before(CHILD)[1], self.fixture.image[CHILD])
                self.assertEqual(after(OTHER+'.0')[1], b'new stream')
            with self.assertRaisesRegex(ValueError, 'disagree'), self.store.reader(old):
                pass
            bind(current)
            with mock.patch.object(baseline, 'retained_inputs', return_value=baseline.RetainedInputs(set(), {OLD})):
                self.store.release_previous(NEW)
                self.assertEqual(self.table_counts()[0], 2)
                with shared.database(self.store.path, write=True) as db, self.assertRaisesRegex(ValueError, 'pending_receipt'):
                    shared._retain(db, self.store.env, result['shared_generation'], {OLD})
            self.store.release_previous(NEW)
            self.assertEqual(self.table_counts()[0], 1)
            self.assertFalse(list(self.directory.rglob('*.cf')))
        result = self.refresh(materialize=True)
        self.assertTrue(result['assembled'])
        self.assertEqual(cache.cf_records.read_cf(shared.Path(result['base_cf']))[OTHER+'.0'], b'new stream')
        self.assertEqual(local.load_index(), current)
        again = self.refresh(materialize=True)
        self.assertFalse(again['assembled'])
        self.assertEqual(again['base_cf'], result['base_cf'])

    def test_restore_and_release_only_our_transient_container(self):
        self.refresh()
        original = self.refresh(materialize=True)
        self.store.discard_assembly(original)
        state, cf = self.fixture.cache.load_state()
        cf.unlink()
        result = self.refresh(materialize=True)
        self.assertEqual(cache.cf_digest(cf), state['cf_sha256'])
        self.store.discard_assembly(result)
        self.assertFalse(cf.exists())
        with shared.database(self.store.path, write=True) as db:
            db.execute("UPDATE chunks SET data=X'00' WHERE blob=(SELECT blob FROM records WHERE name=?)", (CHILD,))
        with self.assertRaisesRegex(ValueError, 'checksum'), self.store.reader(state) as read:
            read(CHILD)

    def test_independent_revisions_incremental_update_and_last_owner_collection(self):
        self.refresh()
        other = self.root/'another'
        cache.Cache(other).initialize(dict(self.fixture.request, repository_id=OTHER))
        second = shared.SharedCache(other, self.pool)
        second.adopt(dict(self.binding, repository_id=OTHER))
        self.assertEqual(self.table_counts()[:3], (2, 14, 7))
        self.delta()
        before = self.table_counts()
        preview = self.refresh(plan_only=True)
        self.assertEqual(preview['removed_ids'], [CHILD])
        self.assertEqual(self.table_counts(), before)
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], OLD)
        result = self.refresh()
        self.assertEqual(result['released_blobs'], 0)
        self.assertEqual(result['fetched_streams'], [OTHER+'.0'])
        self.assertNotIn('base_cf', result)
        self.assertEqual(self.fixture.cache.load_index()['repository_version'], OLD)
        self.assertEqual(second.load_metadata()[0]['repository_version'], OLD)
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], NEW)
        self.repo.context_delta.assert_called_with(OLD, NEW, 519)
        ready = self.refresh(materialize=True)
        self.assertTrue(ready['assembled'])
        state, image, _ = self.fixture.cache.load()
        self.assertNotIn(CHILD, state['objects'])
        self.assertEqual(image[OTHER+'.0'], b'new stream')
        self.assertEqual(image[ROOT], self.fixture.image[ROOT])
        self.assertEqual(image[OTHER], b'new body')
        self.repo.context_graph.assert_not_called()
        self.repo.version_storage.assert_not_called()
        result = shared.refresh(self.repo, other, self.pool, binding=dict(self.binding, repository_id=OTHER))
        self.assertEqual(result['released_blobs'], 4)
        self.assertEqual(self.table_counts()[:3], (2, 12, 6))

    def test_rollback_after_cleanup_and_corrupt_payload_do_not_publish_cf(self):
        self.refresh()
        self.delta()
        before = self.table_counts()
        self.repo.check_version.side_effect = [None, ValueError('head changed')]
        with self.assertRaisesRegex(ValueError, 'head changed'):
            self.refresh()
        self.assertEqual(self.table_counts(), before)
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], OLD)
        self.repo.check_version.side_effect = None
        self.refresh()
        with shared.database(self.store.path, write=True) as db:
            db.execute('DELETE FROM chunks WHERE blob=(SELECT blob FROM records WHERE name=?)', (OTHER,))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch|shorter'):
            self.refresh(materialize=True)
        self.assertEqual(self.fixture.cache.load_state()[0]['repository_version'], OLD)

    def test_metadata_tampering_and_stale_generation(self):
        self.refresh()
        with self.assertRaisesRegex(ValueError, 'changed before CF assembly'):
            self.store.materialize('wrong', lambda: self.fail('unexpected publication'))
        with self.assertRaisesRegex(ValueError, 'changed before publication'):
            self.store.adopt(self.binding)
        with shared.database(self.store.path, write=True) as db:
            db.execute('UPDATE records SET decoded=zeroblob(32) WHERE name=?', (ROOT,))
        with self.assertRaisesRegex(ValueError, 'snapshot checksum mismatch'):
            self.refresh()

    def test_equal_content_under_other_name_does_not_inherit_owner_or_version(self):
        self.refresh()
        self.delta()
        def receive(descriptions, version, fetch, folder):
            docs = self.repo.context_delta.return_value[0][OTHER]
            body = self.fixture.image[CHILD]
            payload = self.fixture.image[CHILD+'.1']
            path = folder/'reused.bin'
            path.write_bytes(base64.b64decode(fx.snapshot(OTHER, docs, body, {OTHER+'.0':payload})))
            return {OTHER:fx.external_data.VersionIndex(fx.FileStorage(path))}
        self.repo.cache_snapshots.side_effect = receive
        result = self.refresh(materialize=True)
        self.assertEqual(result['released_blobs'], 2)
        state, image, _ = self.fixture.cache.load()
        self.assertEqual(state['objects'][OTHER]['externals'], {OTHER+'.0':NEW})
        self.assertNotIn(CHILD, state['objects'])
        self.assertEqual(image[OTHER+'.0'], self.fixture.image[CHILD+'.1'])
        self.assertEqual(self.table_counts()[:3], (1, 6, 6))

    def test_damaged_shared_blob_cannot_be_reused_on_import(self):
        self.refresh()
        other = self.root/'another'
        cache.Cache(other).initialize(self.fixture.request)
        second = shared.SharedCache(other, self.pool)
        with shared.database(self.store.path, write=True) as db:
            db.execute('UPDATE chunks SET data=zeroblob(length(data)) '
                       'WHERE blob=(SELECT blob FROM records WHERE name=?)', (CHILD,))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            second.adopt(self.binding)
        self.assertFalse(second.exists())
        self.assertEqual(self.table_counts()[:3], (1, 7, 7))
