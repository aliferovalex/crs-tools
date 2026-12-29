"""Local native generations exercise the public workspace initializer without a repository."""
import copy
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock
import uuid

import test_partial_baseline as fixtures
from crs_tools.agent import cli as agent_cli
from crs_tools.cache import cf_retention
from crs_tools.formats import cf_records
from crs_tools.exports import configuration_export as export
from crs_tools.build import ibcmd_backend
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace import partial_delta
from crs_tools.changes import partial_refresh
from crs_tools.storage import partial_snapshot
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.workspace.environment_export import partial_component
from crs_tools.cache import repository_cache as native


class WorkspaceDeltaTests(unittest.TestCase):
    def setUp(self):
        c = self.case = fixtures.PartialBaselineTests()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.cache = native.Cache(c.cache)
        self.working = Path(c.request['working_directory'])
        self.stream = c.selected + '.0'
        self.module = next(row['outputs'][0] for row in c.rows if row['logical_key'] == self.stream)
        self.image = cf_records.read_cf(c.cf)
        self.image[self.stream] = b'\xef\xbb\xbf// original\r\n'
        self.repository = mock.Mock()
        self.repository.session.platform = c.state['platform']
        self.repository.repository_id.return_value = c.state['repository_id']
        self.repository.session.version.return_value = str(uuid.uuid4())
        self.config = dict(cache_directory=str(c.cache))
        self.params = dict(directory=str(self.working), allow_partial=True)

    def start(self, form=False, dump=False):
        c = self.case
        if not dump:
            (c.xml / 'ConfigDumpInfo.xml').unlink()
            c.report['export']['files_written'] -= 1
        if form:
            self.form = str(uuid.uuid4())
            self.form_key = self.form + '.0'
            self.form_xml = 'CommonForms/Example/Ext/Form.xml'
            self.form_module = 'CommonForms/Example/Ext/Form/Module.bsl'
            version = str(uuid.uuid4())
            c.state['objects'][self.form] = dict(local=version, original=version,
                class_id='07ee8426-87f1-11d5-b99c-0050bae0a95d', parent_id=c.state['root_id'],
                externals={self.form_key: version})
            self.image[self.form] = b'form declaration'
            self.image[self.form_key] = b'{3,{0},"// old"}'
            (c.xml / self.form_module).parent.mkdir(parents=True)
            (c.xml / self.form_module).write_bytes(b'\xef\xbb\xbf// old')
            (c.xml / self.form_xml).write_bytes(b'<Form/>')
            declaration = 'CommonForms/Example.xml'
            (c.xml / declaration).write_text(
                f'<MetaDataObject xmlns="{export.Q[1:-1]}"><Form uuid="{self.form}"/></MetaDataObject>', encoding='utf8')
            for name, outputs in ((self.form, [declaration]), (self.form_key, [self.form_xml, self.form_module])):
                c.rows.append(dict(logical_name=name, logical_key=name, part_count=1,
                                   disposition='supported', outputs=outputs))
            c.recount()
            c.report['export'].update(files_written=c.report['export']['files_written']+3)
            c.report['export']['storage'].update(physical_entries=len(c.rows), logical_entries=len(c.rows))
        self.image['versions'] = native.service_versions(self.image, c.state['objects'])
        cf_records.write_cf(c.cf, self.image)
        c.state['cf_sha256'] = native.digest(c.cf.read_bytes())
        c.initialize()
        c.publish_current_cache()

    def advance(self, *, layout=False, body=False, version_only=False):
        state = copy.deepcopy(self.case.state)
        state['repository_version'] = self.repository.session.version.return_value
        image = self.image.copy()
        if body:
            image[self.case.selected] = b'new body'
        if not version_only:
            image[self.stream] = b'\xef\xbb\xbf// changed\r\n'
        if hasattr(self, 'form'):
            image[self.form_key] = b'{3,{1},"// new"}' if layout else b'{3,{0},"// new"}'
        for oid in [self.case.selected] + ([self.form] if hasattr(self, 'form') else []):
            obj = state['objects'][oid]
            obj['local'] = str(uuid.uuid4())
            obj['externals'][oid+'.0'] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image, state['objects'])
        return self.cache.publish(image, state)

    def run_init(self):
        with mock.patch.object(baseline, 'initialize', side_effect=AssertionError('Full XML export')), \
             mock.patch.object(native, 'refresh', side_effect=AssertionError('Full graph')), \
             mock.patch('crs_tools.compiler.ibcmd_runtime.require', side_effect=AssertionError('Compiler')):
            return baseline.initialize_workspace(self.repository, self.params, self.config)

    def complete_git(self, *, feature=False, hierarchical=False, support=False):
        from crs_tools.repository.cf_versions import expected_versions
        from crs_tools.cache.baseline_state import git_layout
        from xml.etree import ElementTree as ET
        c = self.case
        shutil.copytree(Path(__file__).parent/'fixtures/ibcmd_document/baseline/Constants',
                        c.xml/'Constants', dirs_exist_ok=True)
        if feature:
            from crs_tools.cache import shared_native
            from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS
            from crs_tools.formats.xml_qnames import XR
            root = c.state['objects'][c.state['root_id']]
            nodes = ET.parse(c.xml/'Configuration.xml').iter(XR+'ContainedObject')
            self.key = next(n.findtext(XR+'ObjectId') for n in nodes
                            if n.findtext(XR+'ClassId') == ROOT_FEATURE_CLASS)+'.d'
            if support:
                from crs_tools.exports import partial_vendor_support as vendor
                from crs_tools.formats import native_metadata
                from test_partial_vendor_support import VENDOR, CF_PATH
                self.list_key = self.key[:-1] + '4'
                self.nested = c.state['root_id'] + '.' + VENDOR
                self.list_path = vendor.LIST_PATH
                self.first_list = f'{{6,0,1,{VENDOR},0,{c.state["root_id"]},"1.0","Тест","ТестовыйПоставщик"}}'.encode()
                self.image[self.list_key] = self.first_list
                self.image[self.nested] = native_metadata.compress(c.cf.read_bytes())
                (c.xml/CF_PATH).parent.mkdir(parents=True, exist_ok=True)
                (c.xml/CF_PATH).write_bytes(c.cf.read_bytes())
                (c.xml/self.list_path).write_bytes(self.first_list)
                for key in (self.list_key, self.nested):
                    root['externals'][key] = str(uuid.uuid4())
            root['externals'][self.key] = str(uuid.uuid4())
            self.image[self.key] = b'\xef\xbb\xbf{0,"YQ==","Yg=="}'
            self.image['versions'] = native.service_versions(self.image, c.state['objects'])
        self.cache.publish(self.image, c.state)
        state = self.cache.load_index()
        self.dump = c.xml/'ConfigDumpInfo.xml'
        tree = ET.parse(self.dump)
        for node in tree.iter(export.D+'Metadata'):
            if node.get('id') == self.stream:
                node.set('name', 'Document.CRSAPI_TestDocument.ObjectModule')
        if support:
            ET.SubElement(tree.getroot().find(export.D+'ConfigVersions'), export.D+'Metadata',
                          name='Configuration.Конфигурация.ParentConfigurations', id=self.list_key,
                          configVersion=expected_versions(state)[self.list_key])
        if hierarchical:
            root = tree.getroot()
            stream = next(node for node in root if node.get('id') == self.stream)
            root.remove(stream)
            root.find(export.D+'ConfigVersions').append(stream)
            ET.indent(tree, space='\t')
        def render_dump():
            raw = ET.tostring(tree.getroot(), encoding='utf-8')
            if hierarchical:
                raw = raw.replace(b'ns0:', b'').replace(b'xmlns:ns0=', b'xmlns=')
                raw = raw.replace(b'\n', b'\r\n')
            return raw
        self.dump.write_bytes(render_dump())
        index = export.index_files(c.xml)
        settings = dict(git_directory=c.work/'snapshot.git', environment='sample')
        manifest = dict(schema=1, kind='complete', baseline_id=c.identity,
                        cache_generation=state['generation'], xml_fingerprint=export.fingerprint(index),
                        file_count=len(index), **git_layout(), **{k:state[k] for k in
                        ('repository_id','repository_version','root_id','platform','cf_sha256')})
        if feature:
            self.config['shared_native_directory'] = str(c.work/'shared')
            store = shared_native.SharedCache(c.cache, c.work/'shared')
            store.adopt(state)
            opts = dict(cache_directory=c.cache, generation=state['generation'], workspace_layout='git',
                        git_export=settings, cf_exporter='1cv8.exe', executable='',
                        shared_native_directory=self.config['shared_native_directory'])
            with mock.patch.object(baseline.platform_export,'export',
                                   side_effect=lambda cf,path,*args: shutil.copytree(c.xml,path)):
                self.initial = baseline.initialize(opts)
            self.assertEqual(self.initial['root_feature']['key'],self.key)
        else:
            baseline_publication.publish_initial_git(self.cache, c.folder, manifest, settings, c.xml,
                                                     baseline._file_rows(index))
        tool = c.work/'1cv8.exe'
        tool.touch()
        self.params = {}
        self.config.update(environment_sync=settings, designer=str(tool))
        if support:
            self.image[self.list_key] = self.first_list.replace(b'1.0', b'3.0')
            c.state['objects'][c.state['root_id']]['externals'][self.list_key] = str(uuid.uuid4())
        self.advance()
        if feature:
            incoming, cf = self.cache.load_state()
            delta = cf_records.read_records(cf, {self.stream,'versions'} | ({self.list_key} if support else set()))
            shared, _, _ = store.load_metadata()
            store.publish_delta(None,dict(incoming,generation=shared['generation']),incoming['entries'],
                                delta,(),None)
        target = expected_versions(self.cache.load_index())
        for node in tree.iter(export.D+'Metadata'):
            if node.get('configVersion'):
                node.set('configVersion', target[node.get('id')])
        self.incoming = render_dump()

    def selective_designer(self, work, exe, timeout, step, *args):
        if step in ('create','load'):
            return
        target = Path(args[args.index('/DumpConfigToFiles')+1])
        if step == 'inventory':
            self.assertIn('-configDumpInfoOnly', args)
            (target/self.dump.name).write_bytes(self.incoming)
            return
        self.assertEqual(step, 'selection')
        lines = Path(args[args.index('-listFile')+1]).read_text(encoding='utf-8-sig').splitlines()
        self.assertEqual(lines, ['Document.CRSAPI_TestDocument','Document.CRSAPI_TestDocument.ObjectModule'])
        declaration = 'Documents/CRSAPI_TestDocument.xml'
        (target/self.module).parent.mkdir(parents=True)
        shutil.copyfile(self.case.xml/declaration, target/declaration)
        (target/self.module).write_bytes(b'\xef\xbb\xbf// changed\r\n')

    def test_reuse_upgrades_complete_git_once_without_republishing_xml(self):
        with mock.patch.object(self, 'advance'):
            self.complete_git()
        before = baseline.header(self.case.cache)
        self.assertNotIn('type_index_ref', before)
        self.repository.session.version.return_value = before['repository_version']
        result = self.run_init()
        self.assertTrue(result['reused'])
        self.assertNotIn('type_index_ref', result)
        current = baseline.header(self.case.cache)
        self.assertIn('type_index_ref', current)
        for key in ('baseline_id', 'git_xml', 'cache_generation', 'xml_fingerprint'):
            self.assertEqual(current[key], before[key])
        with mock.patch('crs_tools.workspace.git_baseline.Tree.inventory', side_effect=AssertionError):
            self.assertTrue(self.run_init()['reused'])

    def test_inventory_upgrades_type_only_snapshot_and_rolls_back_failure(self):
        from crs_tools.exports import complete_types
        from crs_tools.cache import baseline_state
        from crs_tools.workspace import baseline_reader, git_baseline
        with mock.patch.object(self, 'advance'):
            self.complete_git()
        pin = baseline.header(self.case.cache)
        self.repository.session.version.return_value = pin['repository_version']
        pin['cache_index_sha256'] = self.cache.index_checksum(pin['cache_generation'])
        folder = self.case.cache/'baselines'/pin['baseline_id']
        inventory = baseline_reader.complete_index(folder, pin, self.cache.load_index())
        complete_types.save(folder, pin, inventory['type_owners'])
        pending = [dict(baseline_id=uuid.uuid4().hex)]
        baseline_state.activate(self.cache, dict(baseline_state.git_pointer(pin), pending_cf=pending))
        with mock.patch.object(baseline_publication, 'activate', side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                self.run_init()
        self.assertEqual(baseline.header(self.case.cache), pin)
        self.assertEqual(git_baseline.Source(pin).tree, pin['git_xml']['tree'])
        self.assertTrue(self.run_init()['reused'])
        new = baseline.header(self.case.cache)
        self.assertEqual(json.loads((self.case.cache/'baseline.json').read_bytes())['pending_cf'], pending)
        self.assertNotEqual(new['baseline_id'], pin['baseline_id'])
        self.assertEqual(new['git_xml']['tree'], pin['git_xml']['tree'])
        self.assertEqual(complete_types.load(folder, pin, keyed=False), inventory['type_owners'])
        current = folder.parent/new['baseline_id']
        with mock.patch.object(git_baseline.Tree, 'inventory', side_effect=AssertionError):
            data = baseline_reader.lookup(current, new)
            self.assertFalse(data['objects'].loaded)
            self.assertIn(self.stream, data['objects'][self.case.selected]['entries'])
            self.assertIn(self.module, data['entries'][self.stream]['outputs'])
            self.assertEqual(data['files'][self.module]['owner_ids'], [self.case.selected])
            self.assertTrue(self.run_init()['reused'])
        baseline_reader.verify_xml(current, new, verify_all_files=True)
        with mock.patch.object(git_baseline.Tree, 'inventory', return_value={}):
            with self.assertRaisesRegex(ValueError, 'modified'):
                baseline_reader.verify_xml(current, new, verify_all_files=True)

    def test_missing_inventory_block_rejects_reuse_without_rescanning(self):
        import sqlite3
        from crs_tools.storage import workspace_index
        from crs_tools.workspace import git_baseline
        with mock.patch.object(self, 'advance'):
            self.complete_git()
        self.repository.session.version.return_value = self.cache.load_index()['repository_version']
        self.run_init()
        current = baseline.header(self.case.cache)
        with sqlite3.connect(self.case.cache/workspace_index.DATABASE) as db:
            db.execute("DELETE FROM parts WHERE snapshot=? AND section='files'",
                       ('baselines/'+current['baseline_id'],))
        with mock.patch.object(git_baseline.Tree, 'inventory', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'checksum'):
                self.run_init()
        self.assertEqual(baseline.header(self.case.cache), current)

    def test_complete_git_root_feature_survives_selected_delta_and_reuse(self):
        from crs_tools.workspace.git_baseline import Source
        from crs_tools.cache import shared_native
        self.complete_git(feature=True)
        self.assertIn('type_index_ref', self.initial)
        from crs_tools.workspace import baseline_reader
        inventory = baseline_reader.lookup(self.case.cache/'baselines'/self.initial['baseline_id'], self.initial)
        self.assertIn(self.key, inventory['objects'][self.initial['root_id']]['entries'])
        self.assertEqual(inventory['entries'][self.key]['outputs'], [])
        self.assertEqual(inventory['files'][self.module]['owner_ids'], [self.case.selected])
        dump = 'ConfigDumpInfo.xml'
        self.assertEqual(Source(self.initial).blob(dump),self.dump.read_bytes())
        with mock.patch.object(baseline.platform_export,'_run',side_effect=self.selective_designer):
            result = self.run_init()
        self.assertTrue(result['incremental'])
        self.assertEqual(set(result['changed_files']),{dump,self.module})
        self.assertEqual(Source(result).blob(dump),self.incoming)
        self.assertNotIn(self.key.encode(),self.incoming)
        self.assertEqual(result['root_feature']['sha256'],native.digest(self.image[self.key]))
        self.assertEqual(result['root_feature']['generation'],result['cache_generation'])
        self.assertTrue(self.run_init()['reused'])
        store = shared_native.SharedCache(self.case.cache,self.config['shared_native_directory'])
        state = self.cache.load_index()
        from crs_tools.exports.export_snapshot import verify_complete_versions
        files = {dump:self.incoming}
        with self.assertRaisesRegex(ValueError,'missing'):
            verify_complete_versions(files,state,{},error='missing')
        for field in ('key','root_id','sha256','version','generation','repository_version'):
            invalid = dict(result['root_feature'], **{field:str(uuid.uuid4())})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'Root feature'):
                verify_complete_versions(files,state,{},root_feature=invalid,error='missing')
        with self.assertRaisesRegex(ValueError,'shared snapshot'):
            shared_native.root_feature(state,None)
        with self.assertRaisesRegex(ValueError,'disagree'):
            shared_native.root_feature(dict(state,repository_version=str(uuid.uuid4())),store)
        with shared_native.database(store.path,write=True) as db:
            db.execute('UPDATE chunks SET data=zeroblob(length(data)) WHERE blob IN '
                       '(SELECT blob FROM records WHERE env=? AND name=?)',(store.env,self.key))
        with self.assertRaises(ValueError):
            self.run_init()

    def _index_only_complete(self, *, hierarchical=True, support=False):
        from crs_tools.cache import shared_native
        self.complete_git(feature=True, hierarchical=hierarchical, support=support)
        cache = self.cache
        shared = shared_native.SharedCache(cache.directory, self.config['shared_native_directory'])
        old = cache.directory/'generations'/self.initial['cache_generation']
        # Reproduce a retry with SQLite already ahead of both local pointers.
        cache.write_pointer(dict(generation=old.name,
                                 state_sha256=native.digest((old/'repository-state.json').read_bytes())))
        (old/'base.cf').unlink()
        return shared

    def test_mixed_target_only_module_requires_standard_companions_and_correct_owner(self):
        oid = self.case.selected
        class_id = self.case.state['objects'][oid]['class_id']
        def project(key):
            return partial_delta.project_module(oid, class_id, key, self.module, b'original', None,
                                                b'\xef\xbb\xbf// updated\r\n')
        self.assertEqual(project(self.stream), b'// updated\r\n')
        with self.assertRaisesRegex(partial_delta.UnsupportedDelta, 'owner'):
            project(oid+'.other')
        with mock.patch.object(partial_delta.module_stream, 'module_companions',
                               return_value={'info': b'custom'}):
            self.assertIsNone(project(self.stream))

    def _support_history(self):
        from crs_tools.workspace import git_baseline as git, environment_snapshot as snapshot
        from crs_tools.workspace import complete_history as history
        store = self._index_only_complete(support=True)
        cache = self.case.cache
        pin = baseline.header(cache)
        source = git.Source(pin)
        mirror = git.Git(source.git.directory, 'storage/sample')
        files = source.inventory()
        args = dict(profile='test', endpoint='tcp://localhost/sample', number=549)
        component = git.component(**args, binding=pin, directory=source, files=files, coverage='complete')
        commit = snapshot.publish(mirror, 'sample', [component], expected=None)
        prior = snapshot.read_snapshot(mirror, commit, 'sample')['src/cf']
        baseline_publication.pin_git(cache, pin, mirror, 'sample', commit, prior)
        before = git.Tree(mirror, prior['tree'])
        with mock.patch.object(baseline.platform_export,'loaded',side_effect=AssertionError('unexpected platform')):
            result = self.run_init()
            self.assertTrue(self.run_init()['reused'])
        self.assertEqual(set(result['changed_files']), {self.module, self.list_path, self.dump.name})
        target = git.Source(baseline.header(cache))
        self.assertEqual(target.blob(self.dump.name), self.incoming)
        self.assertEqual(target.blob(self.list_path), self.image[self.list_key])
        self.assertEqual(before.blob(self.list_path), self.first_list)
        pin = baseline.header(cache)
        inventory = target.inventory()
        permitted, bindings = history.delta.permitted_gaps(target, inventory, pin)
        data = dict(pin=pin, files=inventory, dump=history.blocks(self.incoming), bindings=bindings,
                    permitted=permitted)
        state = self.cache.load_index()
        self.assertEqual(permitted, {self.key, self.nested})
        return store, state, data, prior, target, before, files

    def test_partial_support_history_with_module_and_restart(self):
        from crs_tools.workspace import baseline_reader, complete_history as h, git_baseline as git
        from crs_tools.workspace import environment_snapshot as snap, native_revision as nr
        from crs_tools.exports import xml_inventory
        from test_partial_vendor_support import SECOND_VENDOR, VENDOR

        store, state, data, prior, source, before, _ = self._support_history()
        pin = data['pin']
        root, key, oid = state['root_id'], self.list_key, self.case.selected
        def scoped(tree):
            return git.Tree(before.git,before.git.tree({},base=tree.tree,removed=[self.dump.name]))
        start, head = scoped(before), scoped(source)
        seed = baseline_reader.complete_index(self.case.cache/'baselines'/pin['baseline_id'],pin,state)
        seed['files'].pop(self.dump.name)
        seed.update(root_id=root,vendor_support=data['bindings'])
        middle = self.first_list.replace(b'1.0',b'2.0')
        module = self.image[self.stream]
        # Use the same XML export encoding for both snapshots.
        start = git.Tree(start.git,start.git.tree({self.module:module},base=start.tree))
        updated = head.blob(self.module).decode('utf-8-sig').encode('utf-8-sig')
        head = git.Tree(head.git,head.git.tree({self.module:updated},base=head.tree))
        seed['files'][self.module].update(head.inventory()[self.module])
        token = pin['git_xml']['history_source']['records']
        def view(n, reader, value, version):
            objects = copy.deepcopy(state['objects'])
            objects[root]['externals'][key] = version
            values = {key:h.native.compress(value)}
            if n==1:
                objects[oid]['externals'][self.stream] = str(uuid.uuid4())
                values[self.stream] = h.native.compress(module)
            return nr.View(state,reader,objects,values,set(xml_inventory.owners(objects)),n,str(uuid.uuid4()))

        def project(tree, left, right, *, settings=seed):
            files = tree.inventory()
            meta = dict(prior,coverage='partial',tree=tree.tree,files=len(files),index_sha256=snap.index_hash(files),
                        number=left.number,repository_version=left.version)
            row = dict(series={},preceding=meta,number=right.number,repository_version=right.version)
            owners = {k:right.state['objects'][k] for k in (root,oid)}
            receipts = {k:dict(id=k,deleted=False,version=right.number,own_version=3,
                           class_id=v['class_id'],parent_id=v['parent_id'],
                           local=h.repository_metadata.wire_version(v['local'])) for k,v in owners.items()}
            values = {k:b for k,b in right.packed.items() if right.state['entries'][k]!=state['entries'][k]}
            step = nr.Delta(owners,values,{})
            with mock.patch.object(h.structural_history,'views',return_value=(left,right)):
                return h._partial(None,None,row,{},None,None,head,settings,state,store,files,receipts,step)

        with store.history_reader(state) as reader:
            left = view(1,reader,self.first_list,token[key]['version'])
            right = view(2,reader,middle,str(uuid.uuid4()))
            end = view(3,reader,self.image[key],state['objects'][root]['externals'][key])
            changes = project(start,left,right)
            self.assertEqual(changes,{self.list_path:middle,self.module:head.blob(self.module)})
            saved = git.Tree(start.git,start.git.tree(changes,base=start.tree))
            # No series state survives. The last receipt matches the head, not its predecessor.
            final = project(saved,right,end)
            self.assertEqual(final,{self.list_path:self.image[key]})
            self.assertEqual(start.git.tree(final,base=saved.tree),head.tree)
            broken = git.Tree(start.git,start.git.tree({self.list_path:middle},base=start.tree))
            with self.assertRaisesRegex(ValueError,'Frozen vendor support'):
                project(broken,left,right)
            with self.assertRaises(ValueError):
                project(start,left,right,settings=dict(seed,opaque_vendor_streams=[self.nested]))
            with self.assertRaises(ValueError):
                project(start,left,right,settings=dict(seed,vendor_support={self.list_path:key}))
            for bad in (view(2,reader,middle,token[key]['version']),
                        view(2,reader,middle.replace(VENDOR.encode(),SECOND_VENDOR.encode()),str(uuid.uuid4()))):
                with self.assertRaises(ValueError):
                    project(start,left,bad)
            with mock.patch.object(right,'source_generation',str(uuid.uuid4())):
                with self.assertRaisesRegex(ValueError,'generation'):
                    project(start,left,right)
            with mock.patch.dict(right.packed,{key:h.native.compress(self.first_list)}):
                with self.assertRaisesRegex(ValueError,'Damaged private'):
                    project(start,left,right)
            with mock.patch.dict(right.state['entries'],{self.nested:'0'*64}):
                with self.assertRaisesRegex(ValueError,'attachment'):
                    project(start,left,right)
            with mock.patch.dict(right.state['entries'],{key:'0'*64}):
                with self.assertRaisesRegex(ValueError,'checksum'):
                    project(start,left,right)

    def test_complete_support_list_each_historical_version(self):
        from crs_tools.workspace import complete_history as h
        store, state, data, prior, target, before, files = self._support_history()
        old = h.blocks(before.blob(self.dump.name))
        root = state['root_id']
        with store.history_reader(state) as reader:
            data['native'] = reader
            data['origin'] = h._root_history(data, state, prior)
            for value, token in [(self.first_list, data['origin'][self.list_key]['version']),
                                 (self.first_list.replace(b'1.0', b'2.0'), str(uuid.uuid4())),
                                 (self.image[self.list_key], None)]:
                obj = copy.deepcopy(state['objects'][root])
                values = {}
                if token:
                    obj['externals'][self.list_key] = token
                    values[self.list_key] = h.native.compress(value)
                changes, merged = h._project(target, files, state, store, old, {root:obj}, values,
                                              {}, self.case.work, data, before=before)
                self.assertEqual(changes.get(self.list_path, self.first_list), value)
                self.assertFalse(data['permitted'].intersection(merged[4]))
                self.assertEqual(merged[4][self.list_key], h.cf_versions.expected_versions(
                    dict(objects={root:obj}))[self.list_key])
                self.assertNotIn(self.module, changes)

    def test_complete_root_history_rejects_unproven_gaps_and_wrong_stream(self):
        from crs_tools.workspace import complete_history as h
        from test_partial_vendor_support import VENDOR, SECOND_VENDOR
        store, state, data, prior, target, before, files = self._support_history()
        old = h.blocks(before.blob(self.dump.name))
        root = state['root_id']
        for field in ('tree', 'index_sha256', 'repository_version','root_id'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'source generation'):
                h._root_history(data, state, dict(prior, **{field:'foreign'}))
        for key in data['permitted']:
            for field in ('version','sha256','packed'):
                proof = copy.deepcopy(data)
                proof['pin']['git_xml']['history_source']['records'][key][field] = 'wrong'
                with self.subTest(key=key, field=field), self.assertRaisesRegex(ValueError, 'checksum'):
                    h._root_history(proof, state, prior)
        with store.history_reader(state) as reader:
            data['native'] = reader
            data['origin'] = h._root_history(data, state, prior)
            for reason in ('feature','nested','body','unknown','missing','supplier','reused'):
                obj = copy.deepcopy(state['objects'][root])
                values = {}
                if reason in ('feature','nested','unknown'):
                    key = {'feature':self.key, 'nested':self.nested, 'unknown':root+'.ff'}[reason]
                    obj['externals'][key] = str(uuid.uuid4())
                elif reason == 'body':
                    values[self.key] = h.native.compress(b'other')
                else:
                    obj['externals'][self.list_key] = str(uuid.uuid4())
                    if reason == 'supplier':
                        values[self.list_key] = h.native.compress(self.first_list.replace(
                            VENDOR.encode(), SECOND_VENDOR.encode()))
                    elif reason == 'reused':
                        obj['externals'][self.list_key] = data['origin'][self.list_key]['version']
                        values[self.list_key] = h.native.compress(self.image[self.list_key])
                with self.subTest(reason=reason), self.assertRaises(ValueError):
                    h._project(target, files, state, store, old, {root:obj}, values,
                               {}, self.case.work, data, before=before)

    def test_complete_replan_keeps_published_source_after_sqlite_cleanup(self):
        from crs_tools.workspace import complete_history as h
        store, _, data, prior, _, before, _ = self._support_history()
        origin = data['pin']['git_xml']['history_source']
        middle = data['pin']['cache_generation']
        state = store.load_metadata()[0]
        self.assertFalse(store.has_previous())
        state['repository_version'] = str(uuid.uuid4())
        self.repository.session.version.return_value = state['repository_version']
        obj = state['objects'][state['root_id']]
        obj['externals'][self.list_key] = str(uuid.uuid4())
        changes = {self.list_key:self.first_list.replace(b'1.0', b'4.0')}
        changes['versions'] = native.service_versions(self.image, state['objects'])
        entries = dict(state['entries'], **{k:native.digest(v) for k,v in changes.items()})
        store.publish_delta(None, state, entries, changes, [], None)
        with mock.patch.object(baseline.platform_export,'loaded',side_effect=AssertionError('unexpected platform')):
            result = self.run_init()
            self.assertTrue(self.run_init()['reused'])
        self.assertEqual(len({origin['generation'], middle, result['cache_generation']}),3)
        pin = baseline.header(self.case.cache)
        self.assertEqual(pin['git_xml']['history_source'], origin)
        self.assertFalse(store.has_previous())
        current = self.cache.load_index()
        context = store.restore_context(current, self.case.work/'verified.cf')
        self.assertEqual(h._root_history(dict(data, pin=pin), current, prior, context), origin['records'])
        with store.history_reader(current) as reader:
            proof = h._root_history(dict(data, pin=pin, native=reader), current, prior)
            self.assertEqual(proof[self.list_key]['sha256'], native.digest(before.blob(self.list_path)))

    def test_complete_replay_module_uses_only_selected_stream_until_git(self):
        from contextlib import ExitStack
        from crs_tools.workspace import revision_delta, history_git, complete_history
        from crs_tools.repository import repository_metadata
        from crs_tools.formats import native_metadata as n
        from test_repository_cache import docs, snapshot_descriptor

        store, state, data, prior, source, before, files = self._support_history()
        oid = self.case.selected
        obj = state['objects'][oid]
        token = str(uuid.uuid4())
        head = state['repository_version']
        hdr = docs(oid,obj['parent_id'],obj['local'],{self.stream:token})
        hdr[0][2] = n.atom(obj['class_id'])
        hdr[0][5:7] = [n.atom(550),n.atom(2)]
        name = data['dump'][3][oid].rsplit('.', 1)[-1]
        hdr[0][9] = n.atom(name, True)
        item = dict(snapshot_descriptor(oid,hdr),deleted=False,name=name)
        history = mock.Mock()
        history.objects.return_value = [item]
        text = b'// only in the intermediate version\r\n'
        with ExitStack() as stack:
            stream = stack.enter_context(history_git.HistoryGit(before.git))
            series = dict(git_history=stream,resources=stack,basis=(source,data,state,store))
            row = dict(number=550,repository_version=str(uuid.uuid4()),head_number=551,
                       head_version=head,preceding=prior,prior=prior,series=series)

            def snapshots(repository, rows, version, folder, streams=None):
                self.assertEqual(version,head)
                self.assertEqual(set(rows),{oid})
                packed = {self.stream:n.compress(b'\xef\xbb\xbf'+text)} if streams else {}
                yield oid,hdr,n.compress(self.image[oid]),packed

            stack.enter_context(mock.patch.object(revision_delta,'records',snapshots))
            stack.enter_context(mock.patch.object(store,'restore_context',side_effect=AssertionError('CF')))
            stack.enter_context(mock.patch.object(revision_delta.native_revision,'context',
                                                  side_effect=AssertionError('unneeded context')))
            args = dict(profile='test',endpoint='tcp://localhost/sample',number=550)
            (meta,tree,inventory),_ = revision_delta.configuration(
                self.repository,history,row,self.config,self.case.work,args)
            view = stream.view(tree.oid)
            self.assertEqual(view.blob(self.module),text)
            self.assertEqual(view.blob(self.list_path),self.first_list)
            dump = complete_history.blocks(view.blob(self.dump.name))
            self.assertEqual(dump[4][self.stream],repository_metadata.wire_version(token))
            self.assertEqual({p for p in inventory if inventory[p]['sha256']!=files[p]['sha256']},
                             {self.module,self.dump.name})
            stream.checkpoint('refs/crs-sync/'+'1'*64+'/'+'2'*64,dict(tree=tree.oid))
        self.assertEqual(before.git.execute('cat-file','blob',tree.oid+':'+self.module).stdout,text)
        history.objects.assert_called_once_with(550)
        self.assertEqual(store.load_metadata()[0]['repository_version'],head)

    def test_complete_index_only_module_and_history(self):
        from contextlib import ExitStack
        from crs_tools.cache import shared_native
        from crs_tools.workspace import complete_history, git_baseline, revision_delta
        store = self._index_only_complete()
        self.config.pop('designer')
        with mock.patch.object(shared_native, '_restore', side_effect=AssertionError('unexpected CF')), \
                mock.patch.object(baseline.platform_export,'loaded',side_effect=AssertionError('platform')):
            result = self.run_init()
            self.assertTrue(result['incremental'])
            self.assertEqual(result['cf_storage'], 'shared')
            self.assertIsNone(result['cf_sha256'])
            self.assertTrue(self.run_init()['reused'])
            src = git_baseline.Source(result)
            self.assertEqual(src.blob(self.module), b'// changed\r\n')
            self.assertEqual(src.blob(self.dump.name), self.incoming)
            row = dict(head_version=result['repository_version'],prior=dict(result,coverage='complete'))
            config = dict(self.config, git_directory=result['git_xml']['directory'])
            with ExitStack() as resources, mock.patch.object(complete_history,'project') as project, \
                    mock.patch.object(shared_native, '_snapshot', wraps=shared_native._snapshot) as snapshot:
                row.update(series=dict(resources=resources), preceding={})
                for number in (1, 2):
                    row.update(number=number)
                    revision_delta.configuration(None, None, row, config, None, {})
                    _, data, state, reader = row['series']['basis']
                    self.assertIsInstance(reader, shared_native.SharedCache)
                    self.assertEqual(data['native'](self.stream)[1], self.image[self.stream].replace(b'original',b'changed'))
                self.assertEqual(snapshot.call_count, 1)
                self.assertEqual(project.call_count, 2)
            self.assertFalse((self.case.cache/'generations'/state['generation']/'base.cf').exists())
            with self.assertRaisesRegex(ValueError, 'disagree'):
                with store.reader(dict(state, shared_generation='stale')):
                    pass

    def test_platform_required_only_for_fallback(self):
        self._index_only_complete(hierarchical=False)
        self.config.pop('designer')
        original = baseline.header(self.case.cache)
        with self.assertRaisesRegex(partial_delta.UnsupportedDelta, 'platform_tool'):
            self.run_init()
        self.assertEqual(original, baseline.header(self.case.cache))

    def test_complete_index_only_unsupported_dump_uses_temporary_input(self):
        self._index_only_complete(hierarchical=False)
        with mock.patch.object(baseline.platform_export, '_run', side_effect=self.selective_designer) as run:
            result = self.run_init()
        self.assertEqual(run.call_count,4)
        self.assertEqual(result['cf_storage'], 'shared')
        self.assertFalse(list((self.case.cache/'generations'/result['cache_generation']).rglob('*.cf')))

    def test_scoped_platform_refusal_retries_once_but_corruption_stops(self):
        from crs_tools.workspace import complete_delta as delta
        from crs_tools.cache import shared_native
        self._index_only_complete(hierarchical=False)
        original = baseline.header(self.case.cache)
        template = (None, {'owner':'stream'})
        with mock.patch.object(delta, '_templates', return_value=template), \
                mock.patch.object(shared_native.SharedCache, 'restore_context') as restore, \
                mock.patch.object(delta, 'project') as project:
            project.side_effect = ValueError('bad inventory')
            with self.assertRaisesRegex(partial_delta.UnsupportedDelta, 'bad inventory'):
                self.run_init()
            self.assertEqual(restore.call_count,1)
            restore.reset_mock()
            project.side_effect = baseline.platform_export.PlatformExportError('refused')
            with self.assertRaisesRegex(partial_delta.UnsupportedDelta, 'refused'):
                self.run_init()
            self.assertEqual([call.kwargs['omit'] for call in restore.call_args_list],
                             [{'stream'},set()])
            self.assertTrue(all(not call.args[1].parent.exists() for call in restore.call_args_list))
        self.assertEqual(original,baseline.header(self.case.cache))

    def test_complete_index_only_corrupt_module_cannot_advance(self):
        from crs_tools.cache import shared_native
        store = self._index_only_complete()
        original = baseline.header(self.case.cache)
        with shared_native.database(store.path,write=True) as db:
            db.execute('UPDATE chunks SET data=zeroblob(length(data)) WHERE blob IN '
                       '(SELECT blob FROM records WHERE env=? AND name=?)',(store.env,self.stream))
        with mock.patch.object(shared_native,'_restore',side_effect=AssertionError('unexpected CF')):
            with self.assertRaisesRegex(partial_delta.UnsupportedDelta,'checksum'):
                self.run_init()
        self.assertEqual(original, baseline.header(self.case.cache))

    def test_complete_body_edit_reuses_checked_dependencies_without_structural_plan(self):
        advance = self.advance
        with mock.patch.object(self, 'advance', side_effect=lambda: advance(body=True)):
            self.complete_git()
        inventory = partial_delta.inventory
        with mock.patch.object(inventory, 'dependencies', wraps=inventory.dependencies) as resolve, \
                mock.patch.object(partial_delta.structural_delta, 'plan',
                                  wraps=partial_delta.structural_delta.plan) as plan, \
                mock.patch.object(baseline.platform_export, '_run', side_effect=self.selective_designer):
            self.assertTrue(self.run_init()['incremental'])
        resolve.assert_called_once()
        plan.assert_called_once()
        self.assertIn(self.case.selected, plan.call_args.args[6])
        self.assertIn(self.case.selected, resolve.call_args.args[3])

    def test_complete_git_uses_only_selected_outputs_and_reuses_version(self):
        from crs_tools.workspace.git_baseline import Source
        self.complete_git()
        original = Source(baseline.header(self.case.cache))
        with mock.patch.object(baseline.platform_export,'_run',side_effect=self.selective_designer) as run:
            result = self.run_init()
            self.assertTrue(result['incremental'])
            self.assertEqual(result['kind'], 'complete')
            self.assertEqual(result['changed_files'], sorted([self.module, self.dump.name]))
            current = Source(result)
            self.assertNotIn('type_index_ref', result)
            self.assertIn('type_index_ref', baseline.header(self.case.cache))
            self.assertEqual(current.changed(original.tree), set(result['changed_files']))
            self.assertEqual(current.blob(self.module), b'\xef\xbb\xbf// changed\r\n')
            self.assertTrue(self.run_init()['reused'])
            self.assertEqual(run.call_count, 4)

    def test_complete_git_does_not_activate_bad_or_incomplete_selection(self):
        self.complete_git()
        original = baseline.header(self.case.cache)
        for fault in ('versions','missing','foreign','compiler'):
            def invalid(work, exe, timeout, step, *args):
                self.selective_designer(work, exe, timeout, step, *args)
                if step not in ('inventory','selection'):
                    return
                target = Path(args[args.index('/DumpConfigToFiles')+1])
                if step == 'inventory' and fault == 'versions':
                    shutil.copyfile(self.dump, target/self.dump.name)
                if step == 'selection':
                    if fault == 'missing':
                        (target/self.module).unlink()
                    if fault == 'foreign':
                        (target/'Configuration.xml').write_bytes(b'foreign')
                    if fault == 'compiler':
                        raise ValueError('failed')
            with self.subTest(fault=fault), mock.patch.object(baseline.platform_export,'_run',side_effect=invalid):
                with self.assertRaises(partial_delta.UnsupportedDelta):
                    self.run_init()
                self.assertEqual(baseline.header(self.case.cache), original)

    def test_complete_selection_checks_new_object_registration_and_rejects_rebinding(self):
        from crs_tools.workspace import complete_delta as delta
        self.complete_git()
        state, cf = self.cache.load_state()
        root, added = state['root_id'], self.case.missing
        names = {root:'Configuration.Конфигурация', added:'Constant.CRSAPI_XML851Constant'}
        selected = {root, added}
        prior = copy.deepcopy(state)
        del prior['objects'][added], prior['entries'][added]
        other = self.case.selected
        previous = ('2', {root:names[root], other:'Document.Existing'}, {root:'old', other:'old'})
        target = ('2', {**names, other:'Document.Existing'}, {root:'new', added:'new', other:'old'})
        self.assertEqual(delta._selection(previous, target, prior, state),
                         (selected, set(), sorted(names.values())))
        output = export.index_files(self.case.xml)
        paths = {delta.declaration(name)[0] for name in names.values()}
        chosen = output.select(paths)
        before = {'Configuration.xml': {}}
        self.assertEqual(set(delta._outputs(chosen, before, names, selected, set(), state, cf, {added})), paths)
        chosen['Configuration.xml'] = chosen['Configuration.xml'].replace(b'CRSAPI_XML851Constant', b'Other')
        with self.assertRaisesRegex(ValueError, 'registration'):
            delta._outputs(chosen, before, names, selected, set(), state, cf, {added})
        with self.assertRaisesRegex(ValueError, 'metadata paths'):
            delta._selection(('2', names, {}), ('2', {root:names[root]}, {}), state, state)

    def assert_original(self):
        c = self.case
        self.assertEqual(baseline.read(c.cache)['baseline_id'], c.identity)
        self.assertTrue(c.cf.is_file())
        partial.verify_working_directory(c.folder, self.working)
        self.assertEqual(list(c.folder.parent.iterdir()), [c.folder])

    def test_git_only_initial_snapshot_does_not_create_an_editable_tree(self):
        result = self.case.initialize(workspace_layout='git', working_directory=None)
        self.assertEqual(result['workspace_layout'], 'git')
        self.assertIsNone(result['working_directory'])
        self.assertFalse(result['working_directory_created'])
        self.assertFalse((self.case.cache/'workspaces').exists())
        self.assertTrue((Path(result['baseline_directory'])/partial.MARKER).exists())

    def test_partial_xml_consumes_shared_snapshot_only_when_needed(self):
        from crs_tools.cache import shared_native
        self.start()
        self.config['shared_native_directory'] = str(self.case.cache.parent/'pool')
        store = shared_native.SharedCache(self.case.cache, self.config['shared_native_directory'])
        with mock.patch.object(self.cache, 'publish', side_effect=store.publish):
            self.advance()
        self.assertEqual(self.cache.load_index()['repository_version'], self.case.state['repository_version'])
        with mock.patch.object(shared_native, '_restore', wraps=shared_native._restore) as restore:
            result = self.run_init()
            self.assertFalse(result['reused'])
            self.assertEqual(self.cache.load_state()[0]['repository_version'], self.repository.session.version.return_value)
            self.assertTrue(self.run_init()['reused'])
            restore.assert_called_once()
        self.repository.context_graph.assert_not_called()
        self.repository.version_storage.assert_not_called()

    def test_shared_git_delta_survives_interrupted_publish_without_baselines_or_cf(self):
        from crs_tools.workspace import sync as agent_sync
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.workspace import git_baseline
        from crs_tools.cache import shared_native
        from crs_tools.workspace.git_repository import Git
        c = self.case
        self.start()
        root = c.cache.parent/'isolated'
        pool = root/'shared'
        target = root/'cache'
        store = shared_native.SharedCache(target, pool)
        store.publish(self.image, c.state)
        self.params = dict(allow_partial=True)
        self.config = dict(cache_directory=str(target), shared_native_directory=str(pool),
                           environment_sync=dict(git_directory=root/'xml.git', environment='test',
                                                 source_directory=root/'src'),ibcmd='unused')
        version = self.repository.session.version
        new = version.return_value
        version.return_value = c.state['repository_version']
        def export(cf, directory, platform, allow_partial):
            shutil.copytree(c.xml,directory,ignore=shutil.ignore_patterns(partial.MARKER))
            return dict(c.report, input=str(cf), output_dir=str(directory))
        with mock.patch.object(ibcmd_backend,'Compiler') as compiler, mock.patch('crs_tools.compiler.ibcmd_runtime.require'):
            compiler.return_value.__enter__.return_value.export_configuration.side_effect=ValueError('export interrupted')
            with self.assertRaisesRegex(ValueError, 'export interrupted'):
                baseline.initialize_workspace(self.repository,self.params,self.config)
            cf, = target.rglob('*.cf')
            compiler.return_value.__enter__.return_value.export_configuration.side_effect=export
            with mock.patch.object(shared_native, '_restore', side_effect=AssertionError('second CF')):
                result = baseline.initialize_workspace(self.repository,self.params,self.config)
        git = Git(root/'xml.git','storage/test')
        folder = target/'baselines'/result['baseline_id']
        from crs_tools.workspace import baseline_reader
        data = baseline_reader.lookup(folder, baseline.header(target))
        self.assertIn(self.stream, data['objects'][c.selected]['entries'])
        self.assertIn(self.module, data['entries'][self.stream]['outputs'])
        self.assertEqual(data['files'][self.module]['owner_ids'], [c.selected])
        component = partial_component(folder, binding=baseline.header(target), profile='test',
                                               endpoint='tcp://localhost/test', number=1)
        commit = snapshot.publish(git,'test',[component],expected=git.head())
        baseline_publication.pin_git(target, baseline.header(target), git, 'test', commit,
                         snapshot.read_snapshot(git, commit, 'test')['src/cf'])
        result['sync'] = dict(ready=True, commit=commit, rlm=dict(status='failed'))
        agent_sync.finish_initialization(dict(self.config, rlm=True), result)
        self.assertTrue(cf.is_file())
        result = self.run_init()
        self.assertTrue(result['reused'])
        result['sync'] = dict(ready=True, commit=commit, rlm=dict(status='ready'))
        agent_sync.finish_initialization(dict(self.config, rlm=True), result)
        self.assertEqual(result['temporary_cf_cleanup']['removed'], 1)
        self.assertNotIn('base_cf',result)
        self.assertEqual(result['cf_storage'],'shared')
        self.assertFalse((target/'baselines').exists())
        self.assertFalse(list(target.rglob('*.cf')))
        old = baseline.header(target)
        version.return_value = new
        state = store.load_metadata()[0]
        state['repository_version'] = new
        obj = state['objects'][c.selected]
        obj['local'] = obj['externals'][self.stream] = str(uuid.uuid4())
        changes = {self.stream:b'\xef\xbb\xbf// modified\r\n'}
        changes['versions'] = native.service_versions(dict(self.image, **changes),state['objects'])
        entries = dict(state['entries'], **{k:native.digest(v) for k,v in changes.items()})
        store.publish_delta(None, state, entries, changes, [], None)
        with mock.patch.object(shared_native,'_restore',side_effect=AssertionError('unexpected CF')):
            with mock.patch.object(baseline_publication, 'activate', side_effect=ValueError('interrupted')):
                with self.assertRaisesRegex(ValueError, 'interrupted'):
                    self.run_init()
            self.assertEqual(baseline.header(target), old)
            self.assertTrue(self.run_init()['incremental'])
            self.assertTrue(self.run_init()['reused'])
        self.assertEqual(git_baseline.Source(baseline.header(target)).blob(self.module),b'// modified\r\n')
        self.assertFalse((target/'baselines').exists())
        self.assertFalse(list(target.rglob('*.cf')))

    def test_resume_complete_export_after_validation_and_publication_errors(self):
        from crs_tools.exports import xml_inventory
        from crs_tools.workspace import initial_export, sync_report
        from crs_tools.workspace.maintenance import usage
        c = self.case
        with mock.patch.object(xml_inventory, 'complete', side_effect=xml_inventory.BindingMismatch(
                {'Extra.xml'}, {'Missing.xml'})), self.assertRaises(xml_inventory.BindingMismatch) as caught:
            self.complete_git(feature=True)
        self.assertEqual(sync_report.failure(caught.exception, 'sync')['stage'], 'xml.bindings')
        checkpoint = c.cache/'initial-xml'
        size = usage.measure([('checkpoint', checkpoint)])
        self.assertGreater(size['logical_bytes'], 0)
        self.assertGreaterEqual(size['allocated_bytes'], 0)
        options = dict(cache_directory=c.cache, generation=self.cache.load_index()['generation'],
                       workspace_layout='git', cf_exporter='1cv8.exe', executable='',
                       git_export=dict(git_directory=c.work/'snapshot.git', environment='sample'),
                       shared_native_directory=self.config['shared_native_directory'])
        with mock.patch.object(baseline.platform_export,'export',side_effect=AssertionError('second export')):
            with self.assertRaisesRegex(ValueError, 'selected repository revision'):
                baseline.initialize(dict(options, expected_binding=dict(self.cache.load_index(),
                                                                        repository_version=str(uuid.uuid4()))))
            with self.assertRaises(initial_export.InitialExportError):
                baseline.initialize(dict(options, cf_exporter='changed'))
            with self.assertRaises(initial_export.InitialExportError):
                baseline.initialize(dict(options, git_export=dict(options['git_export'], environment='other')))
            path = checkpoint/'xml'/'Configuration.xml'
            raw = path.read_bytes()
            path.write_bytes(raw + b' ')
            with self.assertRaises(initial_export.InitialExportError):
                baseline.initialize(options)
            path.write_bytes(raw)
            with mock.patch.object(baseline_publication, 'publish_initial_git', side_effect=OSError), self.assertRaises(OSError):
                baseline.initialize(options)
            self.assertFalse((c.cache/'baseline.json').exists())
            import subprocess
            import sys
            script = """
import json, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
from crs_tools.workspace import repository_baseline as baseline
with patch.object(baseline.platform_export,'export',side_effect=AssertionError('second export')):
    opts = json.loads(sys.argv[2])
    opts['git_export']['git_directory'] = Path(opts['git_export']['git_directory'])
    result = baseline.initialize(opts)
    print(json.dumps(dict(xml_fingerprint=result['xml_fingerprint'])))
"""
            # Preserve empty Git configuration values after other tests patch os.environ on Windows.
            result = json.loads(subprocess.check_output([sys.executable,'-I','-B','-c',script,
                str(Path(__file__).resolve().parents[1]/'src'), json.dumps(options,default=str)],
                env=dict(os.environ), timeout=120))
        self.assertFalse(checkpoint.exists())
        self.assertEqual(result['xml_fingerprint'], export.fingerprint(export.index_files(c.xml)))

    def test_staged_git_tree_recovers_interrupted_disposal_without_reading_newer_head(self):
        from crs_tools.workspace import environment_export, initial_export
        c = self.case
        with mock.patch.object(initial_export.Checkpoint, 'finish', side_effect=OSError), self.assertRaises(OSError):
            self.complete_git(feature=True)
        current = baseline.header(c.cache)
        row = dict(action='initialize', profile='main', number=804, repository_id=current['repository_id'],
                   repository_version=current['repository_version'])
        self.config.update(environment_sync=dict(environment='sample', git_directory=c.work/'snapshot.git',
                                                 source_directory=c.work/'src'),
                           expected_workspace_head=row, cf_exporter='1cv8.exe', ibcmd='',
                           platform=current['platform'], url='tcp://localhost:1542/Test')
        self.assertNotEqual(row['repository_version'], self.repository.session.version())
        with mock.patch.object(baseline.shared_native, 'refresh_workspace', side_effect=AssertionError), \
                mock.patch.object(baseline.platform_export,'export',side_effect=AssertionError):
            result = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertTrue(result['reused'])
        self.assertFalse(initial_export.pending(c.cache))
        (meta, tree, files), _ = environment_export.frozen_component(self.config, row, result)
        self.assertEqual(meta['repository_version'], row['repository_version'])
        self.assertEqual(tree.oid, current['git_xml']['tree'])
        self.assertEqual(files, baseline._file_rows(export.index_files(c.xml)))

    def test_incomplete_platform_export_has_no_seal(self):
        from crs_tools.workspace import initial_export
        original = initial_export.Checkpoint.obtain
        def fail(path):
            path.mkdir()
            (path/'Configuration.xml').write_bytes(b'incomplete')
            raise OSError('incomplete')
        with mock.patch.object(initial_export.Checkpoint, 'obtain', autospec=True,
                               side_effect=lambda checkpoint, _: original(checkpoint, fail)), self.assertRaises(OSError):
            self.complete_git(feature=True)
        self.assertFalse(initial_export.pending(self.case.cache))
        self.assertFalse((self.case.cache/'baseline.json').exists())

    def test_initial_git_export_is_temporary(self):
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace import environment_snapshot as snapshot
        c = self.case
        self.start()
        settings = dict(git_directory=c.cache.parent/'initial.git', environment='test')
        def export(cf, target, platform, allow_partial):
            shutil.copytree(c.xml,target,ignore=shutil.ignore_patterns(partial.MARKER))
            return dict(c.report, input=str(cf), output_dir=str(target))
        with mock.patch.object(ibcmd_backend,'Compiler') as compiler:
            compiler.return_value.__enter__.return_value.export_configuration.side_effect=export
            result = partial_workspace.initialize(dict(cache_directory=c.cache, generation=c.state['generation'],
                workspace_layout='git', git_export=settings, executable='unused'))
        folder=c.cache/'baselines'/result['baseline_id']
        self.assertFalse((folder/'xml').exists())
        manifest=baseline.header(c.cache)
        self.assertEqual(git_baseline.Source(manifest).blob(self.module),b'// original\r\n')
        component=partial_component(folder, profile='test', endpoint='tcp://localhost/test', number=1)
        self.assertEqual(component[1].oid,manifest['git_xml']['tree'])
        baseline.read(c.cache,verify_all_files=True)

    def test_partial_git_resumes_sealed_report_and_rechecks_coverage(self):
        from crs_tools.workspace import baseline_publication
        from crs_tools.exports.export_checkpoint import pending_partial
        self.start()
        c = self.case
        settings = dict(git_directory=c.cache.parent/'resume.git', environment='test')
        tool = c.cache.parent/'converter'
        tool.write_bytes(b'local')
        options = dict(cache_directory=c.cache, generation=c.state['generation'],
                       workspace_layout='git', git_export=settings, executable=str(tool))

        def export(cf, target, platform, allow_partial):
            shutil.copytree(c.xml, target, ignore=shutil.ignore_patterns(partial.MARKER))
            return dict(c.report, ok=True, input=str(cf), output_dir=str(target))

        with mock.patch.object(ibcmd_backend, 'Compiler') as factory:
            driver = factory.return_value.__enter__.return_value
            driver.executable, driver.timeout_seconds = tool, 30
            driver.export_configuration.side_effect = export
            with mock.patch.object(partial_workspace, 'coverage', side_effect=RuntimeError('check')):
                with self.assertRaisesRegex(RuntimeError, 'check'):
                    partial_workspace.initialize(options)
            self.assertTrue(pending_partial(c.cache))
            with mock.patch.object(baseline_publication, 'publish_initial_git', side_effect=RuntimeError('stage')):
                with self.assertRaisesRegex(RuntimeError, 'stage'):
                    partial_workspace.initialize(options)
            with mock.patch.object(partial_workspace, 'coverage', wraps=partial_workspace.coverage) as verify:
                result = partial_workspace.initialize(options)
                verify.assert_called_once()
            driver.export_configuration.assert_called_once()
        self.assertFalse(pending_partial(c.cache))
        self.assertEqual(result['kind'], 'partial')
        baseline.read(c.cache, verify_all_files=True)

    def test_git_commit_delta_and_retry_without_xml_tree(self):
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.workspace import environment_sources
        from crs_tools.workspace import rlm_workspace as view
        from crs_tools.workspace.git_repository import Git

        self.start()
        self.config['environment_sync'] = {'environment':'test'}
        self.params = {}
        self.repository.session.version.return_value = self.case.state['repository_version']
        self.run_init()
        cache = self.cache.directory
        source = cache.parent/'analysis'
        config = dict(environment='test', git_directory=cache.parent/'test.git', source_directory=source)
        main = dict(self.config, rlm=dict(directory=source/'cf', index_directory=cache.parent/'index'))
        git = Git(config['git_directory'], 'storage/test')
        git.initialize()

        def publish(number):
            manifest = baseline.header(cache)
            folder = cache/'baselines'/manifest['baseline_id']
            component = partial_component(folder, binding=manifest, profile='test',
                                                   endpoint='tcp://localhost/test', number=number)
            commit = snapshot.publish(git,'test',[component],expected=git.head())
            return folder, dict(branch=git.source_branch,commit=commit)

        def refresh(*, fail=False):
            def project(settings, basis):
                manifest = baseline.header(cache)
                folder = cache/'baselines'/manifest['baseline_id']
                files,branches = view._inventory(folder,manifest)
                state = dict(status='ready',files={k:r['sha256'] for k,r in files.items()})
                marker=source/'state.json'
                old=json.loads(marker.read_bytes()) if marker.exists() else None
                view.project(git_baseline.source(folder,manifest),source/'cf',files,branches,marker,state,old)
                view._save(marker,state)
                return dict(status='failed',error='interrupted') if fail else dict(status='ready')
            with mock.patch.object(view,'refresh',side_effect=project):
                environment_sources.refresh(config,main,result)

        folder,result = publish(1)
        refresh()
        before = baseline.header(cache)
        self.assertEqual(before['git_xml']['commit'], result['commit'])
        (folder/'xml').rename(folder/'offline')
        self.assertTrue(self.run_init()['reused'])
        baseline.read(cache,verify_all_files=True)
        with self.assertRaises(ValueError):
            git_baseline.Source(dict(before,git_xml=dict(before['git_xml'],tree='0'*40)))
        self.repository.session.version.return_value=str(uuid.uuid4())
        self.advance()
        with mock.patch.object(partial_delta,'freeze',side_effect=AssertionError('XML tree')):
            self.run_init()
        next_folder,result=publish(2)
        self.assertFalse((next_folder/'xml').exists())
        with self.assertRaisesRegex(ValueError,'interrupted'):
            refresh(fail=True)
        self.assertIsNone(baseline.header(cache)['git_xml']['commit'])
        self.assertEqual(json.loads((source/'.crs-sources.json').read_bytes())['status'],'pending')
        refresh()
        self.assertEqual(baseline.header(cache)['git_xml']['commit'],result['commit'])
        self.assertEqual(git_baseline.Source(before).blob(self.module),b'// original\r\n')
        self.assertEqual((source/'cf'/self.module).read_bytes(),b'// changed\r\n')
        with self.assertRaises(ValueError):
            git_baseline.Source(dict(before,git_xml=dict(before['git_xml'],commit=result['commit'])))
        with self.assertRaisesRegex(ValueError,'modified'):
            partial.frozen_bytes(git_baseline.Source(before),self.module,dict(sha256='0'*64,bytes=13))
        baseline.read(cache,verify_all_files=True)

    def test_clean_switch_reuse_and_delta_without_working_directory(self):
        self.start()
        self.config['environment_sync'] = {'environment':'test'}
        self.params = {}
        self.repository.session.version.return_value = self.case.state['repository_version']
        prior = baseline.read(self.case.cache)
        initial = self.run_init()
        self.assertTrue(initial['reused'])
        self.assertEqual(initial['baseline_id'], prior['baseline_id'])
        self.assertIsNone(initial['working_directory'])
        self.assertTrue(self.working.is_dir())
        self.working.rename(self.working.with_name('saved'))
        self.assertTrue(self.run_init()['reused'])
        self.repository.session.version.return_value = str(uuid.uuid4())
        self.advance()
        with mock.patch.object(partial_refresh, 'plan', side_effect=AssertionError('Editable files')):
            result = self.run_init()
        self.assertEqual(result['workspace_layout'], 'git')
        self.assertIsNone(result['working_directory'])
        self.assertEqual(result['updated_files'], [])
        self.assertEqual(result['changed_files'], [self.module])
        self.assertFalse(self.working.exists())
        self.assertTrue(self.run_init()['reused'])
        with self.assertRaisesRegex(ValueError, 'workspace.create'):
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache), baseline_id=result['baseline_id'],
                                     object_ids=[self.case.selected]))

    def test_git_switch_preserves_local_changes(self):
        self.start()
        self.config['environment_sync'] = {'environment':'test'}
        self.params = {}
        self.repository.session.version.return_value = self.case.state['repository_version']
        pointer = self.case.cache/'baseline.json'
        original = pointer.read_bytes()
        extra = self.working/'local'
        extra.write_bytes(b'local')
        with self.assertRaisesRegex(ValueError, 'clean working copy'):
            self.run_init()
        self.assertEqual(extra.read_bytes(), b'local')
        extra.unlink()
        (self.working/'Configuration.xml').write_bytes(b'local')
        with self.assertRaisesRegex(ValueError, 'clean working copy'):
            self.run_init()
        self.assertEqual(pointer.read_bytes(), original)
        self.assertEqual((self.working/'Configuration.xml').read_bytes(), b'local')

    def test_git_migration_keeps_pending_receipt_and_previous_files(self):
        self.start()
        self.config['environment_sync'] = {'environment':'test'}
        self.params = {}
        prior = baseline.header(self.case.cache)
        pointer = (self.case.cache/'baseline.json').read_bytes()
        files = {f:f.read_bytes() for f in self.working.rglob('*') if f.is_file()}
        with self.assertRaisesRegex(ValueError, 'separate cache'):
            self.run_init()
        self.repository.session.version.return_value = prior['repository_version']
        receipt = self.case.cache/'pending'/('a'*32)/'receipt.json'
        receipt.parent.mkdir(parents=True)
        receipt.write_text(json.dumps(dict(baseline_id=prior['baseline_id'])))
        with self.assertRaisesRegex(ValueError, 'receipt'):
            self.run_init()
        self.assertTrue(receipt.is_file())
        self.assertEqual((self.case.cache/'baseline.json').read_bytes(), pointer)
        self.assertEqual(files, {f:f.read_bytes() for f in self.working.rglob('*') if f.is_file()})

    def test_directory_still_required_for_standalone(self):
        self.params = {}
        with self.assertRaisesRegex(ValueError, 'directory is required'):
            self.run_init()
        self.repository.session.version.assert_not_called()

    def update_and_clean(self, **config):
        settings = dict(self.config, limits={}, auto_remove_previous_cf=True, **config)
        from crs_tools.workspace import sync as agent_sync
        with native.verified_generations():
            return agent_sync.finish_initialization(settings, baseline.initialize_workspace(self.repository, self.params, settings))

    def test_retire_after_delta_keeps_shared_xml_and_next_refresh(self):
        self.start(form=True)
        old = self.case.cf
        size = old.stat().st_size
        new = Path(self.advance()['base_cf'])
        self.assertTrue(old.exists())  # native refresh alone is insufficient
        with mock.patch.object(native.limits, 'file_digest', wraps=native.limits.file_digest) as hashed, \
                mock.patch.object(partial_snapshot, 'SCAN_BATCH', 1):
            result = self.update_and_clean()
        for path in (old, new):
            self.assertEqual(sum(call.args[0] == path for call in hashed.call_args_list), 1)
        self.assertEqual(result['cf_cleanup'], dict(status='removed', removed=1, bytes_removed=size))
        self.assertFalse(old.exists())
        self.assertTrue((old.parent/'repository-state.json').exists())
        self.assertTrue(new.is_file())
        self.assertTrue((self.case.xml/self.module).exists())
        baseline.read(self.case.cache, verify_all_files=True)
        self.assertEqual(self.update_and_clean()['cf_cleanup']['status'], 'unchanged')
        self.repository.session.version.return_value = str(uuid.uuid4())
        self.advance(version_only=True)
        second = self.update_and_clean()
        self.assertEqual(second['cf_cleanup']['removed'], 1)
        self.assertFalse(new.exists())
        baseline.read(self.case.cache, verify_all_files=True)

    def xml_update(self, **kw):
        self.repository.session.version.return_value = str(uuid.uuid4())
        self.advance()
        with mock.patch.object(partial_snapshot, 'SCAN_BATCH', 1):
            return self.update_and_clean(xml_compact_interval=3, **kw)

    def start_shared(self):
        self.start(form=True)
        first = self.xml_update()
        self.first_xml = Path(first['baseline_directory'])
        self.assertGreater(first['shared_directories'], 0)
        second = self.xml_update()
        self.second_xml = Path(second['baseline_directory'])
        links = partial.verify(self.second_xml.parent, second)['shared_directories']
        self.assertIn(first['baseline_id'], links.values())
        self.assertTrue(self.first_xml.exists())
        self.assertFalse(second['xml_compacted'])
        self.assertEqual(second['xml_cleanup']['removed'], 0)

    def test_xml_compaction_retains_existing_snapshots_and_removes_only_registered_deltas(self):
        self.start_shared()
        expected = (self.first_xml/self.module).read_bytes()
        third = self.xml_update()
        self.assertTrue(third['xml_compacted'])
        self.assertEqual(third['shared_directories'], 0)
        self.assertEqual(third['xml_cleanup'], dict(status='removed', removed=2))
        self.assertFalse(self.first_xml.parent.exists() or self.second_xml.parent.exists())
        self.assertTrue(self.case.folder.is_dir())
        current = Path(third['baseline_directory'])
        self.assertTrue((current/self.form_xml).samefile(self.case.xml/self.form_xml))
        self.assertEqual((current/self.module).read_bytes(), expected)
        self.assertEqual(self.update_and_clean(xml_compact_interval=3)['xml_cleanup']['status'], 'unchanged')
        self.assertGreater(self.xml_update()['shared_directories'], 0)
        baseline.read(self.case.cache, verify_all_files=True)

    def test_xml_cleanup_retries_after_failed_projection_and_interrupted_removal(self):
        self.start_shared()
        with mock.patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='failed')):
            failed = self.xml_update(rlm={'test': True})
        self.assertEqual(failed['xml_cleanup']['status'], 'deferred')
        self.assertTrue(self.first_xml.exists() and self.second_xml.exists())
        with mock.patch('crs_tools.workspace.xml_retention.shutil.rmtree', side_effect=PermissionError()):
            result = self.update_and_clean(xml_compact_interval=3)
        self.assertEqual(result['xml_cleanup']['status'], 'deferred')
        baseline.read(self.case.cache, verify_all_files=True)
        staged = next(self.case.folder.parent.glob('.retiring-*'))
        extra = staged/'xml'/'other.bsl'
        extra.write_bytes(b'local')
        self.assertEqual(self.update_and_clean(xml_compact_interval=3)['xml_cleanup']['status'], 'deferred')
        self.assertEqual(extra.read_bytes(), b'local')
        extra.unlink()
        self.assertEqual(self.update_and_clean(xml_compact_interval=3)['xml_cleanup']['removed'], 2)

    def test_xml_cleanup_stops_on_unregistered_consumer(self):
        self.start_shared()
        unknown = self.case.folder.parent/uuid.uuid4().hex
        unknown.mkdir()
        result = self.xml_update()
        self.assertEqual(result['xml_cleanup']['reason'], 'unknown_snapshot')
        self.assertTrue(self.first_xml.exists() and self.second_xml.exists() and unknown.exists())
        unknown.rmdir()
        self.assertEqual(self.update_and_clean(xml_compact_interval=3)['xml_cleanup']['removed'], 2)

    def test_xml_cleanup_preserves_unknown_files_and_cf_pending_manifest(self):
        self.start_shared()
        extra = self.second_xml/'local.bsl'
        with mock.patch('crs_tools.cache.cf_retention.finish',return_value=dict(status='deferred')):
            result = self.xml_update()
        self.assertTrue(self.second_xml.exists())
        self.assertEqual(result['xml_cleanup']['removed'], 0)
        extra.write_bytes(b'local')
        result = self.update_and_clean(xml_compact_interval=3)
        self.assertEqual(result['xml_cleanup']['status'], 'deferred')
        self.assertEqual(extra.read_bytes(), b'local')
        self.assertTrue(self.first_xml.exists())
        extra.unlink()
        self.assertEqual(self.update_and_clean(xml_compact_interval=3)['xml_cleanup']['removed'], 2)

    def test_compaction_fails_before_publication_on_modified_dependency(self):
        self.start_shared()
        before = (self.case.cache/'baseline.json').read_bytes()
        (self.first_xml/self.module).write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.xml_update()
        self.assertEqual((self.case.cache/'baseline.json').read_bytes(), before)
        self.assertTrue(self.first_xml.exists() and self.second_xml.exists())

    def pending(self):
        current = baseline.header(self.case.cache)
        token = 'a'*32
        folder = self.case.cache/'pending'/token
        folder.mkdir(parents=True)
        record = {k: current[k] for k in ('repository_id', 'platform', 'root_id', 'baseline_id')}
        record.update(schema=1, receipt_id=token, source_version=current['repository_version'])
        (folder/'receipt.json').write_text(json.dumps(record))

    def test_receipt_keeps_previous_cf(self):
        self.start()
        self.pending()
        self.advance()
        report = self.update_and_clean()
        self.assertEqual(report['cf_cleanup']['reason'], 'pending_receipt', report)
        self.assertTrue(self.case.cf.exists())

    def test_receipt_keeps_xml_dependency_chain_after_compaction(self):
        self.start_shared()
        self.pending()
        result = self.xml_update()
        self.assertTrue(result['xml_compacted'])
        self.assertEqual(result['xml_cleanup']['removed'], 0)
        self.assertTrue(self.first_xml.exists() and self.second_xml.exists())
        baseline.read(self.case.cache, verify_all_files=True)

    def test_automatic_cleanup_waits_for_rlm_and_retries_file_in_use(self):
        self.start()
        self.advance()
        with mock.patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='failed')):
            result = self.update_and_clean(rlm={'test': True})
        self.assertEqual(result['cf_cleanup']['status'], 'deferred')
        self.assertTrue(self.case.cf.exists())
        original = Path.unlink
        def guarded(path, **kw):
            if path == self.case.cf:
                raise PermissionError('occupied')
            original(path, **kw)
        with mock.patch.object(Path, 'unlink', guarded):
            with mock.patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='ready')):
                retry = self.update_and_clean(rlm={'test': True})
        self.assertTrue(retry['reused'])
        self.assertEqual(retry['cf_cleanup']['status'], 'deferred')
        self.assertTrue(self.case.cf.exists())
        with mock.patch('crs_tools.workspace.rlm_workspace.refresh', return_value=dict(status='ready')):
            self.assertEqual(self.update_and_clean(rlm={'test': True})['cf_cleanup']['removed'], 1)
        self.assertFalse(self.case.cf.exists())

    def test_cleanup_rejects_replaced_cf_and_concurrent_generation(self):
        self.start()
        self.config['auto_remove_previous_cf'] = True
        self.advance()
        result = self.run_init()
        old, new = self.case.cf, Path(result['base_cf'])
        disabled = dict(self.config, auto_remove_previous_cf=False)
        self.assertEqual(cf_retention.finish(disabled, result['baseline_id'])['status'], 'unchanged')
        self.assertTrue(old.is_file())
        def check():
            status = cf_retention.finish(self.config, result['baseline_id'])
            self.assertEqual(status['status'], 'deferred', status)
            self.assertTrue(old.exists() and new.exists())
        for path in (old, new):
            raw = path.read_bytes()
            path.write_bytes(b'changed')
            check()
            path.write_bytes(raw)
        alias = old.with_name('another.cf')
        os.link(old, alias)
        check()
        alias.unlink()
        self.repository.session.version.return_value = str(uuid.uuid4())
        self.advance()
        check()

    def test_git_failure_keeps_cf_until_verified_retry(self):
        self.start()
        self.advance()
        # This fixture publishes one snapshot and supplies no intermediate revisions.
        environment = dict(environment='demo', components={'src/cf':'primary'}, commit_mode='combined',
                           git_directory=self.case.work/'missing.git')
        settings = dict(self.config, limits={}, auto_remove_previous_cf=True, environment_sync=environment)
        request = dict(action='workspace.init', params=dict(allow_partial=True))
        head = dict(native.repository_binding(self.repository), path='src/cf', action='refresh',
                    number=2, previous_number=1)
        def execute(req, cfg):
            self.assertEqual(req['action'], 'workspace.init')
            self.assertEqual(cfg['expected_workspace_head'], head)
            return baseline.initialize_workspace(self.repository, self.params, cfg)
        with mock.patch.object(agent_cli, 'python_repository_backend', side_effect=execute), \
                mock.patch('crs_tools.workspace.sync.checked_plan', return_value=dict(components=[head],commit='a'*40)), \
                mock.patch('crs_tools.workspace.sync.publish_plan', side_effect=[
                    agent_cli.CLIError('workspace_conflict', 'moved'), dict(ready=True)]):
            result = agent_cli.run_configured(request, settings)
            self.assertEqual(result['sync']['failed_stage'], 'git')
            self.assertEqual(result['sync']['diagnostic']['stage'], 'git.publish')
            self.assertFalse(result['sync']['diagnostic']['persisted'])  # No mirror in this fixture.
            self.assertEqual(result['cf_cleanup']['status'], 'deferred')
            self.assertTrue(self.case.cf.exists())
            self.assertIn('pending_cf', json.loads((self.case.cache/'baseline.json').read_bytes()))
            self.assertEqual(agent_cli.run_configured(request, settings)['cf_cleanup']['removed'], 1)
        self.assertFalse(self.case.cf.exists())

    def test_version_changed_since_plan_rejected_before_refresh(self):
        self.start()
        expected = native.repository_binding(self.repository)
        self.repository.session.version.return_value = str(uuid.uuid4())
        with mock.patch.object(native, 'refresh_delta', side_effect=AssertionError('unexpected refresh')), \
                self.assertRaisesRegex(baseline.WorkspaceBindingError, 'since preview'):
            baseline.initialize_workspace(self.repository, self.params, dict(self.config, expected_workspace_head=expected))

    def test_two_modules_keeps_layout_and_sparse_edits_without_full_export(self):
        self.start(form=True)
        c = self.case
        (self.working/'Configuration.xml').write_bytes(b'my local edits')
        work = self.working/self.module
        work.parent.mkdir(parents=True)
        shutil.copyfile(c.xml/self.module, work)
        with mock.patch.object(native, 'refresh_delta', side_effect=lambda *a, **k: self.advance()) as delta:
            result = self.run_init()
            delta.assert_called_once()
            again = self.run_init()
            delta.assert_called_once()
        self.assertTrue(result['incremental'])
        self.assertFalse(result['reused'])
        self.assertEqual(result['linked_files'], result['file_count'] - 2)
        self.assertTrue(again['reused'])
        self.assertEqual(again['baseline_id'], result['baseline_id'])
        self.assertEqual(result['changed_files'], sorted([self.module, self.form_module]))
        self.assertEqual(result['updated_files'], [self.module])
        dest = Path(result['baseline_directory'])
        self.assertTrue(os.path.samefile(c.xml/self.form_xml, dest/self.form_xml))
        self.assertTrue(os.path.samefile(c.xml/'Configuration.xml', dest/'Configuration.xml'))
        self.assertFalse(os.path.samefile(c.xml/self.module, dest/self.module))
        self.assertFalse(os.path.samefile(work, dest/self.module))
        self.assertEqual(work.read_bytes(), b'// changed\r\n')
        self.assertEqual((c.xml/self.module).read_bytes(), b'// original\r\n')
        self.assertEqual((dest/self.form_module).read_bytes(), b'\xef\xbb\xbf// new')
        self.assertEqual((self.working/'Configuration.xml').read_bytes(), b'my local edits')
        self.assertFalse((self.working/self.form_module).exists())
        self.assertTrue(c.cf.exists())
        manifest = baseline.read(c.cache, verify_all_files=True)
        data = partial.verify(dest.parent, manifest)
        self.assertEqual({k:v['version'] for k,v in data['entries'].items() if v['owner_id']},
                         native.record_versions(self.cache.load_index()['objects']))
        partial.verify_working_directory(dest.parent, self.working)

    def test_already_refreshed_cache_synchronizes_dump_info(self):
        self.start(dump=True)
        self.advance()
        with mock.patch.object(native,'refresh_delta',side_effect=AssertionError('second fetch')):
            result = self.run_init()
        dest = Path(result['baseline_directory'])
        dump = 'ConfigDumpInfo.xml'
        self.assertEqual((dest/dump).read_bytes(), (self.working/dump).read_bytes())
        self.assertNotEqual((dest/dump).read_bytes(), (self.case.xml/dump).read_bytes())
        self.assertFalse(os.path.samefile(dest/dump, self.working/dump))
        self.assertFalse((self.working/self.module).exists())

    def test_version_only_keeps_all_files(self):
        self.start()
        self.advance(version_only=True)
        result = self.run_init()
        self.assertEqual(result['changed_files'], [])
        self.assertEqual(result['linked_files'], result['file_count'])

    def test_shared_baseline_materializes_independent_files_and_detects_damage(self):
        self.start()
        self.advance()
        with mock.patch.object(partial_snapshot,'SCAN_BATCH',1):
            result = self.run_init()
        self.assertGreater(result['shared_files'],0)
        self.assertEqual(result['linked_files']+result['shared_files']+len(result['changed_files']),result['file_count'])
        folder = Path(result['manifest_file']).parent
        data = partial.verify(folder,result,all_files=True)
        name = 'Languages/Русский.xml'
        oid, = data['files'][name]['owner_ids']
        request = dict(cache_directory=str(self.cache.directory),baseline_id=result['baseline_id'],object_ids=[oid])
        partial_workspace.materialize(request)
        original = (self.case.xml/name).read_bytes()
        self.assertEqual((self.working/name).read_bytes(),original)
        self.assertFalse(os.path.samefile(self.working/name,self.case.xml/name))
        (self.case.xml/name).write_bytes(b'damaged')
        with self.assertRaises(ValueError):
            partial_workspace.materialize(request)
        with self.assertRaises(ValueError):
            partial.verify(folder,result,all_files=True)
        self.assertEqual((self.working/name).read_bytes(),original)

    def test_shared_publication_failure_never_unlinks_source(self):
        self.start()
        self.advance()
        with mock.patch.object(partial_snapshot,'SCAN_BATCH',1), \
                mock.patch.object(baseline_publication, 'publish',side_effect=OSError('publish failed')), self.assertRaises(OSError):
            self.run_init()
        self.assert_original()
        baseline.read(self.cache.directory,verify_all_files=True)

    def test_no_silent_form_layout_change(self):
        self.start(form=True)
        self.advance(layout=True)
        with self.assertRaisesRegex(partial_delta.UnsupportedDelta, 'module-only') as err:
            self.run_init()
        self.assertIn('layout', str(err.exception.__cause__))
        self.assert_original()

    def test_body_change_requires_separate_initialization(self):
        self.start()
        self.advance(body=True)
        with self.assertRaises(partial_delta.UnsupportedDelta):
            self.run_init()
        self.assert_original()

    def test_conflict_retains_input(self):
        self.start()
        self.advance()
        path = self.working/self.module
        path.parent.mkdir(parents=True)
        path.write_bytes(b'local edit')
        with self.assertRaises(partial_refresh.WorkspaceConflict) as error:
            self.run_init()
        self.assertEqual(error.exception.paths,[self.module])
        self.assertEqual(path.read_bytes(), b'local edit')
        self.assert_original()

    def test_broken_link_and_stale_server_both_keep_previous_snapshot(self):
        self.start()
        self.advance()
        with mock.patch('os.link',side_effect=OSError('no hardlinks')), self.assertRaises(partial_delta.UnsupportedDelta):
            self.run_init()
        self.assert_original()
        self.repository.check_version.side_effect = ValueError('server advanced')
        with self.assertRaisesRegex(ValueError,'server advanced'):
            self.run_init()
        self.assert_original()

    def test_failed_publication_restores_marker(self):
        self.start()
        self.advance()
        work = self.working / self.module
        work.parent.mkdir(parents=True)
        shutil.copyfile(self.case.xml/self.module, work)
        with mock.patch.object(baseline_publication, 'publish',side_effect=OSError('publication failed')), self.assertRaises(OSError):
            self.run_init()
        self.assert_original()
        self.assertEqual(work.read_bytes(), (self.case.xml/self.module).read_bytes())

    def test_tampered_frozen_file_is_not_linked(self):
        self.start()
        self.advance()
        (self.case.xml/'Languages/Русский.xml').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Frozen partial'):
            self.run_init()
        self.assert_original()

    def test_publication_failure_does_not_replace_a_concurrent_edit(self):
        self.start()
        self.advance()
        work = self.working / self.module
        work.parent.mkdir(parents=True)
        shutil.copyfile(self.case.xml/self.module, work)

        def edit(*args):
            self.assertEqual(work.read_bytes(), b'// changed\r\n')
            work.write_bytes(b'local edit after update')
            raise OSError('publish failed')

        with mock.patch.object(baseline_publication, 'publish', side_effect=edit), self.assertRaises(OSError):
            self.run_init()
        self.assert_original()
        self.assertEqual(work.read_bytes(), b'local edit after update')

    def test_previous_cf_and_sparse_marker_must_both_be_authentic(self):
        self.start()
        self.advance()
        marker = self.working / partial.MARKER
        before = marker.read_bytes()
        marker.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'another partial baseline'):
            self.run_init()
        marker.write_bytes(before)
        original = self.case.cf.read_bytes()
        self.case.cf.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'baseline CF'):
            self.run_init()
        self.case.cf.write_bytes(original)
        self.assert_original()
