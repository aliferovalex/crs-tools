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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.exports import export_snapshot
from crs_tools.build import ibcmd_backend
from crs_tools.exports import partial_baseline
from crs_tools.workspace import partial_delta
from crs_tools.exports import partial_delta_export as scoped
from crs_tools.changes import partial_refresh
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.workspace.environment_export import partial_component
from crs_tools.cache import repository_cache as native
from crs_tools.runtime import resource_limits


class SelectionTests(unittest.TestCase):
    def test_pinned_rights_projection_requires_an_exact_unchanged_selector(self):
        from crs_tools.workspace import git_baseline
        from crs_tools.changes import partial_role_rights as rights
        from crs_tools.workspace.git_repository import Git
        tag = rights.RIGHTS_TAG[1:-1]
        raw = (f'<Rights xmlns="{tag}"><object><name>Catalog.Items.Attribute.ПолеА</name>'
               '</object></Rights>').encode()
        path = 'Roles/Reader/Ext/Rights.xml'
        edits = {'Catalog.Items.Attribute.ПолеА':'Catalog.Items.Attribute.ПолеБ'}
        key = 'role' + rights.RIGHTS_STREAM
        data = dict(files={path:dict(owner_ids=['role'],bytes=len(raw),sha256=native.digest(raw))},
                    entries={key:dict(outputs=[path],owner_id='role',status='supported')})
        def read(k):
            self.assertEqual(k, key)
            return None,b'original'
        with tempfile.TemporaryDirectory() as work:
            git = Git(Path(work)/'xml.git')
            git.initialize()
            source = git_baseline.Tree(git,git.tree({path:raw}))
            def project(src, new=read):
                return scoped.dependent_files(data, src, edits, {}, set(), read, new)
            expected = raw.replace('ПолеА'.encode(),'ПолеБ'.encode())
            proofs = {}
            self.assertEqual(scoped.dependent_files(data, source, edits, {}, set(), read, read, proofs),
                             {path:expected})
            self.assertEqual(proofs[path], (native.digest(raw), native.digest(expected),
                                             sorted(edits.keys() | set(edits.values()))))
            with self.assertRaisesRegex(ValueError,'role stream'):
                project(source,lambda k:(None,b'changed'))
            other = git_baseline.Tree(git,git.tree({'Other.xml':raw}))
            with self.assertRaisesRegex(ValueError,'Unverified dependency'):
                project(other)
            with self.assertRaisesRegex(ValueError,'Unverified occurrence'):
                rights.project_selectors(raw.replace(b'</object>', '<note>ПолеА</note></object>'.encode()),
                                         edits,{'ПолеА'})

    def test_role_byte_ranges_respect_namespace_collisions_and_xml_boundaries(self):
        from crs_tools.changes import partial_role_rights as rights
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

    def test_inline_rename_keeps_identity_and_parent(self):
        from xml.etree import ElementTree as ET
        owner, child = str(uuid.uuid4()), str(uuid.uuid4())
        def node(name, identity=child):
            return ET.fromstring(f'<Catalog xmlns="{partial_baseline.Q[1:-1]}" uuid="{owner}">'
                '<Properties><Name>Items</Name></Properties><ChildObjects>'
                f'<Attribute uuid="{identity}"><Properties><Name>{name}</Name></Properties></Attribute>'
                '</ChildObjects></Catalog>')
        data = dict(root_id='root',objects={owner:dict(parent_id='root',definition=dict(kind='Catalog',name='Items'))})
        self.assertEqual(scoped.inline_renames(data,owner,node('Old'),node('New')),
                         {'Catalog.Items.Attribute.Old':'Catalog.Items.Attribute.New'})
        with self.assertRaises(ValueError):
            scoped.inline_renames(data,owner,node('Old'),node('New',str(uuid.uuid4())))

    def test_external_record_cannot_change_owner(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        previous = {oid:dict(parent_id='',class_id='class',externals={}) for oid in ('root','old')}
        previous['old']['externals']['stream'] = 'v1'
        current = copy.deepcopy(previous)
        current['root']['externals'] = current['old'].pop('externals')
        current['old']['externals'] = {}
        for remove in (False, True):
            if remove:
                del current['old']
            with self.assertRaisesRegex(ValueError, 'stream ownership'):
                inventory.owners(previous, current, 'root', {'stream':dict(owner_id='old')})

    def test_compact_root_proves_reorder_with_new_and_existing_collections(self):
        from crs_tools.changes import partial_delta_inventory as inventory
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
                lambda oid:(None,b'old'),lambda oid:(None,b'new'),{'root'},{},None,{'doc'},set(),{'root'}, compiler_factory=ibcmd_backend.Compiler)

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
                mock.patch('crs_tools.changes.xml_metadata_references.read', return_value=([], types)):
            self.assertEqual(scoped.providers(self.data, ['A.xml'], None), {'a'})
            types.add('cfg:UnknownPlatformType')
            with self.assertRaisesRegex(ValueError, 'Unsupported metadata reference type'):
                scoped.providers(self.data, ['A.xml'], None)

    def test_generated_type_resolves_xml_class_of_its_owner(self):
        self.data.update(root_id='root')
        self.data['objects']['a'].update(parent_id='root', definition=dict(kind='ChartOfCharacteristicTypes',name='Items'))
        for token in ('cfg:ChartOfCharacteristicTypesRef.Items', 'cfg:Characteristic.Items'):
            with mock.patch('crs_tools.changes.xml_metadata_references.read', return_value=([], {token})):
                self.assertEqual(scoped.xml_providers(self.data,[b'<doc/>']), {'a'})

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

    def start(self, with_module=False, *, git_export=None):
        if with_module:
            self.original = self.compile(self.base, {self.module: lambda _: b'// previous\r\n'})
            self.original['versions'] = native.service_versions(self.original, self.state['objects'])
        published = self.cache.publish(self.original, self.state)
        layout = (dict(workspace_layout='git', git_export=git_export) if git_export
                  else dict(working_directory=str(self.working)))
        self.first = baseline.initialize(dict(self.config, executable=self.executable,
            allow_partial=True, generation=published['generation'], **layout))
        self.source = self.cache.directory / 'baselines' / self.first['baseline_id'] / 'xml'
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

    def structural_pair(self, *, git_export=None):
        # Remove unrelated resources referring to the form before making the fixture.
        from crs_tools.metadata import native_collections
        root = self.state['root_id']
        for k in self.state['objects'][root]['externals']:
            del self.original[k]
        self.state['objects'][root]['externals'] = {}
        self.original['versions'] = native.service_versions(self.original,self.state['objects'])
        self.start(git_export=git_export)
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

    def assert_oracle(self, result, projection=None):
        oracle = self.work / uuid.uuid4().hex
        self.driver.export_configuration(self.next['base_cf'],oracle,self.platform,allow_partial=True)
        folder = self.cache.directory / 'baselines' / result['baseline_id']
        target = projection or folder / 'xml'
        rows = partial_baseline.verify(folder, result, all_files=True)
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

    def test_git_structural_delta_preserves_conflict_and_replays_both_trees(self):
        from crs_tools.workspace import sync as agent_sync
        from crs_tools.agent import cli as agent_cli
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.workspace import environment_sources
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace.git_repository import Git

        cache = self.cache.directory
        src = self.work/'src'
        sync = dict(environment='test', git_directory=self.work/'xml.git', source_directory=src)
        endpoint = 'tcp://localhost/test'
        sync.update(components={'src/cf':'test'}, document=dict(repositories={
            'test':dict(url=endpoint, platform=self.platform)}))
        self.config['environment_sync'] = sync
        oid = self.structural_pair(git_export=sync)
        git = Git(sync['git_directory'], 'storage/test')

        def publish(number, *, evidence=None):
            header = baseline.header(cache)
            def probe(profile, prior):
                return dict(number=number, repository_id=header['repository_id'],
                            repository_version=header['repository_version'])
            def export(row, folder):
                return partial_component(cache/'baselines'/header['baseline_id'], binding=header,
                    profile='test', endpoint=endpoint, number=number), {}
            pin = header if evidence is None else dict(header, git_xml=dict(header['git_xml'], removal_sha256=evidence))
            return agent_sync.synchronize(sync, dict(dry_run=False), probe, export, agent_cli.CLIError,
                                          prepare_main=lambda target:pin)

        environment_sources.refresh(sync, self.config, publish(1))
        first = git_baseline.Source(baseline.header(cache))
        original = first.blob(self.form)
        local = src/'cf'/self.form
        self.assertEqual(local.read_bytes(), original)
        local.write_bytes(b'local edits')
        drop = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertIn(self.form, drop['changed_files'])
        head = git.head()
        # A newer version arrives after staging, before publication.
        self.small['repository_version'] = str(uuid.uuid4())
        self.next = self.cache.publish(cf_records.read_cf(self.next['base_cf']), self.small)
        self.repository.session.version.return_value = self.small['repository_version']

        def pending_trees():
            return git.execute('for-each-ref', '--format=%(refname)', 'refs/crs/xml-trees/').stdout.decode().splitlines()

        original_ref = 'refs/crs/xml-trees/' + drop['baseline_id']
        self.assertEqual(pending_trees(), [original_ref])
        stale = baseline.header(cache)
        stale['git_xml'].pop('removal_sha256')
        before = partial_baseline.verify(cache/'baselines'/stale['baseline_id'], stale)['files']
        with self.assertRaisesRegex(ValueError, 'Invalid pending deletion evidence'):
            git_baseline._publication_base(stale, before, before, set())
        with mock.patch.object(baseline_publication, 'publish', side_effect=OSError('pointer failed')), \
                self.assertRaisesRegex(OSError, 'pointer failed'):
            baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertEqual(pending_trees(), [original_ref])
        newer = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertEqual(pending_trees(), ['refs/crs/xml-trees/' + newer['baseline_id']])
        self.assertEqual(newer['changed_files'], [])
        with self.assertRaisesRegex(ValueError, 'confirmed deletion'):
            publish(3, evidence=drop['git_xml']['removal_sha256'])
        self.assertEqual(git.head(), head)
        pending = publish(3)
        self.assertEqual(pending['resumed_components'], ['src/cf'])
        with self.assertRaisesRegex(ValueError, 'edited RLM file'):
            environment_sources.refresh(sync, self.config, pending)
        self.assertEqual(local.read_bytes(), b'local edits')
        self.assertEqual(json.loads((src/'.crs-sources.json').read_bytes())['status'], 'pending')
        local.write_bytes(original)
        report = environment_sources.refresh(sync, self.config, pending)
        deleted = baseline.header(cache)
        self.assertFalse(local.exists())
        self.assertNotIn(oid, self.assert_oracle(deleted, src/'cf')['objects'])
        missing = self.data['files'].keys() - git.files(pending['commit']+':src/cf').keys()
        self.assertIn(self.form, missing)
        self.assertEqual(report['path_counts']['src/cf']['removed'], len(missing))

        self.next = self.cache.publish(self.original, self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        add = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertIn(self.form, add['changed_files'])
        report = environment_sources.refresh(sync, self.config, publish(4))
        self.assertEqual(report['path_counts']['src/cf']['added'], len(missing))
        self.assertIn(oid, self.assert_oracle(baseline.header(cache), src/'cf')['objects'])
        self.assertEqual(first.blob(self.form), original)
        self.assertNotIn(self.form, git_baseline.Source(deleted).inventory())
        self.assertEqual(pending_trees(), [])
        self.assertFalse((cache/'baselines').exists())

    def test_existing_owner_loses_and_regains_one_command_stream(self):
        self.start()
        oid, = [oid for oid, row in self.data['objects'].items() if row['definition']['kind']=='Catalog']
        key, sibling = sorted(self.state['objects'][oid]['externals'])
        reduced = copy.deepcopy(self.state)
        reduced['repository_version'] = str(uuid.uuid4())
        del reduced['objects'][oid]['externals'][key]
        image = self.original.copy()
        del image[key]
        image['versions'] = native.service_versions(image, reduced['objects'])
        for content, state in ((image, reduced), (self.original, self.state)):
            self.next = self.cache.publish(content, state)
            self.repository.session.version.return_value = state['repository_version']
            result = baseline.initialize_workspace(self.repository, self.params, self.config)
            rows = self.assert_oracle(result)
            expected = state['objects'][oid]['externals']
            self.assertEqual(rows['objects'][oid]['entries'], [oid] + sorted(expected))
            self.assertEqual(rows['entries'][sibling], self.data['entries'][sibling])
            self.assertEqual(key in rows['entries'], key in expected)
            self.assertEqual(rows['objects'][oid]['representation'], 'exported')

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
        with mock.patch.object(baseline_publication, 'publish',side_effect=OSError('publication failed')), self.assertRaises(OSError):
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
        from crs_tools.changes import partial_delta_inventory as inventory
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
        from crs_tools.changes import partial_delta_inventory as inventory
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
