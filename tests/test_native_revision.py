"""Intermediate native contexts over an isolated, read-only SQLite head."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from uuid import uuid4

import test_repository_cache as fx
from crs_tools.cache import repository_cache, shared_native
from crs_tools.changes.native_history import History
from crs_tools.formats import native_metadata as n
from crs_tools.metadata import metadata_identifiers as mi, metadata_structure
from crs_tools.repository import cf_versions, metadata_context
from crs_tools.workspace import complete_delta, complete_history, native_checkpoint as cp
from crs_tools.workspace import native_revision as nr

ROOT, OWNER, FORM = fx.ROOT, fx.CHILD, fx.OTHER
STREAM = FORM+'.0'


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.store = shared_native.SharedCache(self.folder/'cache',self.folder/'pool')
        self.versions = {k:str(uuid4()) for k in range(1,6)}
        self.rows = {k:[] for k in self.versions}
        self.inputs = {}
        self.calls = []
        self.history = History(Mock(platform='8.5.1.1529'),self.folder)
        self.history.objects = Mock(side_effect=lambda number, **kw:self.rows[number])
        self.history.versions = lambda *a,**kw:[dict(number=k,id=v) for k,v in self.versions.items()]
        self.family = metadata_structure.bound_class_id(
            dict(kind='Form',parent_id=OWNER),{OWNER:dict(kind='Catalog')})
        self.provider = str(uuid4())
        self.stream_version = str(uuid4())
        self.catalog(1,'A')
        self.put(1,FORM,OWNER,b'form body',streams={STREAM:b'original form'})
        self.stream_version = str(uuid4())
        self.catalog(2,'B')
        self.put(3,FORM,OWNER,b'form body',streams={STREAM:b'edited form'})
        self.catalog(4,'C',provider=str(uuid4()))
        self.put(1,ROOT,n.ZERO,b'unchanged configuration')
        self.inputs[1,ROOT][0][0][12] = metadata_context.children_row({mi.class_id('Catalog'):[OWNER]})
        self.image = dict(root=n.text_bytes([[n.atom(2),n.atom(ROOT)]]),version=b'{1,0}')
        objects = {}
        for num,oid in [(1,ROOT),(4,OWNER),(3,FORM)]:
            docs,body,streams = self.inputs[num,oid]
            objects[oid] = repository_cache.record_descriptor(docs[0])
            self.image[oid] = body
            self.image.update(streams)
        self.image['versions'] = fx.s.text_bytes([[n.atom(1),n.atom(len(self.image)+2)]+[
            v for key in (*self.image,'versions','') for v in (n.atom(key,True),n.atom(fx.OLD))]])
        self.image['versions'] = repository_cache.service_versions(self.image,objects)
        self.store.publish(self.image,dict(objects=objects,root_id=ROOT,platform='8.5.1.1529',
                            repository_id=fx.REPO,repository_version=self.versions[4],repository_number=4))
        self.state = self.store.load_metadata()[0]
        self.series = {}
        self.base = dict(platform=self.state['platform'],repository_id=fx.REPO,root_id=ROOT,
                         profile='only',endpoint='local',path='src/cf',number=1,
                         repository_version=self.versions[1])

    def catalog(self, number, name, *, provider=None):
        self.put(number, OWNER, ROOT, n.text_bytes([[n.atom(name,True), n.atom(provider or self.provider),n.atom(FORM)]]))
        self.inputs[number,OWNER][0][0][12] = metadata_context.children_row({self.family:[FORM]})

    def put(self, num, oid, parent, body, *, streams=None, own=None):
        versions = {k:self.stream_version for k in streams or {}}
        docs = fx.docs(oid,parent,self.versions[num],versions)
        if oid == FORM:
            docs[0][2] = n.atom(self.family)
        docs[0][5:7] = [n.atom(num), n.atom(own or num)]
        self.rows[num].append(dict(fx.snapshot_descriptor(oid,docs),deleted=False))
        self.inputs[num,oid] = docs,body,streams or {}

    def records(self, repository, rows, head, folder, streams=None):
        self.assertEqual(head,self.versions[4])
        for oid, row in rows.items():
            key = row['version'],oid
            self.calls.append(key)
            docs,body,files = self.inputs[key]
            yield oid,docs,n.compress(body),{k:n.compress(files[k]) for k in (streams or {}).get(oid,{})}

    def view(self, num, read, mode='complete', *, preceding=None, **options):
        row = dict(number=num,repository_version=self.versions[num],head_number=4,
                   head_version=self.versions[4],series=self.series,prior=dict(self.base,coverage=mode),
                   preceding=preceding or dict(number=num-1,repository_version=self.versions.get(num-1,n.ZERO)))
        live, removed = nr.between(self.history,num-1,num,component='configuration')
        step = nr.read(None,row,self.folder,self.records,self.state,live,stable=False)
        return nr.context(None,self.history,row,self.folder,self.records,self.state,read,step,
                          removed=removed, **options)

    def point(self, mode, reader, *, number=2, with_view=True):
        self.series = dict(identities={i:self.versions[i] for i in range(2,5)})
        if with_view:
            self.view(number,reader,mode)
        before = dict(self.base, kind='cf', coverage=mode, tree='a'*40, files=1, index_sha256='0'*64,
                      number=number-1, repository_version=self.versions[number-1],
                      endpoint='tcp://localhost/test')
        after = dict(before, number=number, repository_version=self.versions[number])
        del after['tree']
        row = dict(after, head_number=4, head_version=self.versions[4], historical=True,
                   series=self.series, preceding=before)
        saved = dict(environment='test', component=after, tree='b'*40, commit='c'*40, baseline_id='base')
        data = dict(native=reader, bodies={OWNER:('stamp',n.compress(self.inputs[2,OWNER][1]))})
        self.series['basis'] = None,data,self.state,self.store
        return row,saved

    def recover(self, row, saved, reader, ref='attempt'):
        self.series = dict(identities=row['series']['identities'])
        cp.remember(dict(row,series=self.series),saved,ref)
        previous = dict(saved['component'],tree=saved['tree'])
        next_row = dict(row,series=self.series,number=previous['number']+1,preceding=previous)
        self.restored_bodies = nr.resume(next_row,self.state,reader)
        return self.series.get('native_view')

    def test_selective_stream_receipt_preserves_descriptor_and_matches_token(self):
        from crs_tools.repository import repository_metadata
        version = self.stream_version
        docs = fx.docs(FORM,OWNER,self.versions[3],{STREAM:version})
        selected = {STREAM:repository_metadata.wire_version(version)}
        entry = [n.atom(STREAM,True),n.atom(version),n.atom(1)]
        reply = [*docs[:2],[n.atom(1),entry]]
        digest = nr.sha256(n.text_bytes(docs)).digest()
        self.assertEqual(nr._receipt_descriptor(reply,selected),digest)
        self.assertNotEqual(nr._receipt_descriptor([reply[0],[n.atom(1)],reply[2]],selected),digest)
        for i,bad in enumerate((n.atom(OWNER+'.7',True),n.atom(str(uuid4())),n.atom(0))):
            changed = list(entry)
            changed[i] = bad
            self.assertIsNone(nr._receipt_descriptor([*docs[:2],[n.atom(1),changed]],selected))
        self.assertIsNone(nr._receipt_descriptor([*docs[:2],[n.atom(2),entry,entry]],selected))

    def test_native_checkpoint_reuses_previous_owner_and_body_in_both_modes(self):
        for mode in ('partial','complete'):
            with self.store.history_reader(self.state,checkpoints=True) as read:
                row,saved = self.point(mode,read)
                cp.save(row,saved,'attempt')
                expected = self.view(3,read,mode)
                expected_bytes = {k:expected(k) for k in expected.state['entries']}
            with self.store.history_reader(self.state) as read:
                self.assertIsNotNone(self.recover(row,saved,read))
                self.calls.clear()
                selected = self.view(3,read,mode)
                self.assertEqual(self.calls,[(3,FORM)])
                self.assertEqual(selected.state,expected.state)
                for k in selected.state['entries']:
                    self.assertEqual(selected(k),expected_bytes[k])
                data = dict(bodies=self.restored_bodies)
                prev = (None,None,None,None,{OWNER:'stamp'})
                bodies = complete_history._previous_bodies(None,None,None,None,None,
                                                           {OWNER:None},{OWNER:None},prev,data)
                self.assertEqual(n.inflate(bodies[OWNER]),self.inputs[2,OWNER][1])
                self.series = {}
                self.calls.clear()
                self.view(3,read,mode)
                self.assertIn((2,OWNER),self.calls)
        self.assertEqual(self.store.load_metadata()[0],self.state)

    def test_no_context_for_module_and_independent_saved_bodies(self):
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,saved = self.point('complete',read,with_view=False)
            cp.save(row,saved,'attempt')
            self.assertIsNone(self.recover(row,saved,read))
            self.assertEqual(self.restored_bodies[OWNER][0],'stamp')
            row['series']['basis'][1].clear()
            saved.pop('native')
            cp.save(row,saved,'attempt')
            self.assertNotIn('native',saved)
            self.assertFalse(self.calls)

    def test_native_point_rejects_spliced_attempt_context_and_corruption(self):
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,saved = self.point('partial',read)
            cp.save(row,saved,'attempt')
            link = saved['native']
            self.assertIsNone(self.recover(row,saved,read,'other'))
            for field in ('environment','commit','baseline_id','tree'):
                self.assertIsNone(self.recover(row,dict(saved,**{field:'other'}),read))
            for field in ('tree','root_id','platform','repository_id','coverage','profile','number'):
                before = dict(row['preceding'],**{field:'other'})
                self.assertIsNone(self.recover(dict(row,preceding=before),saved,read))
            for ids in ({2:self.versions[2],4:self.versions[4]},dict(row['series']['identities'])):
                if 3 in ids:
                    ids[3] = str(uuid4())
                self.assertIsNone(self.recover(dict(row,series=dict(identities=ids)),saved,read))
            self.assertIsNone(self.recover(row,dict(saved,native=dict(link,sha256='0'*64)),read))
            for stmt in ("UPDATE history_points SET manifest=x'00'",
                         "DELETE FROM history_parts", "UPDATE chunks SET data=x'00' WHERE blob IN "
                         "(SELECT blob FROM history_parts WHERE name=?)"):
                clone = dict(saved)
                cp.save(row,clone,'attempt')
                with shared_native.database(self.store.path,write=True) as db:
                    db.execute(stmt,(OWNER,) if '?' in stmt else ())
                self.assertIsNone(self.recover(row,clone,read))
                self.assertFalse(self.restored_bodies)

    def test_generation_change_and_gc_do_not_rebind_or_collect_a_point(self):
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,saved = self.point('complete',read)
            cp.save(row,saved,'attempt')
            other = dict(saved)
            cp.save(row,other,'second')
            self.assertNotEqual(saved['native']['id'],other['native']['id'])
            with shared_native.database(self.store.path,write=True) as db:
                shared_native._collect(db)
                total, unique = db.execute('SELECT count(*), count(DISTINCT blob) FROM history_parts').fetchone()
                self.assertGreater(unique,0)
                self.assertEqual(total,unique*2)
            self.assertIsNotNone(self.recover(row,saved,read))
            self.assertIsNotNone(self.recover(row,other,read,'second'))
        new_store = shared_native.SharedCache(self.folder/'independent',self.folder/'pool')
        new_store.publish(self.image,self.state)
        with new_store.history_reader(new_store.load_metadata()[0]) as read:
            self.assertIsNone(self.recover(row,saved,read))
        generation = self.state['generation']
        self.store.publish_delta(None,self.state,self.state['entries'],{},set(),None)
        self.state = self.store.load_metadata()[0]
        self.assertNotEqual(self.state['generation'],generation)
        with self.store.history_reader(self.state) as read:
            self.assertIsNone(self.recover(row,saved,read))

    def test_crash_between_sqlite_and_git_preserves_previous_point(self):
        from crs_tools.workspace import environment_resume, history_git, git_baseline
        from unittest.mock import patch
        git = git_baseline.Git(self.folder/'xml.git')
        git.initialize()
        raw = f'<Metadata><Configuration uuid="{ROOT}"/></Metadata>'.encode()
        base = git.tree({'Configuration.xml':raw})
        config = dict(environment='test',document=dict(repositories={'only':dict(
            platform=self.base['platform'],url='tcp://localhost/test')}))
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,_ = self.point('complete',read)
            row['preceding']['tree'] = base
            for crash in (False,True):
                exports = environment_resume.Exports(git,config,'c'*40)
                def save():
                    with history_git.HistoryGit(git) as stream:
                        self.series['git_history'] = stream
                        view = stream.project(base,{})
                        source = git_baseline.component(profile='only',endpoint=row['endpoint'],binding=row,
                            number=2,directory=view,files=git_baseline.Tree(git,base).inventory(),coverage='complete')
                        if crash:
                            with patch.object(stream,'checkpoint',side_effect=RuntimeError('stop')):
                                exports.save(row,source,{},row['preceding'],None)
                        else:
                            exports.save(row,source,{},row['preceding'],None)
                if crash:
                    with self.assertRaisesRegex(RuntimeError,'stop'):
                        save()
                else:
                    save()
        exports = environment_resume.Exports(git,config,'c'*40)
        self.assertEqual(len(exports.refs),1)
        self.series = dict(identities=row['series']['identities'],git_history=object())
        (meta,tree,_),_ = exports.restore(dict(row,series=self.series))
        with self.store.history_reader(self.state) as read:
            self.calls.clear()
            self.view(3,read,preceding=dict(meta,tree=tree.oid))
            self.assertEqual(self.calls,[(3,FORM)])
            self.assertEqual(self.series['native_view'](OWNER)[1],self.inputs[2,OWNER][1])
        self.assertIsNone(git.head())

    def test_selected_owner_form_and_type_after_restart(self):
        original = self.state['generation']
        for mode in ('partial','complete'):
            with self.subTest(mode=mode), self.store.history_reader(self.state) as read:
                self.series = dict(identities=self.versions.copy())
                self.calls.clear()
                initial = self.view(1,read,mode)
                self.assertIn(b'"A"',initial(OWNER)[1])
                self.assertEqual(initial(STREAM)[1],b'original form')
                selected = self.view(2,read,mode)
                self.assertEqual(selected(OWNER)[1],self.inputs[2,OWNER][1])
                current = self.view(3,read,mode)
                self.assertEqual(self.calls.count((2,OWNER)),1)
                self.assertEqual(current(STREAM)[1],b'edited form')
                self.assertEqual(current(ROOT)[1],b'unchanged configuration')
                self.assertIn(self.provider.encode(),current(OWNER)[1])
                self.assertIn(b'"B"',current(OWNER)[1])
                self.assertEqual(current.state['objects'][FORM]['parent_id'],OWNER)
                self.assertEqual(set(current.packed),{OWNER})
                self.assertEqual(read(OWNER)[1],self.inputs[4,OWNER][1])
                self.assertNotIn(self.provider.encode(),read(OWNER)[1])
                self.series = {}
                resumed = self.view(3,read,mode)
                self.assertEqual(resumed.state,current.state)
                self.assertEqual(resumed(OWNER),current(OWNER))
        self.assertEqual(self.store.load_metadata()[0]['generation'],original)
        self.assertFalse(list(self.folder.rglob('*.cf')))

    def test_reverse_one_receipt_uses_earlier_stream_and_keeps_selected_view(self):
        with self.store.history_reader(self.state) as read:
            current = self.view(3,read)
            row = dict(number=3,repository_version=self.versions[3],head_version=self.versions[4],
                       preceding=dict(number=2,repository_version=self.versions[2]))
            prior = nr.predecessor(None,self.history,row,self.folder,self.records,current)
            for name in ('root','version'):
                self.assertEqual(prior.fragment_record(name)[1], self.image[name])
            self.assertEqual(prior.fragment_record(STREAM)[1], b'original form')
            with self.assertRaisesRegex(ValueError, 'absent'):
                prior.fragment_record('versions')
            self.assertEqual(prior(STREAM)[1],b'original form')
            self.assertEqual(prior(OWNER)[1],self.inputs[2,OWNER][1])
            self.assertEqual(current(STREAM)[1],b'edited form')
            self.assertIs(self.series['native_view'],current)
            row['preceding']['number'] = 1
            with self.assertRaisesRegex(ValueError,'Non-adjacent'):
                nr.predecessor(None,self.history,row,self.folder,self.records,current)

    def test_fragment_rejects_foreign_header_and_root(self):
        with self.store.history_reader(self.state) as read:
            current = self.view(3,read)
            current.reader = lambda key: (b'', b'wrong header')
            with self.assertRaisesRegex(ValueError,'Foreign historical CF header'):
                current.fragment_record('version')
            current.reader = read
            current.state['root_id'] = OWNER
            with self.assertRaisesRegex(ValueError,'root differs'):
                current.fragment_record('root')

    def test_missing_and_foreign_receipts_fail(self):
        with self.store.history_reader(self.state) as read:
            self.history.descriptions_at = Mock(return_value={})
            with self.assertRaisesRegex(ValueError,'Missing prior'):
                self.view(3,read)
            self.base['repository_id'] = 'another'
            with self.assertRaisesRegex(ValueError,'pinned'):
                self.view(3,read)

    def test_swapped_version_and_incomplete_interval(self):
        with self.store.history_reader(self.state) as read:
            for plan in ({3:self.versions[4],4:self.versions[3]}, {4:self.versions[4]}):
                self.series = dict(identities=plan)
                with self.assertRaisesRegex(ValueError,'sequence'):
                    self.view(3,read)
            self.series = dict(identities=self.versions.copy())
            self.rows[4][0]['local'] = '0'*40
            with self.assertRaisesRegex(ValueError,'pinned head'):
                self.view(3,read)

    def test_recover_form_and_its_edits_after_later_deletion(self):
        # A later deletion must not prevent an earlier reader from seeing the form.
        self.rows[4].append(dict(id=FORM,version=4,own_version=3,deleted=True))
        self.inputs[4,OWNER][0][0][12] = [n.atom(0)]
        self.state['objects'].pop(FORM)
        for key in (FORM,STREAM):
            self.state['entries'].pop(key)
            self.state['packed_entries'].pop(key)
            self.image.pop(key)
        self.image['versions'] = repository_cache.service_versions(self.image,self.state['objects'])
        self.store = shared_native.SharedCache(self.folder/'second',self.folder/'pool')
        self.store.publish(self.image,self.state)
        self.state = self.store.load_metadata()[0]
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,saved = self.point('partial',read)
            cp.save(row,saved,'attempt')
            old = self.recover(row,saved,read)
            self.assertEqual(old(STREAM)[1],b'original form')
            self.assertEqual(old(FORM)[1],b'form body')
            current = self.view(3,read)
            self.assertEqual(current(STREAM)[1],b'edited form')
            self.assertNotIn(FORM,read.state['objects'])

    def owner_body(self, *children, owner=OWNER, name='B'):
        identity = [n.atom(3), [n.atom(1), n.atom(0), n.atom(owner)], n.atom(name, True)]
        return n.text_bytes([[identity, *metadata_context.children_row({self.family:children})]])

    def test_short_registration_uses_selected_body_in_either_direction(self):
        for number, name in ((1,'A'), (2,'B')):
            docs, _, ext = self.inputs[number,OWNER]
            docs[0][12] = [n.atom(0)]
            self.inputs[number,OWNER] = docs, self.owner_body(FORM, name=name), ext
        with self.store.history_reader(self.state) as read:
            for mode in ('partial','complete'):
                with self.subTest(mode=mode):
                    self.series = {}
                    view = self.view(2,read,mode)
                    row = dict(number=2, preceding=self.base, repository_version=self.versions[2],
                               head_version=self.versions[4])
                    prior = nr.predecessor(None,self.history,row,self.folder,self.records,view)
                    self.assertEqual(prior(OWNER)[1],self.inputs[1,OWNER][1])
                    self.assertEqual(view(OWNER)[1],self.inputs[2,OWNER][1])
                    self.assertEqual(self.view(3,read,mode)(OWNER)[1],view(OWNER)[1])

    def test_subset_needs_exact_verified_collection(self):
        other = str(uuid4())
        objects = dict(self.state['objects'])
        objects[other] = dict(objects[FORM],externals={})
        body = self.owner_body(FORM,other)
        base = dict(self.state, entries={OWNER:cf_versions.digest(body)})
        read = Mock(return_value=(n.compress(body),body))

        def verify(ids, values=None):
            return nr._validate(objects,{OWNER:ids},ROOT,base=base,reader=read,
                                values={} if values is None else values)

        first, second = (FORM,self.family), (other,self.family)
        self.assertIn(FORM,verify([first,second]))
        for bad in ([first,first], [(FORM,fx.OLD)], [(ROOT,self.family)], [first,(fx.OLD,self.family)]):
            with self.assertRaisesRegex(ValueError,'registrations'):
                verify(bad)
        read.assert_not_called()
        self.assertIn(other,verify([second]))
        read.assert_called_once_with(OWNER)
        for wrong in (self.owner_body(FORM), self.owner_body(FORM,other,owner=fx.OLD),
                      self.owner_body(FORM,other,fx.OLD), self.owner_body(FORM,FORM)):
            with self.assertRaisesRegex(ValueError,'registrations'):
                verify([first],{OWNER:n.compress(wrong)})
        read.assert_called_once_with(OWNER)
        read.return_value = None,self.owner_body(FORM,other,name='Foreign')
        with self.assertRaisesRegex(ValueError,'registration body'):
            verify([first])
        objects[other] = dict(objects[other],parent_id=ROOT)
        with self.assertRaisesRegex(ValueError,'registrations'):
            verify([second])

    def test_private_corruption_and_bad_registration_fail(self):
        with self.store.history_reader(self.state) as read:
            v = self.view(2,read)
            v.packed[OWNER] = n.compress(b'C')
            with self.assertRaisesRegex(ValueError,'Damaged private'):
                self.view(3,read)
            self.series = {}
            self.inputs[2,OWNER][0][0][12] = [n.atom(0)]
            with self.assertRaisesRegex(ValueError,'registrations'):
                self.view(3,read)

    def test_rejected_view_and_missing_bytes_never_reuse_the_head(self):
        with self.store.history_reader(self.state) as read:
            with self.assertRaisesRegex(ValueError,'inventory mismatch'):
                self.view(2,read,verify=Mock(side_effect=ValueError('inventory mismatch')))
            self.assertNotIn('native_view',self.series)
            view = self.view(2,read)
            del view.packed[OWNER]
            with self.assertRaisesRegex(ValueError,'Missing private'):
                view(OWNER)
            with self.assertRaisesRegex(ValueError,'Incomplete private'):
                self.view(3,read)
            self.base['profile'] = 'other'
            with self.assertRaisesRegex(ValueError,'environment'):
                self.view(3,read)

    def test_complete_inventory_checks_dependencies_at_form_revision(self):
        expected = cf_versions.expected_versions(self.state)
        with self.store.history_reader(self.state) as read:
            def verify(state):
                complete_delta.check_inventory(expected,state,set())
            with self.assertRaisesRegex(ValueError,'inventory'):
                self.view(3,read,verify=verify)
            self.assertNotIn('native_view',self.series)
            expected[OWNER] = self.rows[2][0]['local']
            view = self.view(3,read,verify=verify)
            self.assertIn(b'"B"',view(OWNER)[1])

    def test_created_then_changed_is_absent_before_creation(self):
        self.rows[3] = [dict(id=FORM,version=3,own_version=1,deleted=False)]
        self.rows[4] = [dict(id=FORM,version=4,own_version=2,deleted=False)]
        self.history.descriptions_at = Mock(side_effect=AssertionError('No earlier descriptor'))
        for kind in ('configuration','extension'):
            self.assertEqual(nr.between(self.history,4,2,component=kind),({}, {FORM}))

    def test_reverse_membership_checks_parent(self):
        # The older owner has no form. Both the registration and the stream disappear.
        self.rows[4].append(dict(self.rows[3][0],version=4,own_version=1))
        self.rows[3] = []
        self.inputs[2,OWNER][0][0][12] = [n.atom(0)]
        with self.store.history_reader(self.state,checkpoints=True) as read:
            row,saved = self.point('complete',read,number=3)
            cp.save(row,saved,'attempt')
            old = self.recover(row,saved,read)
            self.assertNotIn(FORM,old.state['objects'])
            with self.assertRaisesRegex(ValueError,'absent'):
                old(STREAM)
            self.series = {}
            self.rows[4] = self.rows[4][1:]
            with self.assertRaisesRegex(ValueError,'parent registration'):
                self.view(3,read)
