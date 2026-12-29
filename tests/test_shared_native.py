"""Offline shared-cache regressions over the existing CF and updateInfo fixtures."""
import base64
import copy
import json
import os
from pathlib import Path
import unittest
from unittest import mock

import test_repository_cache as fx
from crs_tools.cache import baseline_state as baseline, shared_native as shared
from crs_tools.cache import repository_cache as cache
from crs_tools.cache import shared_extension
from crs_tools.cache import extension_dependencies as dependencies
from crs_tools.repository import cf_versions
from test_repository_cache import ROOT, CHILD, OTHER, OLD, NEW, REPO


class SharedNativeTests(unittest.TestCase):
    def test_manifest_and_receipts_protect_only_verified_versions(self):
        local = self.fixture.cache
        folder = local.directory
        folder.mkdir(parents=True, exist_ok=True)
        identity = dict(schema=1, repository_id='repository', platform='8.5.1.1529', root_id='root')
        current = dict(identity, baseline_id='a'*32)
        pointer = baseline.git_pointer(current)
        baseline.activate(local, pointer)
        self.assertEqual(baseline.header(folder), current)
        pending = folder/'pending'/('b'*32)
        pending.mkdir(parents=True)
        receipt = dict(identity, baseline_id='c'*32, receipt_id=pending.name, source_version='12')
        path = pending/'receipt.json'
        path.write_text(json.dumps(receipt), encoding='utf-8')
        pins = baseline.retained_inputs(folder, current)
        self.assertEqual(pins.baselines, {'c'*32})
        self.assertEqual(pins.versions, {'12'})
        for invalid in (dict(repository_id='another'), dict(baseline_id='../foreign')):
            path.write_text(json.dumps(dict(receipt, **invalid)), encoding='utf-8')
            with self.assertRaises(ValueError):
                baseline.retained_inputs(folder, current)
        baseline.activate(local, dict(pointer, manifest=pointer['manifest']+' '))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            baseline.header(folder)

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

    def extension(self):
        from test_extension_repository_base import archive_for_cfe
        from crs_tools.changes import extension_image, extension_repository_base
        source = Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe'
        archive = self.root/'wire.bin'
        archive_for_cfe(source,archive)
        verified = extension_repository_base.bind(extension_image.read(source),archive,source=source)
        config = dict(url='tcp://localhost/example')
        env = dict(environment='test',components={'src/cf':'main'},config_path=self.root/'config.json',
                   document=dict(repositories=dict(main=dict(shared_native_directory='pool'))))
        shared_extension.settings(env,'extra',config)
        return config, dict(self.binding,platform='8.5.1.1529'), verified

    def test_streamed_vendor_input_checks_generation_and_content(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        state['shared_generation'] = state['generation']
        key = CHILD+'.0'
        self.assertEqual(b''.join(self.store.decoded_chunks(state, key)), self.fixture.image[key])
        with self.assertRaisesRegex(ValueError,'snapshot changed'):
            list(self.store.decoded_chunks(dict(state, shared_generation=NEW), key))
        state['entries'][key] = '0'*64
        with self.assertRaisesRegex(ValueError,'content changed'):
            list(self.store.decoded_chunks(state,key))

    def test_history_checks_one_basis_even_for_a_private_platform_context(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        key = CHILD+'.0'
        objects = copy.deepcopy(state['objects'])
        objects[CHILD]['externals'][key] = NEW
        with mock.patch.object(shared, '_snapshot', wraps=shared._snapshot) as snapshot:
            with self.store.history_reader(state) as read:
                self.assertEqual(read(key)[1], self.fixture.image[key])
                self.assertFalse(read.db.in_transaction)
                target = self.root/'earlier.cf'
                read.restore_context(target, objects, {key:fx.s.compress(b'earlier')})
                image = fx.cf_records.read_cf(target)
                self.assertEqual(image[key], b'earlier')
                self.assertEqual(cache.versions(image['versions'])[key], NEW)
                self.assertEqual(image[CHILD+'.1'], self.fixture.image[CHILD+'.1'])
                self.assertEqual(read(key)[1], self.fixture.image[key])
                self.assertEqual(read('versions')[1], self.fixture.image['versions'])
            self.assertEqual(snapshot.call_count, 1)
            with self.assertRaises(shared.sqlite3.ProgrammingError):
                read.db.execute('SELECT 1')
            with self.store.history_reader(state) as retry:
                self.assertEqual(retry(key)[1], self.fixture.image[key])
            self.assertEqual(snapshot.call_count, 2)

    def test_history_rechecks_other_commits_once_without_blocking_a_writer(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        with mock.patch.object(cache, 'cf_stamp', return_value=(1,2,3,4,5)), \
                mock.patch.object(shared, '_snapshot', wraps=shared._snapshot) as snapshot:
            with self.store.history_reader(state) as read:
                self.assertEqual(read(CHILD)[1], self.fixture.image[CHILD])
                with shared.database(self.store.path, write=True) as db:
                    db.execute('CREATE TABLE other_component(value)')
                for _ in range(3):
                    self.assertEqual(read(CHILD)[1], self.fixture.image[CHILD])
            self.assertEqual(snapshot.call_count, 2)

    def test_history_detects_corruption_even_with_same_file_stamp(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        with mock.patch.object(cache, 'cf_stamp', return_value=(1,2,3,4,5)), \
                self.assertRaisesRegex(ValueError, 'snapshot checksum mismatch'), \
                self.store.history_reader(state) as read:
            read(CHILD)
            with shared.database(self.store.path, write=True) as db:
                db.execute('UPDATE records SET decoded=zeroblob(32) WHERE name=?', (ROOT,))
            read(CHILD)
            self.fail('accepted invalid binding')
        with self.assertRaises(shared.sqlite3.ProgrammingError):
            read.db.execute('SELECT 1')

    def test_history_detects_changed_bytes_even_with_unchanged_binding(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        with self.assertRaisesRegex(ValueError, 'record checksum mismatch'), self.store.history_reader(state) as read:
            read(CHILD)
            with shared.database(self.store.path, write=True) as db:
                db.execute('UPDATE chunks SET data=zeroblob(length(data)) WHERE blob IN '
                           '(SELECT blob FROM records WHERE env=? AND name=?)', (self.store.env,CHILD))
            read(CHILD)
            self.fail('accepted corrupted payload')

    def test_history_rejects_replaced_file_or_generation_even_after_last_read(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        with self.assertRaisesRegex(ValueError, 'disagree'), self.store.history_reader(dict(state,repository_version=NEW)):
            self.fail('accepted another version')
        with mock.patch.object(cache, 'cf_stamp', side_effect=[(1,2,3), (2,2,3)]), \
                self.assertRaisesRegex(ValueError, 'changed before publication'), self.store.history_reader(state):
            pass
        with self.assertRaisesRegex(ValueError, 'changed before publication'), self.store.history_reader(state) as read:
            read(CHILD)
            with shared.database(self.store.path, write=True) as db:
                db.execute('UPDATE snapshots SET generation=? WHERE env=?', ('changed',self.store.env))

    def test_scoped_context_keeps_versions_and_pinned_snapshot(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        key = CHILD+'.0'
        target = self.root/'scoped.cf'
        self.store.restore_context(state,target,omit={key})
        scoped = fx.cf_records.read_cf(target)
        source = self.fixture.image
        self.assertEqual(scoped.keys(), source.keys()-{key})
        versions = cache.versions(source['versions'])
        del versions[key]
        self.assertEqual(versions, cache.versions(scoped['versions']))
        for name in scoped.keys()-{'versions'}:
            self.assertEqual(scoped[name], source[name])
        for bad in (ROOT, 'versions', 'unregistered'):
            with self.assertRaisesRegex(ValueError, 'external streams'):
                self.store.restore_context(state,self.root/'bad.cf',omit={bad})
        with self.assertRaisesRegex(ValueError,'disagree'):
            self.store.restore_context(dict(state,repository_version=NEW),self.root/'bad.cf')
        self.assertFalse((self.root/'bad.cf').exists())
        self.assertEqual(self.store.load_metadata()[0],state)

    def test_omitted_stream_is_still_authenticated(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        key = CHILD+'.0'
        with shared.database(self.store.path,write=True) as db:
            db.execute('UPDATE chunks SET data=zeroblob(length(data)) WHERE blob IN '
                       '(SELECT blob FROM records WHERE env=? AND name=?)',(self.store.env,key))
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            self.store.restore_context(state,self.root/'invalid.cf',omit={key})
        self.assertFalse((self.root/'invalid.cf').exists())

    def test_historical_context_substitutes_only_selected_stream(self):
        self.refresh()
        state = self.store.load_metadata()[0]
        key = CHILD+'.0'
        objects = copy.deepcopy(state['objects'])
        objects[CHILD]['externals'][key] = NEW
        path = self.store.restore_context(state,self.root/'temporary.cf',historical=objects,
                                          packed={key:fx.s.compress(b'earlier')})
        image = fx.cf_records.read_cf(path)
        self.assertEqual(cache.versions(image['versions'])[key], NEW)
        self.assertEqual(image[key], b'earlier')
        self.assertEqual(image[CHILD+'.1'], self.fixture.image[CHILD+'.1'])
        self.assertEqual(self.store.load_metadata()[0],state)

    def test_cf_and_cfe_coexist_and_isolate_revisions(self):
        self.refresh()
        cf = self.store.load_metadata()[0]
        config, binding, verified = self.extension()
        a = shared_extension.ExtensionCache(config,binding)
        out = self.root/'out.bin'
        self.assertFalse(a.restore(out))
        a.publish(verified)
        before = self.table_counts()
        self.assertEqual(before[0],2)
        other = shared_extension.ExtensionCache(dict(config,extension_scope=('release','extra')),binding)
        self.assertFalse(other.restore(out))
        other.publish(verified)
        self.assertEqual(before[2:],self.table_counts()[2:])
        with self.assertRaisesRegex(ValueError,'root'):
            a.restore(out,root='foreign')
        b = shared_extension.ExtensionCache(config,dict(binding,repository_version=NEW))
        self.assertFalse(b.restore(out))
        with mock.patch.object(shared.limits,'file_digest',return_value='broken'), self.assertRaises(ValueError):
            b.publish(verified)
        self.assertTrue(a.restore(out))
        self.assertEqual(out.read_bytes(),verified.path.read_bytes())
        b.publish(verified)
        self.assertFalse(a.restore(out))
        self.assertTrue(other.restore(self.root/'still.bin'))
        self.assertEqual(self.store.load_metadata()[0],cf)
        self.assertEqual(before[2:],self.table_counts()[2:])

    def test_indexed_cfe_reuses_facts_and_checks_generation(self):
        config, binding, verified = self.extension()
        cache = shared_extension.ExtensionCache(config, binding)
        first = cache.publish(verified)['dependencies']
        self.assertEqual(first['scanned'], len(verified.records))
        second = shared_extension.ExtensionCache(config,dict(binding,repository_version=NEW))
        self.assertFalse(second.restore(self.root/'miss.bin'))
        with mock.patch.object(dependencies,'extract',side_effect=AssertionError('rescanned')):
            reused = second.publish(verified,number=12)['dependencies']
        self.assertEqual((reused['scanned'],reused['written']), (0,0))
        self.assertEqual(first['sha256'],reused['sha256'])
        args = (verified.root_id,verified.sha256,verified.records.keys())
        self.assertIsNone(cache.reference_records(*args))
        with second.indexed_records(*args[:2], number=12) as (rows, read):
            self.assertIn(args[0], rows)
            self.assertTrue(read(args[0]))
        for digest, number in [(args[1],13), ('wrong',12)]:
            with self.assertRaises(ValueError), second.indexed_records(args[0], digest, number=number):
                self.fail('Accepted another snapshot')
        with shared.database(second.path,write=True) as db:
            db.execute("UPDATE cfe_dependencies SET facts=X'00' WHERE env=?", (second.env,))
        self.assertIsNone(second.reference_records('foreign',*args[1:]))
        self.assertIsNone(second.reference_records(args[0],'other',args[2]))
        with self.assertRaisesRegex(ValueError,'dependency index checksum'):
            second.reference_records(*args)

    def test_existing_archive_builds_index_without_downloading(self):
        from crs_tools.build import extension_refresh
        config,binding,verified = self.extension()
        cache = shared_extension.ExtensionCache(config,binding)
        original = shared._write
        def legacy(*args,**kwargs):
            kwargs.pop('index')
            return original(*args,**kwargs)
        with mock.patch.object(shared,'_write',side_effect=legacy):
            cache.publish(verified)
        extension_refresh.current_archive(self.repo,binding,config,self.root,
            output=self.root/'unused.cfe',base=Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe')
        self.repo.version_storage.assert_not_called()
        with shared.database(cache.path) as db:
            state,_ = shared._inventory(db,cache.env)
            self.assertEqual(set(dependencies.read(db,cache.env,state)),set(verified.records))

    def test_index_delta_updates_only_new_facts_and_rolls_back(self):
        from crs_tools.changes import extension_image, extension_repository_base
        from test_extension_repository_base import archive_for_cfe
        config,binding,first = self.extension()
        cache = shared_extension.ExtensionCache(config,binding)
        original = cache.publish(first)['dependencies']
        target = self.root/'edited.cfe'
        source = Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe'
        key = next(k for k in first.records if '.' in k)
        extension_image.install_records(source, first.image, target, {key:b'changed'})
        wire = self.root/'edited.bin'
        archive_for_cfe(target,wire)
        edited = extension_repository_base.bind(extension_image.read(target),wire,source=target)
        newer = shared_extension.ExtensionCache(config,dict(binding,repository_version=NEW))
        self.assertFalse(newer.restore(self.root/'not-current.bin'))
        with mock.patch.object(shared.limits,'file_digest',return_value='broken'), self.assertRaises(ValueError):
            newer.publish(edited)
        with shared.database(cache.path) as db:
            state,_ = shared._inventory(db,cache.env)
            self.assertEqual(state['objects']['dependencies'],original)
            self.assertEqual(set(dependencies.read(db,cache.env,state)),set(first.records))
        updated = newer.publish(edited)['dependencies']
        self.assertEqual((updated['written'],updated['scanned']),(1,1))
        self.assertNotEqual(updated['sha256'],original['sha256'])

    def test_dependency_selection_follows_nested_ids_types_cycles_and_changed_owners(self):
        root,owner,other,third,child,tid,unused = [f'{i:08x}-0000-0000-0000-000000000001' for i in range(7)]
        key = owner+'.0'
        def row(oid,text,body=True):
            return ['wire','decoded',oid,root,'class',dependencies.extract(text.encode(),body)]
        rows = {root:row(root,''),owner:row(owner,''),key:row(owner,child+','+tid,False),
                other:row(other,'{1,0,'+child+'},"Field",'+owner),
                third:row(third,'{1,{40,'+tid+',{}},0}'),unused:row(unused,'')}
        self.assertEqual(dependencies.select(rows,root,{key}),set(rows)-{unused})
        rows[other],rows[unused] = row(other,''),row(unused,'{1,0,'+child+'},"Moved"')
        self.assertEqual(dependencies.select(rows,root,{key}),set(rows)-{other})
        rows[owner][3] = owner
        self.assertIsNone(dependencies.select(rows,root,{key}))

    def test_cfe_hit_avoids_download_and_corruption_is_fatal(self):
        from crs_tools.build import extension_refresh
        config, binding, verified = self.extension()
        repo = mock.Mock()
        repo.repository_id.return_value = binding['repository_id']
        repo.session.platform = binding['platform']
        repo.session.version.return_value = binding['repository_version']
        repo.version_storage.return_value = verified.path
        extension_refresh.refresh(repo,None,self.root/'sync.cfe',config=config,expected=binding)
        path,_ = extension_refresh.current_archive(repo,binding,config,self.root,
            output=self.root/'task.cfe',compiler_scope=True,expected_root=verified.root_id)
        self.assertEqual(path.read_bytes(),verified.path.read_bytes())
        repo.version_storage.assert_called_once_with(binding['repository_version'])
        with shared.database(self.store.path,write=True) as db:
            db.execute('UPDATE chunks SET data=zeroblob(length(data))')
        target = self.root/'corrupt.bin'
        with self.assertRaisesRegex(ValueError,'checksum'):
            shared_extension.ExtensionCache(config,binding).restore(target)
        self.assertFalse(target.exists())

    def cfe_transition(self, config, binding, target, changed, removed, folder, *, native_only=False):
        from crs_tools.build import extension_refresh
        start = 2 if binding['repository_version']==NEW else 1
        history = [dict(id=binding['repository_version'],number=start),dict(id=target,number=start+1)]
        folder.mkdir()
        self.repo.context_delta.return_value = (changed, list(removed), 123)
        self.repo.session.platform = binding['platform']
        self.repo.session.version.return_value = target
        self.repo.repository_id.return_value = binding['repository_id']
        with mock.patch.object(fx.History,'versions',return_value=history) as versions:
            result = extension_refresh.refresh(self.repo,None,None if native_only else folder/'new.cfe',
                                               work=folder,config=config,cached_only=native_only)
        versions.assert_called_once_with(include_file=False, since=start if start==2 else None)
        self.repo.context_delta.assert_called_with(binding['repository_version'],target,start+1)
        self.repo.version_storage.assert_not_called()
        self.repo.context_graph.assert_not_called()
        return result

    def test_native_cfe_cold_cache_and_addressed_probe(self):
        from crs_tools.build import extension_refresh as refresh
        config,binding,first = self.extension()
        self.assertEqual(refresh.current_archive(self.repo,binding,config,self.root,cached_only=True),
                         (None,None))
        self.repo.version_storage.assert_not_called()
        self.repo.version_storage.side_effect = None
        self.repo.version_storage.return_value = first.path
        with mock.patch.object(refresh,'from_archive',side_effect=AssertionError('unexpected CFE')):
            archive, result = refresh.current_archive(self.repo,binding,config,self.root)
        self.assertEqual((archive,result['archive_sha256']),(first.path,first.sha256))
        self.repo.version_storage.assert_called_once_with(OLD)
        store = shared_extension.ExtensionCache(config,binding)
        self.assertTrue(store.restore(self.root/'round-trip.bin'))
        self.assertEqual((self.root/'round-trip.bin').read_bytes(),first.path.read_bytes())

    def test_native_cfe_delta_matches_full_publication_and_materializes_later(self):
        from crs_tools.build import extension_refresh as refresh
        config,binding,first = self.extension()
        other = dict(config, extension_scope=('control','extra'))
        for cfg in (config, other):
            shared_extension.ExtensionCache(cfg,binding).publish(first)
        key = next(k for k in first.records if '.' in k)
        oid = first.records[key]['object_id']
        docs = first.documents()[oid]
        body = first.index.payloads[first.index.entries[oid][1][2]]
        raw = fx.snapshot(oid,docs,fx.s.inflate(body)+b'\r\n')
        self.repo.cache_snapshots.return_value = {oid:fx.external_data.VersionIndex(base64.b64decode(raw))}
        target = dict(binding,repository_version=NEW)
        self.cfe_transition(other,binding,NEW,{oid:docs},[],self.root/'full')
        folder = self.root/'native'
        with mock.patch.object(refresh,'_assemble',side_effect=AssertionError('unexpected CFE')), \
                mock.patch.object(refresh.extension_image,'read',side_effect=AssertionError('unexpected CFE read')):
            result = self.cfe_transition(config,binding,NEW,{oid:docs},[],folder,native_only=True)
            self.assertNotIn('base_cfe',result)
            self.assertFalse(list(folder.glob('*.cfe')))
            again = self.root/'retry'
            again.mkdir()
            cached = refresh.refresh(self.repo,None,None,work=again,config=config,cached_only=True)
            self.assertEqual(cached['archive_sha256'],result['archive_sha256'])
        self.assertEqual(self.repo.context_delta.call_count,2)
        self.assertEqual(self.repo.cache_snapshots.call_count,2)
        def proof(cfg):
            store = shared_extension.ExtensionCache(cfg,target)
            with shared.database(store.path) as db:
                state,_ = shared._inventory(db,store.env)
                state.pop('generation')
                return state, dependencies.read(db,store.env,state)
        self.assertEqual(proof(config),proof(other))
        self.assertEqual((folder/'cached-version.bin').read_bytes(),(self.root/'full/cached-version.bin').read_bytes())
        out = self.root/'later.cfe'
        refresh.refresh(self.repo,None,out,config=config)
        full = refresh.extension_image.read(self.root/'full/new.cfe')
        later = refresh.extension_image.read(out)
        self.assertEqual((later.manifest,later.records),(full.manifest,full.records))
        self.repo.version_storage.assert_not_called()
        self.assertEqual(self.repo.context_delta.call_count,2)

    def test_workspace_materializes_verified_archive_only_when_projection_declines(self):
        from crs_tools.workspace import environment_export, extension_module_delta
        from crs_tools.build import extension_refresh as refresh
        config,binding,first = self.extension()
        shared_extension.ExtensionCache(config,binding).publish(first)
        self.repo.repository_id.return_value = binding['repository_id']
        self.repo.session.platform = binding['platform']
        self.repo.session.version.return_value = binding['repository_version']
        row = dict(binding,kind='cfe',profile='extra',number=2,path='src/cfe/Extra',
                   prior=dict(root_id=first.root_id))
        def decline(repository, item, settings, folder, *, native_delta):
            self.assertFalse((folder/'source.cfe').exists())
            self.assertEqual(native_delta['archive_sha256'],first.sha256)
            return None
        with mock.patch.object(extension_module_delta,'refresh',side_effect=decline), \
                mock.patch.object(environment_export,'_extension_xml',side_effect=[ValueError('export failed'), 'ok']):
            with self.assertRaisesRegex(ValueError,'export failed'):
                environment_export.export_component(self.repo,row,config,self.root)
            retry = self.root/'retry'
            retry.mkdir()
            self.assertEqual(environment_export.export_component(self.repo,row,config,retry),'ok')
            self.assertEqual(refresh.extension_image.read(retry/'source.cfe').records,first.image.records)
        archive = retry/'cached-version.bin'
        archive.write_bytes(archive.read_bytes()+b'x')
        with self.assertRaisesRegex(ValueError,'archive changed'):
            refresh.materialize_cached(self.repo,retry/'bad.cfe',dict(archive_sha256=first.sha256))
        self.assertFalse((retry/'bad.cfe').exists())
        self.repo.version_storage.assert_not_called()
        self.repo.context_delta.assert_not_called()

    def test_native_cfe_refuses_invalid_root_and_changed_stream_without_publication(self):
        from crs_tools.build import extension_refresh as refresh
        config,binding,first = self.extension()
        store = shared_extension.ExtensionCache(config,binding)
        store.publish(first)
        with self.assertRaisesRegex(ValueError,'another configuration root'):
            refresh.current_archive(self.repo,binding,config,self.root,expected_root=OTHER)
        self.repo.cache_snapshots.return_value = {}
        with mock.patch.object(refresh.extension_image,'parse_manifest',side_effect=ValueError('bad configinfo')), \
                self.assertRaisesRegex(ValueError,'bad configinfo'):
            self.cfe_transition(config,binding,NEW,{},[],self.root/'bad',native_only=True)
        original = refresh._native_archive
        def tamper(*args):
            checked = original(*args)
            key = next(k for k,v in checked.records.items() if 'stream_version' in v)
            checked.records[key]['stream_version'] = '0'*40
            return checked
        with mock.patch.object(refresh,'_native_archive',side_effect=tamper), \
                self.assertRaisesRegex(ValueError,'stream version differs'):
            self.cfe_transition(config,binding,NEW,{},[],self.root/'wrong',native_only=True)
        self.assertTrue(store.restore(self.root/'unchanged.bin'))
        self.assertEqual((self.root/'unchanged.bin').read_bytes(),first.path.read_bytes())

    def test_cfe_delta_rebuilds_child_registrations_and_removes_then_adds_a_module(self):
        from crs_tools.repository import metadata_context
        config,binding,original = self.extension()
        shared_extension.ExtensionCache(config,binding).publish(original)
        root = original.root_id
        docs = original.documents()
        oid,cls = next((oid,cls) for oid,cls in metadata_context.children(docs[root][0])
                       if cls==fx.metadata_identifiers.class_id('CommonModule'))
        key = oid+'.0'
        s = fx.s
        def raw(name):
            return s.inflate(original.index.payloads[original.index.entries[name][1][2]])
        def omit(group):
            if not isinstance(group,list):
                return
            if group and isinstance(group[0],s.Atom) and s.val(group[0])==cls:
                self.assertEqual([s.val(item) for item in group[2:]],[oid])
                group[1:] = [s.atom(0)]
                return
            for item in group:
                omit(item)
        body = s.Parser(raw(root).decode('utf-8-sig')).documents()
        omit(body)
        # Both updateInfo and the addressed snapshot omit unaffected registrations.
        docs[root][0][12] = [s.atom(0)]
        def snapshot(name, data, streams=None):
            return fx.external_data.VersionIndex(base64.b64decode(fx.snapshot(name,docs[name],data,streams)))
        self.repo.cache_snapshots.return_value = {root:snapshot(root,s.text_bytes(body))}
        result = self.cfe_transition(config,binding,NEW,{root:docs[root]},[oid],self.root/'remove')
        self.assertEqual(result['removed_ids'],[oid])
        newer = dict(binding,repository_version=NEW)
        store = shared_extension.ExtensionCache(config,newer)
        with shared.database(store.path) as db:
            state,_ = shared._inventory(db,store.env)
            self.assertEqual(set(dependencies.read(db,store.env,state)),original.records.keys()-{oid,key})
        stream = original.index.entries[oid][1][3][key]
        self.repo.cache_snapshots.return_value = {root:snapshot(root,raw(root)),
            oid:snapshot(oid,raw(oid),{key:s.inflate(original.index.payloads[stream])})}
        result = self.cfe_transition(config,newer,OTHER,{root:docs[root],oid:docs[oid]},[],self.root/'add')
        self.assertEqual((result['fetched_bodies'],result['fetched_streams']),(2,[key]))
        restored = self.root/'restored.bin'
        self.assertTrue(shared_extension.ExtensionCache(config,dict(binding,repository_version=OTHER)).restore(restored))
        index = fx.external_data.VersionIndex(fx.FileStorage(restored))
        self.assertEqual({k:v[1][2:] for k,v in index.entries.items()},
                         {k:v[1][2:] for k,v in original.index.entries.items()})
        from crs_tools.repository import repository_metadata
        header = repository_metadata.documents(index.payloads[index.entries[root][1][1]],root)[0]
        self.assertEqual(metadata_context.child_groups(header),metadata_context.child_groups(original.documents()[root][0]))

    def test_cfe_delta_skips_retained_stream_and_rejects_bad_snapshot_and_stale_head(self):
        config,binding,first = self.extension()
        store = shared_extension.ExtensionCache(config,binding)
        store.publish(first)
        key = next(k for k in first.records if '.' in k)
        oid = first.records[key]['object_id']
        docs = first.documents()[oid]
        packed = first.index.payloads[first.index.entries[oid][1][2]]
        def reply(streams=None):
            data = fx.snapshot(oid,docs,fx.s.inflate(packed)+b'\r\n',streams)
            return {oid:fx.external_data.VersionIndex(base64.b64decode(data))}
        self.repo.cache_snapshots.return_value = reply({key:b'unrequested'})
        with self.assertRaisesRegex(ValueError,'unexpected stream'):
            self.cfe_transition(config,binding,NEW,{oid:docs},[],self.root/'invalid')
        self.repo.cache_snapshots.return_value = reply()
        self.repo.check_version.side_effect = ValueError('head changed')
        with self.assertRaisesRegex(ValueError,'head changed'):
            self.cfe_transition(config,binding,NEW,{oid:docs},[],self.root/'stale')
        self.assertTrue(store.restore(self.root/'still.bin'))
        self.assertEqual((self.root/'still.bin').read_bytes(),first.path.read_bytes())
        self.repo.check_version.side_effect = None
        result = self.cfe_transition(config,binding,NEW,{oid:docs},[],self.root/'valid')
        self.assertEqual(self.repo.cache_snapshots.call_args.args[2],[dict(object_id=oid,streams=[])])
        self.assertEqual(result['fetched_streams'],[])
        self.assertIn(key,result['reused_streams'])
        self.assertEqual(result['fetched_bodies'],1)
        self.assertEqual(self.repo.context_delta.call_count,3)
        from crs_tools.build import extension_refresh
        updated, fetch = extension_refresh.module_inputs(self.root/'valid',result)
        self.assertEqual(set(updated),{oid})
        self.assertEqual(fetch(True,{},set())[oid](),packed)
        self.assertEqual(fx.s.inflate(fetch(False,{},set())[oid]()),fx.s.inflate(packed)+b'\r\n')
        self.assertEqual(set(fetch(False,{}, {key})),{oid})

    def test_historical_sqlite_delta_rolls_back_and_reuses_only_verified_records(self):
        from crs_tools.build import extension_refresh
        config, binding, first = self.extension()
        active = shared_extension.ExtensionCache(config, binding)
        active.publish(first, number=6)
        before = active.path.read_bytes()
        series = dict(work=self.root)
        target = shared_extension.ExtensionCache(config, dict(binding, repository_version=NEW))
        key = next(k for k in first.records if '.' in k)
        oid = first.records[key]['object_id']
        docs = first.documents()[oid]
        body = first.index.payloads[first.index.entries[oid][1][2]]
        changed = fx.s.inflate(body) + b'\r\n'
        data = fx.snapshot(oid, docs, changed)
        self.repo.cache_snapshots.return_value = {oid: fx.external_data.VersionIndex(base64.b64decode(data))}
        root = first.root_id

        def update():
            return target.historical(series, root, binding['repository_version'])

        def step(state, store):
            old = store.index()
            delta = extension_refresh.merge_delta(self.repo, state, old, NEW, self.root, ({oid:docs}, [], {}))
            self.assertEqual(delta['fetched_streams'], [])
            self.assertEqual(old.entries[oid][1][3], store.current.entries[oid][1][3])
            self.assertEqual(old.payloads[old.entries[oid][1][2]], body)
            rows, read = extension_refresh.projection_records(store.current, root, binding['platform'])
            self.assertEqual(read(oid), changed)
            self.assertNotIn(rows[key][0], store.extra)
            self.assertLess(len(store.extra), len(first.records))

        with self.assertRaisesRegex(ValueError, 'projection failed'):
            with update() as (state, store):
                step(state, store)
                raise ValueError('projection failed')
        self.assertNotIn('step', series)
        with update() as (state, store):
            step(state, store)
        with target.historical(series, root, NEW) as (_, store):
            rows, read = extension_refresh.projection_records(store.index(), root, binding['platform'])
            self.assertEqual(read(oid), changed)
        self.assertEqual(active.path.read_bytes(), before)
        self.repo.version_storage.assert_not_called()

    def test_cfe_delta_rejects_bad_history_and_incomplete_removal(self):
        config,binding,first = self.extension()
        store = shared_extension.ExtensionCache(config,binding)
        store.publish(first)
        child = next(k for k in first.index.entries if k!=first.root_id)
        self.repo.cache_snapshots.return_value = {}
        with self.assertRaisesRegex(ValueError,'registrations'):
            self.cfe_transition(config,binding,NEW,{},[child],self.root/'orphan')
        with self.assertRaisesRegex(ValueError,'removals'):
            self.cfe_transition(config,binding,NEW,{},[first.root_id],self.root/'no-root')
        with self.assertRaisesRegex(ValueError,'removals'):
            self.cfe_transition(config,binding,NEW,{child:first.documents()[child]},[child],self.root/'ambiguous')
        with self.assertRaisesRegex(ValueError,'earlier version'):
            self.cfe_transition(config,dict(binding,repository_version=OTHER),NEW,{},[],self.root/'foreign')
        with mock.patch.object(fx.History,'versions',return_value=[dict(id=OLD,number=1),dict(id=NEW,number=1)]):
            with self.assertRaisesRegex(ValueError,'Ambiguous'):
                cache.read_delta(self.repo,binding,dict(binding,repository_version=NEW))
        self.assertTrue(store.restore(self.root/'kept.bin'))
        self.repo.version_storage.assert_not_called()
        self.repo.context_graph.assert_not_called()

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

    def test_cf_delta_reads_one_basis_and_validates_the_new_versions_separately(self):
        self.refresh()
        self.delta()
        for preview in (True, False):
            with mock.patch.object(shared, '_snapshot', wraps=shared._snapshot) as snapshot, \
                    mock.patch.object(cache, 'versions', side_effect=AssertionError('reparsed basis')), \
                    mock.patch.object(cf_versions, 'versions', wraps=cf_versions.versions) as parsed:
                self.refresh(plan_only=preview)
                self.assertEqual(snapshot.call_count, 1)
                self.assertEqual(parsed.call_count, 2)
                self.assertNotEqual(parsed.call_args_list[0].args[0], parsed.call_args_list[1].args[0])
            self.assertEqual(self.store.load_metadata()[0]['repository_version'], OLD if preview else NEW)

    def test_empty_cf_delta_reuses_verified_table_only_within_the_operation(self):
        self.refresh()
        self.delta()
        self.repo.context_delta.return_value = ({}, [], 0)
        self.repo.cache_snapshots.side_effect = None
        self.repo.cache_snapshots.return_value = {}
        with mock.patch.object(cf_versions, 'versions', wraps=cf_versions.versions) as parsed:
            self.refresh()
            self.assertEqual(parsed.call_count, 1)
            self.repo.context_delta.reset_mock()
            self.refresh()
            self.assertEqual(parsed.call_count, 2)
            self.repo.context_delta.assert_not_called()
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], NEW)

    def test_cf_delta_observes_commits_without_blocking_another_writer(self):
        self.refresh()
        self.delta()

        def unrelated_change(version):
            self.repo.check_version.side_effect = None
            with shared.database(self.store.path, write=True) as db:
                db.execute('CREATE TABLE other_component(value)')

        self.repo.check_version.side_effect = unrelated_change
        with mock.patch.object(shared, '_snapshot', wraps=shared._snapshot) as snapshot:
            self.refresh()
            self.assertEqual(snapshot.call_count, 2)
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], NEW)

    def test_cf_delta_detects_same_generation_tampering_in_preview_and_publication(self):
        self.refresh()
        self.delta()
        with shared.database(self.store.path) as db:
            original = db.execute('SELECT decoded FROM records WHERE name=?', (ROOT,)).fetchone()[0]

        def replace(value):
            with shared.database(self.store.path, write=True) as db:
                db.execute('UPDATE records SET decoded=? WHERE name=?', (value, ROOT))

        def corrupt(version):
            self.repo.check_version.side_effect = None
            replace(bytes(32))

        for preview in (True, False):
            self.repo.check_version.side_effect = corrupt
            with mock.patch.object(cache, 'cf_stamp', return_value=(1, 2, 3, 4, 5)), \
                    self.assertRaisesRegex(ValueError, 'snapshot checksum mismatch'):
                self.refresh(plan_only=preview)
            replace(original)
            self.assertEqual(self.store.load_metadata()[0]['repository_version'], OLD)

    def test_cf_delta_rejects_replaced_generation_and_invalid_output(self):
        self.refresh()
        self.delta()
        with mock.patch.object(cache, 'version_bytes', return_value=b'{1,0}'), \
                self.assertRaisesRegex(ValueError, 'versions'):
            self.refresh()
        self.assertEqual(self.store.load_metadata()[0]['repository_version'], OLD)

        def replace_generation(version):
            self.repo.check_version.side_effect = None
            with shared.database(self.store.path, write=True) as db:
                db.execute("UPDATE snapshots SET generation='other' WHERE env=?", (self.store.env,))

        self.repo.check_version.side_effect = replace_generation
        with self.assertRaisesRegex(ValueError, 'changed before publication'):
            self.refresh()

    def test_git_delta_pins_native_records_until_xml_is_ready(self):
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
            self.assertEqual(current['repository_number'],519)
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

    def test_unmarked_cf_and_explicit_restore_are_preserved(self):
        self.refresh()
        original = self.refresh(materialize=True, temporary_cf=True)
        self.assertFalse(original['assembled'])
        self.assertNotIn('temporary_cf', self.pointer())
        state, cf = self.fixture.cache.load_state()
        cf.unlink()
        result = self.refresh(materialize=True)
        self.assertTrue(result['assembled'])
        self.assertNotIn('temporary_cf', self.pointer())
        self.assertEqual(cache.cf_digest(cf), state['cf_sha256'])
        with shared.database(self.store.path, write=True) as db:
            db.execute("UPDATE chunks SET data=X'00' WHERE blob=(SELECT blob FROM records WHERE name=?)", (CHILD,))
        with self.assertRaisesRegex(ValueError, 'checksum'), self.store.reader(state) as read:
            read(CHILD)

    def test_root_feature_requires_a_unique_supported_stream_in_the_bound_snapshot(self):
        state = self.fixture.cache.load_index()
        owner = state['objects'][ROOT]
        key = ROOT+'.d'
        owner['externals'][key] = OLD
        image = dict(self.fixture.image)
        image[key] = b'\xef\xbb\xbf{1,"YQ==","Yg=="}'
        image['versions'] = cache.service_versions(image,state['objects'])
        self.store.publish(image,state)
        current, _, _ = self.store.load_metadata()
        with self.assertRaisesRegex(ValueError,'layout'):
            shared.root_feature(current,self.store)
        owner['externals'][CHILD+'.d'] = OLD
        with self.assertRaisesRegex(ValueError,'unique'):
            shared.root_feature(state,self.store)
        del owner['externals'][CHILD+'.d']
        owner['class_id'] = state['objects'][CHILD]['class_id']
        with self.assertRaisesRegex(ValueError,'unique'):
            shared.root_feature(state,self.store)

    def test_new_cf_members_sort_before_versions_and_restore_identically(self):
        self.refresh()
        self.delta()
        self.refresh(materialize=True)
        state, cf = self.fixture.cache.load_state()
        self.assertEqual(state['cf_order'], 'name')
        names = list(cache.cf_records.record_fingerprints(cf)[0])
        self.assertIn(OTHER+'.0', names)
        self.assertEqual(names, sorted(names))
        self.assertEqual(names[-1], 'versions')
        cf.unlink()
        self.refresh(materialize=True)
        self.assertEqual(cache.cf_digest(cf), state['cf_sha256'])

    def pointer(self):
        return json.loads((self.directory/'current.json').read_bytes())

    def temporary(self):
        self.refresh()
        self.delta()
        info = self.refresh(materialize=True, temporary_cf=True)
        self.assertTrue(info['assembled'])
        state, cf = self.fixture.cache.load_state()
        self.assertEqual(self.pointer()['temporary_cf'], list(cache.cf_stamp(cf)))
        self.commit = 'e'*40
        self.bid = 'a'*32
        manifest = dict(schema=1, baseline_id=self.bid, kind='partial', workspace_layout='git',
                        git_xml=dict(commit=self.commit), cache_generation=state['generation'],
                        cf_sha256=state['cf_sha256'], **{k:state[k] for k in shared._IDENTITY})
        baseline.activate(self.fixture.cache, baseline.git_pointer(manifest))
        self.settings = dict(cache_directory=self.directory, shared_native_directory=self.pool,
                             environment_sync=dict(source_directory=self.root/'src'))
        return cf

    def finish(self, ready=True):
        from crs_tools.workspace import sync as agent_sync
        result = dict(commit=self.commit)
        agent_sync.finish_workspace(self.settings, result, self.bid, ready)
        return result.get('temporary_cf_cleanup')

    def test_sync_retry_and_explicit_request_during_interruption(self):
        cf = self.temporary()
        self.assertIsNone(self.finish(ready=False))
        self.assertTrue(cf.is_file())
        self.assertFalse(self.refresh(materialize=True)['assembled'])
        self.assertNotIn('temporary_cf', self.pointer())
        self.assertIsNone(self.finish())
        self.assertTrue(cf.is_file())

    def test_sync_releases_only_marked_instance_and_is_idempotent(self):
        cf = self.temporary()
        size = cf.stat().st_size
        self.assertEqual(self.finish(), dict(status='removed', removed=1, bytes_removed=size))
        self.assertFalse(cf.exists())
        self.assertNotIn('temporary_cf', self.pointer())
        self.assertIsNone(self.finish())
        self.assertTrue(self.refresh(materialize=True, temporary_cf=True)['assembled'])
        self.assertIn('temporary_cf', self.pointer())
        self.assertEqual(self.finish()['removed'], 1)

    def test_no_removal_after_replacement_or_with_another_link(self):
        cf = self.temporary()
        link = self.root/'link.cf'
        os.link(cf, link)
        self.assertEqual(self.finish()['status'], 'deferred')
        self.assertTrue(cf.exists())
        link.unlink()
        replacement = self.root/'replacement.cf'
        replacement.write_bytes(cf.read_bytes())
        replacement.replace(cf)
        self.assertEqual(self.finish()['reason'], 'cf_replaced')
        self.assertTrue(cf.exists())

    def test_corrupt_blob_preserves_temporary_cf(self):
        cf = self.temporary()
        with shared.database(self.store.path, write=True) as db:
            db.execute("UPDATE chunks SET data=X'00' WHERE blob=(SELECT blob FROM records WHERE name=?)", (OTHER,))
        self.assertEqual(self.finish()['status'], 'deferred')
        self.assertTrue(cf.exists())
        self.assertIn('temporary_cf', self.pointer())

    def test_interrupted_pointer_cleanup_completes_without_rebuilding_cf(self):
        cf = self.temporary()
        with mock.patch.object(cache.Cache, 'write_pointer', side_effect=OSError('interrupted')):
            self.assertEqual(self.finish()['status'], 'deferred')
        self.assertFalse(cf.exists())
        self.assertEqual(self.finish()['bytes_removed'], 0)
        self.assertNotIn('temporary_cf', self.pointer())
        self.assertFalse(cf.exists())

    def test_pending_receipt_and_mismatched_commit_keep_the_cf(self):
        cf = self.temporary()
        with mock.patch.object(baseline, 'retained_inputs',
                               return_value=baseline.RetainedInputs({self.bid}, set())):
            self.assertEqual(self.finish()['reason'], 'pending_receipt')
        self.commit = 'f'*40
        self.assertEqual(self.finish()['reason'], 'baseline_changed')
        self.assertTrue(cf.is_file())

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
