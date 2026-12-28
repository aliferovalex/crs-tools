"""Compare both final Git deltas against full, independently converted CF fixtures."""
import copy
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock
import uuid
from xml.etree import ElementTree as ET

import test_workspace_covered_delta as fixtures
import test_partial_structure_preparation as stored
from crs_tools.cache import repository_cache as native
from crs_tools.changes import partial_delta_inventory as inventory
from crs_tools.exports import configuration_export as export, partial_baseline, complete_types
from crs_tools.exports import structural_delta
from crs_tools.formats.xml_qnames import DUMP_INFO as D
from crs_tools.metadata import native_collections
from crs_tools.workspace import git_baseline, partial_delta, repository_baseline as baseline, rlm_workspace


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class FinalTreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model = stored.PartialStoredPreparationTests()
        model.setUp()
        cls.addClassCleanup(model.doCleanups)
        cls.owner, cls.child, form = model.add_catalog_with_form()
        module = form.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// previous\r\n')
        model.advance(*model.prepare())
        cls.image = model.case.image.copy()
        cls.objects = model.case.cache.load_index()['objects']

    def setUp(self):
        t = self.t = fixtures.CoveredWorkspaceTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.original = self.image.copy()
        t.state['objects'] = copy.deepcopy(self.objects)
        root = t.state['root_id']
        self.stream = self.child+'.0'
        self.old = 'Catalogs/NewStoredCatalog'
        self.new = 'Catalogs/NewOwner'
        self.module = '/Forms/Main/Ext/Form/Module.bsl'
        self.sync = dict(environment='sample', git_directory=t.work/'mirror.git')
        tool = t.work/'1cv8.exe'
        tool.touch()
        t.config.update(environment_sync=self.sync, designer=str(tool))
        for key in t.state['objects'][root]['externals']:
            del t.original[key]
        t.state['objects'][root]['externals'] = {}
        t.original['versions'] = native.service_versions(t.original,t.state['objects'])

    def oracle(self, cf):
        path = self.t.work / uuid.uuid4().hex
        if getattr(self,'platform_tool',None):
            baseline.platform_export.export(Path(cf), path, self.platform_tool, 120)
        else:
            self.t.driver.export_configuration(cf, path, self.t.platform, allow_partial=True)
        return path

    def start(self, complete):
        t = self.t
        if getattr(self,'platform_tool',None):
            published = t.cache.publish(t.original,t.state)
            t.config['designer'] = self.platform_tool
            baseline.initialize(dict(t.config, generation=published['generation'],
                workspace_layout='git', git_export=self.sync, cf_exporter=self.platform_tool, executable=''))
        elif complete:
            published = t.cache.publish(t.original,t.state)
            xml = self.oracle(published['base_cf'])
            with mock.patch.object(baseline.platform_export,'export',
                                   side_effect=lambda cf,path,*args: shutil.copytree(xml,path)):
                t.first = baseline.initialize(dict(t.config, generation=published['generation'],
                    workspace_layout='git', git_export=self.sync, cf_exporter='1cv8.exe', executable=''))
        else:
            t.start(git_export=self.sync)
        header = baseline.header(t.cache.directory)
        self.before = git_baseline.Source(header)
        files, _ = rlm_workspace._inventory(t.cache.directory/'baselines'/header['baseline_id'],header)
        self.project(self.before, files)

    def project(self, source, files):
        state = dict(status='ready',files={p:r['sha256'] for p,r in files.items()})
        dest = self.t.work/'cf'
        rlm_workspace.project(source, dest, files, {}, self.t.work/'projection.json', state,
                              getattr(self,'previous',None))
        self.assertEqual({p.relative_to(dest).as_posix():native.digest(p.read_bytes())
                          for p in dest.rglob('*') if p.is_file()},state['files'])
        self.previous = state

    def publish(self, image, state):
        t = self.t
        state['repository_version'] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image,state['objects'])
        t.next = t.cache.publish(image,state)
        t.repository.session.version.return_value = state['repository_version']
        self.xml = self.oracle(t.next['base_cf'])

    def designer(self, work, exe, timeout, step, *args):
        if step in ('create', 'load'):
            return
        dest = Path(args[args.index('/DumpConfigToFiles')+1])
        if step == 'inventory':
            shutil.copyfile(self.xml/'ConfigDumpInfo.xml', dest/'ConfigDumpInfo.xml')
            return
        self.assertEqual(step, 'selection')
        selection = Path(args[args.index('-listFile')+1]).read_text(encoding='utf-8-sig').splitlines()
        self.assertTrue(any(label.startswith('Configuration.') for label in selection))
        paths = ['Configuration.xml']
        if (self.xml/(self.new+'.xml')).exists():
            self.assertIn('Catalog.NewOwner.Form.Main', selection)
            paths.append(self.new+'.xml')
            paths.extend(p.relative_to(self.xml).as_posix() for p in (self.xml/self.new).rglob('*') if p.is_file())
        for path in paths:
            if getattr(self,'omit',None) == path:
                continue
            (dest/path).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(self.xml/path, dest/path)

    def update(self):
        t = self.t
        if getattr(self,'platform_tool',None):
            with mock.patch.object(baseline,'initialize',side_effect=AssertionError('Full initialization')):
                return baseline.initialize_workspace(t.repository, {}, t.config)
        with mock.patch.object(baseline.platform_export,'_run',side_effect=self.designer), \
                mock.patch.object(baseline,'initialize',side_effect=AssertionError('Full initialization')):
            return baseline.initialize_workspace(t.repository, {}, t.config)

    def verify(self, complete):
        t = self.t
        result = self.update()
        self.assertTrue(result['incremental'])
        header = baseline.header(t.cache.directory)
        current = git_baseline.Source(header)
        folder = t.cache.directory/'baselines'/header['baseline_id']
        data = complete_types.read(folder,header) if complete else partial_baseline.verify(folder,header)
        reference = export.index_files(self.xml)
        self.assertEqual(set(reference),set(data['files']))
        self.assertEqual(current.changed(self.before.tree),set(result['changed_files']))
        self.project(current, data['files'])
        def rows(raw):
            return sorted((e.get('id'),e.get('name'),e.get('configVersion'))
                          for e in ET.fromstring(raw).iter(D+'Metadata'))
        outputs = {}
        current.read_files(data['files'],lambda p,raw:outputs.update({p:raw}))
        for path in reference:
            if path == 'ConfigDumpInfo.xml':
                self.assertEqual(rows(outputs[path]),rows(reference[path]))
            else:
                self.assertEqual(outputs[path], reference[path], path)
        self.assertTrue(self.update()['reused'])
        self.before = current
        return data

    def exercise(self, complete):
        self.start(complete)
        t = self.t
        image = t.compile(t.cache.load_state()[1], {self.old+self.module:lambda _:b'// edited\r\n'})
        state = copy.deepcopy(t.state)
        image[self.owner] = image[self.owner].replace(b'"NewStoredCatalog"', b'"NewOwner"')
        state['objects'][self.owner]['local'] = str(uuid.uuid4())
        state['objects'][self.child]['externals'][self.stream] = str(uuid.uuid4())
        self.publish(image,state)
        self.assertIn(b'edited',(self.xml/(self.new+self.module)).read_bytes())
        if complete and not getattr(self,'platform_tool',None):
            self.omit = self.new+self.module
            previous = baseline.header(t.cache.directory)
            with self.assertRaises(partial_delta.UnsupportedDelta):
                self.update()
            self.assertEqual(previous, baseline.header(t.cache.directory))
            self.omit = None
        moved = self.verify(complete)
        self.assertEqual(moved['files'][self.new+self.module]['owner_ids'],[self.child])
        root = state['root_id']
        for oid in (self.child,self.owner):
            record = state['objects'].pop(oid)
            for key in (oid,*record['externals']):
                image.pop(key)
        image[root] = native_collections.project_root_members(image[root],root,t.platform,state['objects'])
        state['objects'][root]['local'] = str(uuid.uuid4())
        self.publish(image,state)
        deleted = self.verify(complete)
        self.assertFalse({self.owner,self.child,self.stream} & deleted['entries'].keys())
        self.assertFalse(any(self.owner in ids for ids in deleted['type_owners'].values()))

    def test_partial(self):
        self.exercise(False)

    def test_complete(self):
        self.exercise(True)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_complete_designer(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.exercise(True)

    def test_invalid_moves_are_not_deletions_or_new_identities(self):
        self.start(False)
        t = self.t
        previous = t.state['objects']
        state = copy.deepcopy(t.state)
        current = state['objects']
        image = t.original.copy()

        def plan():
            links = inventory.dependencies(previous, current, state['root_id'], t.data['entries'])
            return structural_delta.plan(t.data, previous, state, lambda k:(None,t.original[k]),
                                         lambda k:(None,image[k]), links, {self.owner}, self.before)

        for label, reason in ((b'CRSAPI_TestCatalog','Conflicting subtree'),
                              (b'NEWSTOREDCATALOG','Case-only')):
            image[self.owner] = t.original[self.owner].replace(b'"NewStoredCatalog"', b'"'+label+b'"')
            with self.assertRaisesRegex(ValueError,reason):
                plan()
        current[self.child]['parent_id'] = state['root_id']
        with self.assertRaisesRegex(ValueError,'ownership or class'):
            plan()
        current[self.child] = previous[self.child].copy()
        current[self.child]['class_id'] = previous[self.owner]['class_id']
        with self.assertRaisesRegex(ValueError,'ownership or class'):
            plan()
        current[self.child] = previous[self.child].copy()
        original = t.data['files'][self.old+self.module]
        t.data['files'][self.old+self.module] = dict(original,owner_ids=[self.owner,self.child])
        with self.assertRaisesRegex(ValueError,'Ambiguous'):
            plan()
        t.data['files'][self.old+self.module] = original
        other = str(uuid.uuid4())
        current[other] = current.pop(self.child)
        current[other]['externals'] = {}
        with self.assertRaisesRegex(ValueError,'subtree replacement'):
            plan()
        self.assertEqual(self.before.tree,git_baseline.Source(baseline.header(t.cache.directory)).tree)
