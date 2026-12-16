"""Paired local CF exports; only the independent oracle sees the complete input."""
import base64
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/Сериализация'))
import cf_records
import export_snapshot
import ibcmd_backend
import partial_baseline
import partial_delta
import partial_delta_export as scoped
import partial_refresh
import repository_baseline as baseline
import repository_cache as native
import resource_limits


class SelectionTests(unittest.TestCase):
    def test_role_byte_ranges_respect_namespace_collisions_and_xml_boundaries(self):
        import partial_role_rights as rights
        ns = rights.RIGHTS_TAG[1:-1]
        def apply(body, prefix=''):
            raw = (prefix + f'<Rights xmlns="{ns}">' + body + '</Rights>').encode()
            return rights.project_selectors(raw, {'A.X':'A.Y', 'A.Y':'A.Z'}, {'X','Y'})
        first = '<object><name k=">">A.X</name></object>'
        second = '<object><name>A.Y</name></object>'
        raw = apply(first + second)
        self.assertIn((first.replace('A.X','A.Y') + second.replace('A.Y','A.Z')).encode(),raw)
        for bad in [first + first, second + '<object><name>A.Z</name></object>',
                    first + '<!--X-->', first.replace('A.X','<![CDATA[A.X]]>'),
                    first.replace('A.X','A.<x/>X'), first.replace('<object>', '<object xmlns="unknown">'),
                    first[:-1]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apply(bad)
        with self.assertRaisesRegex(ValueError,'Unsupported role'):
            apply(first, '<!DOCTYPE Rights>')

    def test_compact_root_proves_reorder_with_new_and_existing_collections(self):
        import partial_delta_inventory as inventory
        classes = {r['xml_name']:r['item_class_id'] for r in
                   inventory.metadata_structure.profile('Configuration')['collections']
                   if r['storage']=='stored_name'}
        a,b = classes['Role'],classes['CommonModule']
        left = {a:['r1','r2'],b:['m1','m2']}
        right = {a:['r2','r3','r1'],b:['m2','m1']}
        def records(groups):
            return {key:dict(parent_id='root',class_id=cls) for cls,keys in groups.items() for key in keys}
        def changes(after,compact=True):
            with mock.patch.object(inventory.native_collections,'groups',
                                   side_effect=[('',left,{}),('',after,{})]):
                return inventory.registrations('root','Configuration',b'old',b'new',
                    records(left),records(right),'platform',compact_root=compact)
        plan = changes(right)
        self.assertEqual(plan,{'Role':(left[a],right[a]),'CommonModule':(left[b],right[b])})
        with self.assertRaisesRegex(ValueError,'reorder'):
            changes(right,False)
        for invalid in (['r1','r2'],['r1','r2','r2'],['r1','r2','m1']):
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,'Incomplete'):
                changes({a:invalid,b:right[b]})

    def test_compact_root_cannot_hide_a_property_change_during_reorder(self):
        records = {'doc':dict(parent_id='root'),'module':dict(parent_id='root')}
        with mock.patch.object(scoped.limits,'get',return_value=1), \
                mock.patch.object(scoped.native_collections,'project_root_members',side_effect=[b'a',b'b']), \
                self.assertRaisesRegex(scoped.ProjectionError,'Root properties changed'):
            scoped.project(dict(root_id='root'),dict(objects=records,platform='platform'),records,
                lambda oid:(None,b'old'),lambda oid:(None,b'new'),{'root'},{},None,{'doc'},set(),{'root'})

    def setUp(self):
        self.data = dict(entries={'a':dict(owner_id='a', status='supported', outputs=['A.xml'])},
                         files={'A.xml':dict(owner_ids=['a'])},
                         objects={'a':dict(entries=['a'], definition={'path':'A.xml'})})

    def test_require_unique_producer_including_outside_selection(self):
        self.assertEqual(scoped.selected_outputs(self.data, {'a'}), {'A.xml':'a'})
        self.data['entries']['other'] = dict(outputs=['A.xml'])
        with self.assertRaisesRegex(ValueError, 'Another native record'):
            scoped.selected_outputs(self.data, {'a'})

    def test_platform_type_sets_do_not_require_a_metadata_owner(self):
        self.data.update(root_id='root')
        self.data['objects']['a'].update(parent_id='root', definition=dict(kind='Catalog',name='Items'))
        types = {'cfg:DynamicList', 'cfg:AnyIBRef', 'cfg:CatalogRef.Items'}
        with mock.patch.object(scoped, 'frozen_bytes', return_value=b'<Form/>'), \
                mock.patch('xml_metadata_references.read', return_value=([], types)):
            self.assertEqual(scoped.providers(self.data, ['A.xml'], None), {'a'})
            types.add('cfg:UnknownPlatformType')
            with self.assertRaisesRegex(ValueError, 'Unsupported metadata reference type'):
                scoped.providers(self.data, ['A.xml'], None)

    def test_decline_incomplete_or_shared_records(self):
        for status in ('opaque', 'failed'):
            self.data['entries']['a']['status'] = status
            with self.assertRaisesRegex(ValueError, 'Missing covered'):
                scoped.selected_outputs(self.data, {'a'})
        self.data['entries']['a']['status'] = 'supported'
        self.data['files']['A.xml']['owner_ids'].append('b')
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            scoped.selected_outputs(self.data, {'a'})

    def test_references_from_both_versions_and_nested_owner(self):
        parent, old, new, unused = [str(uuid.uuid4()) for _ in range(4)]
        self.data['root_id'] = 'root'
        self.data['objects']['a']['parent_id'] = parent
        for oid in (parent, old, new, unused):
            self.data['objects'][oid] = dict(parent_id='root')
        read_old = lambda key: (None, old.encode())
        read_new = lambda key: (None, new.upper().encode())
        self.assertEqual(scoped.context(self.data, {'a'}, read_old, read_new),
                         {'a', parent, old, new, 'root'})
        self.data['objects'][parent]['parent_id'] = 'a'
        with self.assertRaisesRegex(ValueError, 'chain'):
            scoped.context(self.data, {'a'}, read_old, read_new)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CoveredWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.working = self.work / 'working'
        self.cache = native.Cache(self.work / 'cache')
        fixture = Path(__file__).parent / 'fixtures' / 'partial_packet_native.json'
        seed = json.loads(fixture.read_bytes())
        self.base = self.work / 'input.cf'
        self.base.write_bytes(base64.b64decode(seed['source_cf']))
        self.original = cf_records.read_cf(self.base)
        root, records, _ = native.inventory(seed['context'])
        self.platform = seed['platform']
        self.state = dict(repository_id=seed['repository_id'], root_id=root, objects=records,
                          repository_version=seed['repository_version'], platform=self.platform)
        self.repository = mock.Mock()
        self.repository.session.platform = self.platform
        self.repository.repository_id.return_value = seed['repository_id']
        self.params = dict(directory=str(self.working), allow_partial=True)
        self.executable = os.environ['CRS_IBCMD_TEST_EXE']
        self.config = dict(cache_directory=str(self.cache.directory), ibcmd=self.executable)
        self.driver = ibcmd_backend.Compiler(dict(compiler=dict(
            backend='ibcmd', executable=self.executable, base_cf=str(self.base))))
        self.driver.__enter__()
        self.addCleanup(self.driver.__exit__, None, None, None)
        self.form = 'CommonForms/CRSAPI_StartPage/Ext/Form.xml'
        self.module = self.form[:-4] + '/Module.bsl'
        self.content = 'ExchangePlans/CRSFormOwnerExchangePlan/Ext/Content.xml'

    def compile(self, source, edits):
        tree = self.work / uuid.uuid4().hex
        self.driver.execute('cf','export',source,tree,'--platform',self.platform,'--index')
        for path, transform in edits.items():
            dest = tree / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            prior = dest.read_bytes() if dest.exists() else b''
            current = transform(prior)
            self.assertNotEqual(prior, current, path)
            dest.write_bytes(current)
        output = tree.with_suffix('.cf')
        self.driver.execute('cf','load',tree,output,'--base',source,'--platform',self.platform)
        return cf_records.read_cf(output)

    def start(self, with_module=False):
        if with_module:
            self.original = self.compile(self.base, {self.module: lambda _: b'// previous\r\n'})
            self.original['versions'] = native.service_versions(self.original, self.state['objects'])
        published = self.cache.publish(self.original, self.state)
        self.first = baseline.initialize(dict(self.config, working_directory=str(self.working),
            executable=self.executable, allow_partial=True, generation=published['generation']))
        self.source = Path(self.first['baseline_directory'])
        self.data = partial_baseline.verify(self.source.parent, self.first)
        self.paths = {row['definition']['kind']:row['definition']['path']
                      for row in self.data['objects'].values() if row['definition']}

    def update(self, edits):
        image = self.compile(self.first['base_cf'], edits)
        self.assertEqual(self.original.keys(), image.keys())
        state = copy.deepcopy(self.state)
        state['repository_version'] = str(uuid.uuid4())
        for oid, obj in state['objects'].items():
            if self.original[oid] != image[oid]:
                obj['local'] = str(uuid.uuid4())
            for key in obj['externals']:
                if self.original[key] != image[key]:
                    obj['externals'][key] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image, state['objects'])
        self.next = self.cache.publish(image, state)
        self.repository.session.version.return_value = state['repository_version']

    def refresh(self):
        self.fragments = []
        exporter = ibcmd_backend.Compiler.export_configuration

        def observe(driver, source, *args, **kwargs):
            self.assertNotIn(Path(source), [Path(self.first['base_cf']), Path(self.next['base_cf'])])
            members = set(cf_records.record_fingerprints(source)[0])
            self.assertLess(members, self.original.keys())
            self.fragments.append(members)
            return exporter(driver, source, *args, **kwargs)

        with mock.patch.object(ibcmd_backend.Compiler, 'export_configuration', observe), \
             mock.patch.object(cf_records, 'read_cf', side_effect=AssertionError('Complete decode')), \
             mock.patch.object(native, 'refresh_delta', side_effect=AssertionError('Extra repository request')), \
             mock.patch.object(baseline, 'initialize', side_effect=AssertionError('Full initialization')):
            return baseline.initialize_workspace(self.repository, self.params, self.config)

    def verify(self, result, paths):
        self.assertEqual(len(self.fragments), 2)
        self.assertEqual(*self.fragments)
        self.assertTrue(result['incremental'])
        destination = Path(result['baseline_directory'])
        oracle = self.work / 'reference'
        self.driver.export_configuration(self.next['base_cf'], oracle, self.platform, allow_partial=True)
        written = {f.relative_to(oracle).as_posix() for f in oracle.rglob('*') if f.is_file()}
        self.assertEqual(written, self.data['files'].keys())
        self.assertEqual(set(result['changed_files']), set(paths) | {'ConfigDumpInfo.xml'})
        for name in written:
            actual = (destination/name).read_bytes()
            reference = (oracle/name).read_bytes()
            if name == 'ConfigDumpInfo.xml':
                self.assertEqual(export_snapshot.version_map({name:actual}),
                                 export_snapshot.version_map({name:reference}))
            else:
                self.assertEqual(actual, reference, name)
            self.assertEqual(os.path.samefile(destination/name, self.source/name),
                             name not in result['changed_files'], name)
        baseline.read(self.cache.directory, verify_all_files=True)
        self.assertTrue(self.refresh()['reused'])
        self.assertFalse(self.fragments)
        self.repository.context_graph.assert_not_called()

    def unchanged(self):
        self.assertEqual(baseline.read(self.cache.directory)['baseline_id'], self.first['baseline_id'])
        partial_baseline.verify_working_directory(self.source.parent, self.working)
        self.assertEqual(list(self.source.parent.parent.iterdir()), [self.source.parent])

    @staticmethod
    def title(raw):
        return raw.replace(b'<AutoCommandBar ', b'<AutoTitle>false</AutoTitle>\r\n\t<AutoCommandBar ')

    @staticmethod
    def comment(raw):
        return re.sub(b'<Comment(?:/>|>.*?</Comment>)', b'<Comment>Updated</Comment>', raw, count=1)

    def test_each_record_reproduces_its_own_outputs(self):
        self.start()
        state, _, cf = self.cache.load_metadata()
        covered = {key for key, row in self.data['entries'].items() if row['outputs']}
        self.assertEqual(len(covered), 13)
        with cf_records.open_cf_records(cf) as read:
            for key in sorted(covered):
                with self.subTest(key=key), tempfile.TemporaryDirectory(dir=self.work) as work:
                    bodies = scoped.context(self.data, {key}, read, read)
                    outputs = scoped.export_fragment(self.driver, Path(work), self.data, state,
                                                     read, state['objects'], bodies, {key})
                    for name, raw in outputs.items():
                        self.assertEqual(raw, (self.source/name).read_bytes(), name)

    def test_multiple_classes_and_shared_context(self):
        self.start()
        self.assertEqual(len(self.paths), 7)
        edits = {path:self.comment for path in self.paths.values()}
        edits[self.content] = lambda raw: raw.replace(b'>Allow<', b'>Deny<')
        edits[self.form] = self.title
        self.update(edits)
        result = self.refresh()
        self.assertEqual(set(result['updated_files']), {'Configuration.xml','ConfigDumpInfo.xml'})
        self.assertFalse(os.path.samefile(self.working/'Configuration.xml', Path(result['baseline_directory'])/'Configuration.xml'))
        self.verify(result, edits)

    def test_exchange_plan_requires_named_references(self):
        self.start()
        edits = {self.content:lambda raw:raw.replace(b'>Allow<', b'>Deny<')}
        self.update(edits)
        owner, = self.data['files'][self.content]['owner_ids']
        with mock.patch.object(scoped, 'context', return_value={self.state['root_id'], owner}), \
                mock.patch.object(scoped,'providers',return_value=set()):
            with self.assertRaises(partial_delta.UnsupportedDelta) as caught:
                self.refresh()
            self.assertIn('reproduce', str(caught.exception))
        self.unchanged()
        result = self.refresh()
        for kind in ('Document', 'Catalog'):
            provider, = self.data['files'][self.paths[kind]]['owner_ids']
            self.assertIn(provider, self.fragments[0])
        self.verify(result, edits)

    def test_form_layout_and_module(self):
        self.start(with_module=True)
        edits = {self.form:self.title, self.module:lambda _:b'// after\r\n'}
        self.update(edits)
        self.verify(self.refresh(), edits)

    def test_form_layout_only_keeps_existing_module(self):
        self.start(with_module=True)
        self.update({self.form:self.title})
        self.verify(self.refresh(), [self.form])

    def test_unrelated_records_stay_out_and_local_edit_blocks_publication(self):
        self.start()
        name = self.paths['Document']
        self.update({name:self.comment})
        (self.working/name).parent.mkdir(parents=True, exist_ok=True)
        (self.working/name).write_bytes(b'local edits')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            self.refresh()
        self.unchanged()
        self.assertEqual((self.working/name).read_bytes(), b'local edits')
        self.assertEqual(len(self.fragments[0]), len(native.SERVICE)+2)

    def test_context_limit_stops_before_export(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        with resource_limits.scope(dict(read_context_bodies=1)), self.assertRaises(partial_delta.UnsupportedDelta):
            self.refresh()
        self.assertFalse(self.fragments)
        self.unchanged()

    def test_mismatched_target_output_rejected(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        coverage = partial_baseline.coverage
        def drift(*a, **kw):
            result = coverage(*a, **kw)
            if len(self.fragments) == 2:
                oid, = self.data['files'][self.paths['Document']]['owner_ids']
                result['entries'][oid]['outputs'].append('Another.xml')
            return result
        with mock.patch.object(partial_baseline,'coverage',side_effect=drift), self.assertRaises(partial_delta.UnsupportedDelta):
            self.refresh()
        self.unchanged()

    def structural_pair(self):
        # Remove unrelated resources referring to the form before making the fixture.
        import native_collections
        root = self.state['root_id']
        for k in self.state['objects'][root]['externals']:
            del self.original[k]
        self.state['objects'][root]['externals'] = {}
        self.original['versions'] = native.service_versions(self.original,self.state['objects'])
        self.start()
        self.small = copy.deepcopy(self.state)
        image = self.original.copy()
        form_id, = self.data['files'][self.form]['owner_ids']
        record = self.small['objects'].pop(form_id)
        for k in (form_id,*record['externals']):
            del image[k]
        image[root] = native_collections.project_root_members(
            image[root],root,self.platform,self.small['objects'])
        self.small['objects'][root]['local'] = str(uuid.uuid4())
        self.small['repository_version'] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image,self.small['objects'])
        self.next = self.cache.publish(image,self.small)
        self.repository.session.version.return_value = self.small['repository_version']
        return form_id

    def assert_oracle(self, result):
        oracle = self.work / uuid.uuid4().hex
        self.driver.export_configuration(self.next['base_cf'],oracle,self.platform,allow_partial=True)
        target = Path(result['baseline_directory'])
        rows = partial_baseline.verify(target.parent, result, all_files=True)
        self.assertEqual(len(rows['files']), result['file_count'])
        self.assertEqual(len(rows['objects']), result['object_count'])
        self.assertEqual(set(rows['files']), {p.relative_to(oracle).as_posix() for p in oracle.rglob('*') if p.is_file()})
        for name in rows['files']:
            reference,actual = (oracle/name).read_bytes(), (target/name).read_bytes()
            if name == 'ConfigDumpInfo.xml':
                self.assertEqual(export_snapshot.version_map({name:reference}),export_snapshot.version_map({name:actual}))
            else:
                self.assertEqual(reference,actual,name)
        return rows

    def test_remove_restore_and_add_from_two_indexed_generations(self):
        oid = self.structural_pair()
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes((self.source/self.form).read_bytes())
        hashed = []
        digest = resource_limits.file_digest
        def monitored(path,*a,**kw):
            if Path(path).name == 'base.cf':
                hashed.append(path)
            return digest(path,*a,**kw)
        with mock.patch.object(resource_limits,'file_digest',monitored), \
                mock.patch.object(cf_records,'record_fingerprints',side_effect=AssertionError('Rebuilt complete index')):
            drop = baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(len(hashed),2)
        self.assertEqual(len(set(hashed)),2)
        self.assertFalse(local.exists())
        self.assertTrue((self.source/self.form).is_file())
        self.assertNotIn(oid,self.assert_oracle(drop)['objects'])
        self.assertIn(self.form,drop['changed_files'])
        self.next = self.cache.publish(self.original,self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        add = baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertIn(oid,self.assert_oracle(add)['objects'])
        self.assertFalse(local.exists())
        self.assertIn(self.form,add['changed_files'])
        self.assertTrue(baseline.initialize_workspace(self.repository,self.params,self.config)['reused'])

    def test_removal_preserves_local_edits_and_reverts_failed_publication(self):
        self.structural_pair()
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes(b'local edits')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),b'local edits')
        self.unchanged()
        original = (self.source/self.form).read_bytes()
        local.write_bytes(original)
        with mock.patch.object(baseline,'publish',side_effect=OSError('publication failed')), self.assertRaises(OSError):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),original)
        self.unchanged()

    def test_tampered_old_index_cannot_hide_entry_changes(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        index = Path(self.first['base_cf']).with_name('repository-state.json')
        index.write_bytes(index.read_bytes()+b' ')
        with self.assertRaises(partial_delta.UnsupportedDelta) as caught:
            self.refresh()
        self.assertIn('index was modified',str(caught.exception.__cause__))
        self.unchanged()

    def test_digest_is_only_reused_inside_operation_and_rechecks_file_identity(self):
        with mock.patch.object(resource_limits,'file_digest',wraps=resource_limits.file_digest) as checked:
            with native.verified_generations() as verify:
                first = native.cf_digest(self.base)
                self.assertEqual(native.cf_digest(self.base),first)
                self.assertEqual(checked.call_count,1)
                self.base.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'generation changed'):
                    verify()
                with self.assertRaisesRegex(ValueError,'generation changed'):
                    native.cf_digest(self.base)
            self.assertNotEqual(native.cf_digest(self.base),first)
            self.assertEqual(checked.call_count,2)

    def test_new_path_cannot_replace_a_local_file(self):
        self.structural_pair()
        baseline.initialize_workspace(self.repository,self.params,self.config)
        self.next = self.cache.publish(self.original,self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes(b'created locally')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),b'created locally')

    def test_compact_registration_round_trip_preserves_original_bytes(self):
        import partial_delta_inventory as inventory
        self.start()
        root = self.state['root_id']
        oid, = self.data['files'][self.paths['Document']]['owner_ids']
        new = str(uuid.uuid4())
        target = dict(self.data['objects'])
        target[new] = dict(definition=dict(name='AnotherDocument',kind='Document'))
        name, raw = inventory.root_xml(self.source,self.data,target,{'Document':([oid],[new,oid])})
        self.assertIn(b'<Document>AnotherDocument</Document>',raw)
        intermediate = self.work/'middle'
        intermediate.mkdir()
        (intermediate/name).write_bytes(raw)
        middle = dict(self.data,objects=target,files={name:dict(bytes=len(raw),sha256=native.digest(raw))})
        _, restored = inventory.root_xml(intermediate,middle,self.data['objects'],{'Document':([new,oid],[oid])})
        self.assertEqual(restored,(self.source/name).read_bytes())
        with self.assertRaisesRegex(ValueError,'native order'):
            inventory.root_xml(intermediate,middle,self.data['objects'],{'Document':([oid,new],[oid])})

    def test_nested_registration_must_match_native_and_xml_children(self):
        import partial_delta_inventory as inventory
        objects = {'parent':dict(parent_id='root',definition=dict(kind='DataProcessor',path='P.xml')),
                   'child':dict(parent_id='parent',class_id='class',definition=dict(kind='Form',name='Main'))}
        xml = b'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><DataProcessor uuid="parent"><ChildObjects><Form>Main</Form></ChildObjects></DataProcessor></MetaDataObject>'
        def check(value):
            inventory.verify_subtrees(objects,set(objects),lambda key:(None,b''),objects,{'P.xml':value},self.platform)
        with mock.patch.object(inventory.native_collections,'groups',return_value=('',{'class':['child']},{})):
            check(xml)
            with self.assertRaisesRegex(ValueError,'native order'):
                check(xml.replace(b'Main',b'Other'))
        with mock.patch.object(inventory.native_collections,'groups',return_value=('',{},{})):
            with self.assertRaisesRegex(ValueError,'nested registration'):
                check(xml)
