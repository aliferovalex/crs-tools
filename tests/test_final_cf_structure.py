"""Compare both final Git deltas against full, independently converted CF fixtures."""
import copy
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
from time import perf_counter
import unittest
from unittest import mock
import uuid
from xml.etree import ElementTree as ET

import test_workspace_covered_delta as fixtures
import test_partial_structure_preparation as stored
from crs_tools.cache import repository_cache as native, shared_native
from crs_tools.changes import partial_delta_inventory as inventory
from crs_tools.exports import configuration_export as export, partial_baseline, complete_types
from crs_tools.exports import rename_dependencies, structural_delta
from crs_tools.formats.xml_qnames import DUMP_INFO as D
from crs_tools.metadata import native_collections
from crs_tools.workspace import git_baseline, partial_delta, repository_baseline as baseline, rlm_workspace
from crs_tools.workspace import complete_delta, environment_snapshot, history_git, native_revision, structural_history
from crs_tools.repository import repository_metadata
from crs_tools.exports import xml_inventory
from crs_tools.formats import native_metadata


def receipts(left, right):
    prior, current = left.state['objects'], right.state['objects']
    return {k:dict(id=k,deleted=k not in current,version=right.number,own_version=1 if k not in prior else 2,
                   class_id=v['class_id'],parent_id=v['parent_id'],
                   local=repository_metadata.wire_version(v['local']))
            for k,v in {**prior,**current}.items() if prior.get(k)!=current.get(k)}


def sample(git, mode, view, xml):
    files = {p:b for p,b in xml.items() if mode=='complete' or p!='ConfigDumpInfo.xml'}
    source = git_baseline.Tree(git,git.tree(files))
    parsed = complete_types.Declarations(view.state['objects'])
    for p,raw in files.items():
        if complete_types.declaration(p):
            parsed.collect(p,raw)
    identities = source.inventory()
    meta = dict(tree=source.tree,kind='cf',path='src/cf',profile='only',endpoint='local',
                coverage=mode,number=view.number,repository_version=view.version,
                files=len(files),index_sha256=environment_snapshot.index_hash(identities),
                **{k:view.state[k] for k in ('platform','repository_id','root_id')})
    data = parsed.finish(view.state,identities,{})
    data['type_owners'] = partial_baseline.replace_types({},view.state['objects'],parsed.types)
    return source,meta,data,files


class DependencyProofTests(unittest.TestCase):
    path = 'Catalogs/Consumer.xml'
    prefix = 'cfg:DocumentRef.Order'

    def xml(self, name):
        return (f'<Properties xmlns:v8="http://v8.1c.ru/8.1/data/core" '
                f'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
                f'<Name>Order</Name><Comment>Document.Order</Comment>'
                f'<v8:Type>cfg:CatalogRef.Order</v8:Type><v8:Type>cfg:DocumentRef.{name}</v8:Type>'
                f'</Properties>').encode()

    def plan(self):
        raw = self.xml('Order')
        data = dict(entries={'oid':dict(owner_id='oid',status='supported',outputs=[self.path])},
                    objects={'oid':dict(definition={'name':'Consumer'},entries=['oid'])},
                    files={self.path:dict(owner_ids=['oid'], sha256=native.digest(raw))})
        return rename_dependencies.Dependents(data, None, None, {self.path:'oid'},
            {self.path:raw},set(),{'Document.Order',self.prefix},0)

    def test_incomplete_or_unproven_projection_requires_export(self):
        deps = self.plan()
        target = self.xml('Sale')
        export = mock.Mock(return_value={self.path:target})
        with mock.patch.object(rename_dependencies.reference_name_projection,'project_covered',
                               return_value={self.path:target}):
            self.assertEqual(deps.apply({}, {}, '', export), {self.path:target})
        # The old qualified name survives in a comment. Only the typed slot changes.
        export.assert_called_once_with({'oid'})
        self.assertEqual(deps.projected,0)

    def test_stale_missing_and_changed_companion_refuse_publication(self):
        deps = self.plan()
        with mock.patch.object(rename_dependencies.reference_name_projection,'project_covered',return_value={}):
            with self.assertRaisesRegex(ValueError, 'Unresolved XML reference'):
                deps.apply({}, {}, '', lambda _:deps.originals)
            with self.assertRaisesRegex(ValueError, 'Missing or inconsistent'):
                deps.apply({}, {}, '', lambda _:{})
            module = 'Ext/Module.bsl'
            deps.data['entries']['oid']['outputs'].append(module)
            deps.data['files'][module] = dict(owner_ids=['oid'],sha256=native.digest(b'// Order'))
            with self.assertRaisesRegex(ValueError, 'companion'):
                deps.apply({}, {}, '', lambda _:{self.path:self.xml('Sale'),module:b'// Sale'})

    def test_unknown_producer_and_missing_edit_are_not_replacements(self):
        deps = self.plan()
        deps.data['files'][self.path]['owner_ids'].append('other')
        with self.assertRaisesRegex(ValueError, 'Ambiguous dependent'):
            rename_dependencies.bind(deps.data,None,{self.path},None,None,None,set(),0)
        deps.edited.add('oid')
        with self.assertRaisesRegex(ValueError, 'Missing edited'):
            deps.apply({}, {}, '', None)

    def test_role_command_is_typed_but_restriction_text_is_not(self):
        from crs_tools.changes.xml_metadata_references import ROLES
        old = 'Document.Order.Command.Run'
        raw = (f'<Rights xmlns="{ROLES}"><object><name>{old}</name>'
               f'<restriction>{old}</restriction></object></Rights>').encode()
        self.assertEqual(rename_dependencies._stale(raw, {'Document.Order'}),old)
        renamed = raw.replace(b'Document.Order', b'Document.Sale', 1)
        self.assertIsNone(rename_dependencies._stale(renamed, {'Document.Order'}))

    def test_same_version_cannot_hide_a_changed_body(self):
        deps = self.plan()
        deps.data['entries']['oid']['version'] = 'v1'
        state = dict(objects={'oid':dict(local='v1',externals={})},
                     entries={'oid':native.digest(b'edited')})
        with self.assertRaisesRegex(ValueError, 'without a new version'):
            rename_dependencies.bind(deps.data, None, {self.path}, state,
                lambda _:(None,b'old'),lambda _:(None,b'edited'),set(),0)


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

    def reference_fixture(self):
        from test_form_reference_types import platform_form

        model = stored.PartialStoredPreparationTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        catalog = model.case.materialize('Catalog')
        _, (doc, typed), _ = model.native_reference_attribute(catalog)
        label = model.case.coverage['objects'][doc]['definition']['name']
        self.assertIn(b'InlineA',typed)
        catalog.write_bytes(typed.replace(b'InlineA',label.encode()))
        model.advance(*model.prepare())
        layout = model.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        layout.write_bytes(platform_form(layout.read_text(encoding='utf-8-sig'),
                                          'cfg:DocumentRef.'+label).encode())
        model.advance(*model.prepare())
        t = self.t
        t.original = model.case.image.copy()
        t.state['objects'] = copy.deepcopy(model.case.cache.load_index()['objects'])
        root = t.state['root_id']
        for key in t.state['objects'][root]['externals']:
            del t.original[key]
        t.state['objects'][root]['externals'] = {}
        t.original['versions'] = native.service_versions(t.original,t.state['objects'])
        return doc, label, model.case.ids['CommonForm']

    def dependencies(self, complete, *, edit=False, fallback=False):
        doc, label, form = self.reference_fixture()
        t = self.t
        self.start(complete)
        image = t.original.copy()
        state = copy.deepcopy(t.state)
        if edit:
            stream = form+'.0'
            self.assertIn(b'"PlatformValue"', image[stream])
            image[stream] = image[stream].replace(b'"PlatformValue"', b'"EditedValue"')
            state['objects'][form]['externals'][stream] = str(uuid.uuid4())
        image[doc] = image[doc].replace(('"'+label+'"').encode(), b'"RenamedDocument"')
        state['objects'][doc]['local'] = str(uuid.uuid4())
        self.publish(image, state)
        for path in [t.form, 'Catalogs/CRSAPI_TestCatalog.xml']:
            raw = (self.xml/path).read_bytes()
            self.assertIn(b'cfg:DocumentRef.RenamedDocument',raw)
        if edit:
            self.assertIn(b'name="EditedValue"', (self.xml/t.form).read_bytes())
        self.assertIn(('<Name>'+label+'</Name>').encode(),
                      (self.xml/'Catalogs/CRSAPI_TestCatalog.xml').read_bytes())
        observed = []
        bind = rename_dependencies.bind
        def observe(*args):
            observed.append(bind(*args))
            return observed[-1]

        if fallback:
            patch = mock.patch.object(rename_dependencies.reference_name_projection,
                                      'project_covered', return_value={})
            patch.start()
            self.addCleanup(patch.stop)
        with mock.patch.object(rename_dependencies,'bind',side_effect=observe):
            data = self.verify(complete)
        deps, = observed
        self.assertGreaterEqual(deps.updated, 2)
        if fallback:
            self.assertGreaterEqual(deps.fallback, 2)
        else:
            self.assertGreaterEqual(deps.projected, 1 if edit else 2)
        for key in set(deps.keys.values()) - deps.edited:
            self.assertEqual(data['entries'][key]['version'],deps.data['entries'][key]['version'])

    def test_partial_dependencies(self):
        self.dependencies(False)

    def test_partial_dependencies_edited(self):
        self.dependencies(False,edit=True)

    def test_partial_dependencies_fallback(self):
        self.dependencies(False,fallback=True)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_complete_dependencies(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.dependencies(True)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_complete_dependencies_edited(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.dependencies(True,edit=True)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_complete_dependencies_fallback(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.dependencies(True,fallback=True)

    def test_partial_module_membership(self):
        self.final_module_membership(False)

    def test_complete_module_membership(self):
        self.final_module_membership(True)

    def final_module_membership(self, complete):
        self.start(complete)
        t = self.t
        key = self.owner+'.0'
        for present in (True,False):
            state = copy.deepcopy(t.state)
            image = t.original.copy()
            if present:
                image[key] = '// standalone'.encode('utf-8-sig')
                state['objects'][self.owner]['externals'][key] = str(uuid.uuid4())
            self.publish(image,state)
            data = self.verify(complete)
            self.assertEqual(key in data['entries'],present)

    def test_partial(self):
        self.exercise(False)

    def test_complete(self):
        self.exercise(True)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_complete_designer(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.exercise(True)

    def test_historical_rename_dependencies(self):
        self.historical_dependencies()

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_historical_rename_designer(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.historical_dependencies()

    def test_per_revision_renames_and_return_after_checkpoint(self):
        from crs_tools.changes.native_history import History
        from crs_tools.repository import metadata_context
        from test_repository_cache import docs, snapshot_descriptor

        doc, original, form = self.reference_fixture()
        t = self.t
        n = native_metadata
        for last in ('LastName', original):
            names = [original, 'MiddleName', last]
            state = copy.deepcopy(t.state)
            images, states, outputs, descriptions, items, versions = [], [], [], {}, {}, []
            for number, name in enumerate(names, 1):
                image = t.original.copy()
                state = copy.deepcopy(state)
                state['repository_number'] = number
                objects = state['objects']
                obj = objects[doc]
                image[doc] = image[doc].replace(('"'+original+'"').encode(), ('"'+name+'"').encode())
                obj['local'] = str(uuid.uuid4())
                self.publish(image, state)
                images.append(image)
                states.append(state)
                outputs.append(export.index_files(self.xml))
                versions.append(dict(number=number, id=state['repository_version'], user=doc,
                                     date='2026-03-23T09:00:00', labels=[], comment=name))
                fields = docs(doc, obj['parent_id'], obj['local'], obj['externals'])
                fields[0][2] = n.atom(obj['class_id'])
                fields[0][5:7] = [n.atom(number), n.atom(number)]
                fields[0][9] = n.atom(name, True)
                children = {}
                for key, child in objects.items():
                    if child['parent_id'] == doc:
                        children.setdefault(child['class_id'], []).append(key)
                fields[0][12] = metadata_context.children_row(children)
                descriptions[number] = fields
                items[number] = dict(snapshot_descriptor(doc, fields), name=name, deleted=False)
            store = shared_native.SharedCache(t.work/uuid.uuid4().hex, t.work/'pool')
            store.publish(images[-1], state)
            base = dict(store.load_metadata()[0], cf_sha256=None)
            views = [native_revision.View(base, None, v['objects'],
                      {doc:n.compress(image[doc])}, set(xml_inventory.owners(v['objects'])), i, v['repository_version'])
                     for i,(v,image) in enumerate(zip(states, images), 1)]
            history = History(t.repository.session, t.work)
            history.repository = t.repository
            history.versions = lambda *a, **kw: versions
            history.objects = lambda number, **kw: [items[number]]
            history.descriptions_at = lambda keys, number, *a, **kw: {k:items[number] for k in keys}
            t.repository.repository_id.return_value = base['repository_id']

            def records(repository, rows, head, folder, streams=None):
                for oid, row in rows.items():
                    self.assertEqual(oid, doc)
                    i = row['version']
                    yield oid, descriptions[i], n.compress(images[i-1][oid]), {}

            for mode in ('partial','complete'):
                with self.subTest(mode=mode, last=last), \
                        mock.patch.dict(os.environ, GIT_COMMITTER_DATE='2026-03-23T09:10:00+00:00'):
                    clean = self.sync_series(mode, views, outputs, base, store, history, records, resume=False)
                    retry = self.sync_series(mode, views, outputs, base, store, history, records, resume=True)
                    self.assertEqual(clean, retry)

    def sync_series(self, mode, views, outputs, base, store, history, records, *, resume, membership=None):
        from crs_tools.agent.config import CLIError
        from crs_tools.workspace import environment_export, revision_delta, sync
        snap = environment_snapshot
        t = self.t
        git = git_baseline.Git(t.work/uuid.uuid4().hex, 'storage/sample')
        git.initialize()
        samples = [sample(git, mode, view, xml) for view, xml in zip(views, outputs)]
        head, end, seed, _ = samples[-1]
        start, first, _, _ = samples[0]
        url = 'tcp://localhost/sample'
        first['endpoint'] = url
        meta = dict(first)
        del meta['tree']
        initial = snap.publish(git, 'sample', [(meta, snap.StagedTree(start.tree), start.inventory())], expected=None)
        pin = dict(base, kind=mode, baseline_id=uuid.uuid4().hex, cache_generation=base['generation'],
                   git_xml=dict(tree=head.tree))
        if membership != []:
            pin['git_xml']['removal_sha256'] = snap.removal_digest(
                first, end, samples[0][3].keys()-samples[-1][3].keys())
        config = dict(environment='sample', git_directory=git.directory, components={'src/cf':'only'},
                      document=dict(repositories={'only':dict(url=url, platform=base['platform'])}),
                      required_baseline=pin, checkpoint_claims={})
        settings = dict(t.config, url=url, platform=base['platform'], cache_directory=t.cache.directory)
        calls = []
        last = len(samples)
        stop = last-1 if membership == [] else last

        def basis(row, settings):
            data = dict(files=head.inventory(), pin=pin) if mode=='complete' else dict(seed, pin=pin)
            return head, data, base, store

        def probe(name, prior):
            return sync.read_head(t.repository.session, t.work, prior, include_revisions=True)

        def project(row, folder):
            calls.append(row['number'])
            if resume and row['number'] == stop and calls.count(stop) == 1:
                raise ValueError('interrupted')
            if not row.get('historical'):
                self.assertEqual(row['number'], last)
                meta = dict(end, endpoint=url)
                del meta['tree']
                return (meta, snap.StagedTree(head.tree), head.inventory()), {}
            return environment_export.export_component(t.repository, row, settings, folder)

        def run():
            return sync.synchronize(config, dict(dry_run=False), probe, project, CLIError)

        with ExitStack() as stack:
            for key, value in [('crs_tools.changes.native_history.History', history),
                               ('crs_tools.workspace.revision_delta.History', history),
                               ('crs_tools.repository.repository_user_rpc.author_names', {}),
                               ('crs_tools.repository.repository_user_rpc.scoped_authors', False),
                               ('crs_tools.workspace.baseline_reader.complete_index', seed)]:
                stack.enter_context(mock.patch(key, return_value=value))
            stack.enter_context(mock.patch.object(revision_delta, '_configuration_basis', basis))
            stack.enter_context(mock.patch.object(revision_delta, 'records', records))
            from crs_tools.exports import object_rows
            converted = stack.enter_context(mock.patch.object(object_rows, 'convert_rows', wraps=object_rows.convert_rows))
            predecessor = stack.enter_context(mock.patch.object(
                native_revision, 'predecessor', wraps=native_revision.predecessor))
            expected_calls = list(range(2,last+1))
            if resume:
                with self.assertRaisesRegex(CLIError, 'interrupted'):
                    run()
                self.assertEqual(git.head(), initial)
                expected_calls.insert(stop-1,stop)
                if membership is None and samples[0][3].keys() == samples[-1][3].keys():
                    original = structural_history.project_transition

                    def corrupt(*args, **kwargs):
                        transition, changes = original(*args, **kwargs)
                        changes[t.form] += b' '
                        return transition, changes

                    with mock.patch.object(structural_history, 'project_transition', corrupt), \
                            self.assertRaisesRegex(CLIError, 'differs from final XML'):
                        run()
                    self.assertEqual(git.head(), initial)
                    expected_calls.append(last)
            with mock.patch.object(snap, 'membership_digest', wraps=snap.membership_digest) as digest:
                run()
            if membership == [] and mode == 'partial':
                self.assertEqual(predecessor.call_count, 1)
                self.assertEqual(converted.call_count, 2)
            pairs = [(n-1,n) for n in ((2,3) if membership is None else membership)]
            self.assertEqual([(c.args[0]['number'], c.args[1]['number']) for c in digest.call_args_list],
                             ([p for p in pairs if p[1] == last] if resume else pairs) + pairs)
            self.assertEqual(calls, expected_calls)
            commits = git.execute('rev-list','--reverse',initial+'..'+git.head()).stdout.splitlines()
            self.assertEqual(len(commits),last-1)
            for commit, (tree, expected, _, xml) in zip(commits, samples[1:]):
                current = snap.read_snapshot(git, commit.decode(), 'sample')['src/cf']
                self.assertEqual(current['tree'],tree.tree)
                self.assertEqual(current['repository_version'],expected['repository_version'])
                self.assertEqual(current['index_sha256'],expected['index_sha256'])
                if membership is not None:
                    self.assertEqual(git.files(current['tree']), xml)
                else:
                    self.assertEqual(git_baseline.Tree(git,current['tree']).blob(t.form),xml[t.form])
            done = git.head()
            run()
            self.assertEqual(git.head(),done)
            self.assertEqual(calls,expected_calls)
            return commits

    def test_per_revision_stable_catalog_and_module(self):
        self.membership_series('stable')

    def test_per_revision_existing_owner_streams(self):
        for scenario in ('gain','loss'):
            with self.subTest(scenario=scenario):
                self.membership_series(scenario)

    def test_per_revision_transient_membership(self):
        for scenario in ('insert','remove','transient'):
            with self.subTest(scenario=scenario):
                self.membership_series(scenario)

    def membership_series(self, scenario):
        from crs_tools.changes.native_history import History
        from crs_tools.repository import metadata_context
        from test_repository_cache import docs, snapshot_descriptor

        t, n = self.t, native_metadata
        root, owner, child = t.state['root_id'], self.owner, self.child
        stages = dict(insert=[0,1,2], remove=[2,1,0], transient=[0,2,3,4,0], stable=[2,5,2,3],
                      gain=[2,6,2], loss=[6,2,6])[scenario]
        images, states, outputs, versions, events, descriptions = [], [], [], [], {}, {}
        last = {}
        edited = t.original[self.stream].replace(b'previous', b'modified')
        self.assertNotEqual(edited, t.original[self.stream])
        for number, stage in enumerate(stages, 1):
            image = t.original.copy()
            state = copy.deepcopy(t.state)
            objects = state['objects']
            for oid in ([] if stage >= 2 else [child]) + ([] if stage else [owner]):
                for key in (oid,*objects.pop(oid)['externals']):
                    del image[key]
            image[root] = native_collections.project_root_members(image[root],root,t.platform,objects)
            label = 'ObjB' if stage == 4 else 'ObjA'
            form_name = 'OwnerSpecificForm' if scenario == 'remove' else 'Main'
            if stage >= 2:
                image[child] = image[child].replace(b'"Main"', b'"'+form_name.encode()+b'"')
            if stage:
                image[owner] = native_collections.project_members(
                    image[owner],owner,'Catalog',t.platform,objects).replace(b'NewStoredCatalog',label.encode())
            if stage == 6:
                key = owner+'.0'
                image[key] = '// standalone'.encode('utf-8-sig')
                objects[owner]['externals'][key] = str(uuid.uuid4())
            elif stage >= 3:
                image[self.stream] = edited
            if stage == 5:
                from crs_tools.metadata import native_identity
                body, = n.Parser(image[owner].decode('utf-8-sig')).documents()
                common = native_identity.common_identity(body,owner,label)
                common[4] = n.atom('Recorded only in the intermediate version',True)
                image[owner] = n.text_bytes([body])
            prior = states[-1]['objects'] if states else {}
            for oid in objects.keys() & prior.keys():
                obj = objects[oid]
                obj['local'] = str(uuid.uuid4()) if images[-1][oid] != image[oid] else prior[oid]['local']
                for key in obj['externals']:
                    obj['externals'][key] = (str(uuid.uuid4()) if images[-1].get(key) != image[key]
                                             else prior[oid]['externals'][key])
            state['repository_number'] = number
            self.publish(image,state)
            images.append(image)
            states.append(state)
            outputs.append(export.index_files(self.xml))
            versions.append(dict(number=number, id=state['repository_version'], user=root,
                                 date='2026-03-23T09:00:00', labels=[], comment=str(number)))
            events[number] = {}
            for oid in (root, owner, child):
                if oid not in objects:
                    if oid in prior:
                        events[number][oid] = dict(last[oid], version=number, deleted=True)
                    continue
                obj = objects[oid]
                if obj == prior.get(oid):
                    continue
                name = {root:'Configuration',owner:label,child:form_name}[oid]
                fields = docs(oid, obj['parent_id'], obj['local'], obj['externals'])
                fields[0][2] = n.atom(obj['class_id'])
                fields[0][5:7] = [n.atom(number),n.atom(last[oid]['own_version']+1 if oid in prior else 1)]
                fields[0][9] = n.atom(name, True)
                features = sorted({key.partition('.')[0] for key in obj['externals']} - {oid})
                fields[0][13] = [n.atom(len(features)), *(n.atom(k) for k in features)]
                children = {}
                for key, sub in objects.items():
                    if sub['parent_id'] == oid:
                        children.setdefault(sub['class_id'], []).append(key)
                fields[0][12] = metadata_context.children_row(children)
                descriptions[number,oid] = fields
                last[oid] = events[number][oid] = dict(snapshot_descriptor(oid, fields), name=name, deleted=False)
        store = shared_native.SharedCache(t.work/uuid.uuid4().hex, t.work/'pool')
        store.publish(images[-1],state)
        base = dict(store.load_metadata()[0], cf_sha256=None)
        views = [native_revision.View(base,None,v['objects'],
                 {k:n.compress(image[k]) for k in xml_inventory.owners(v['objects'])},
                 set(xml_inventory.owners(v['objects'])),i,v['repository_version'])
                 for i,(v,image) in enumerate(zip(states,images),1)]
        history = History(t.repository.session,t.work)
        history.repository = t.repository
        history.versions = lambda *a, **kw: versions
        history.objects = lambda number, **kw: list(events[number].values())
        history.descriptions_at = lambda keys, number, *a, **kw: {
            k:next(events[i][k] for i in range(number,0,-1) if k in events[i]) for k in keys}
        t.repository.repository_id.return_value = base['repository_id']

        def records(repository, rows, head, folder, streams=None):
            for oid, row in rows.items():
                self.assertFalse(row['deleted'])
                i = row['version']
                image = images[i-1]
                extra = {k:n.compress(image[k]) for k in (streams or {}).get(oid,{})}
                yield oid, descriptions[i,oid], n.compress(image[oid]), extra

        membership = [i for i in range(2,len(stages)+1) if stages[i-1]!=3]
        if scenario == 'stable':
            membership = []
            self.assertIn(b'Recorded only', outputs[1]['Catalogs/ObjA.xml'])
            self.assertEqual(outputs[0]['Catalogs/ObjA.xml'],outputs[2]['Catalogs/ObjA.xml'])
        with mock.patch.object(baseline.platform_export,'export',side_effect=AssertionError('full export')), \
                mock.patch.object(t.driver,'export_configuration',side_effect=AssertionError('full export')), \
                mock.patch.dict(os.environ,GIT_COMMITTER_DATE='2026-03-23T09:10:00+00:00'):
            for mode in ('partial','complete'):
                with self.subTest(mode=mode):
                    args = mode,views,outputs,base,store,history,records
                    clean = self.sync_series(*args,resume=False,membership=membership)
                    retry = self.sync_series(*args,resume=True,membership=membership)
                    self.assertEqual(clean,retry)

    def historical_dependencies(self):
        doc, original, form = self.reference_fixture()
        t = self.t
        git = git_baseline.Git(self.sync['git_directory'])
        git.initialize()
        stream = form+'.0'
        states, exports = [], []
        names = [original, 'MiddleB', 'MiddleC', 'FinalD']
        state = copy.deepcopy(t.state)
        for number, name in enumerate(names, 1):
            image = t.original.copy()
            state = copy.deepcopy(state)
            state['repository_number'] = number
            objects = state['objects']
            image[doc] = image[doc].replace(('"'+original+'"').encode(), ('"'+name+'"').encode())
            objects[doc]['local'] = str(uuid.uuid4())
            if number >= 3:
                image[stream] = image[stream].replace(b'"PlatformValue"', b'"EditedValue"')
                if number == 3:
                    objects[form]['externals'][stream] = str(uuid.uuid4())
            self.publish(image, state)
            exports.append(export.index_files(self.xml))
            states.append((state, image))

        store = shared_native.SharedCache(t.work/'selected', t.work/'shared')
        store.publish(image, state)
        base = store.load_metadata()[0]
        resources = ExitStack()
        self.addCleanup(resources.close)
        read = resources.enter_context(store.history_reader(base))

        def overlay(snapshot, raw):
            keys = set(xml_inventory.owners(snapshot['objects']))
            values = {k:native_metadata.compress(raw[k]) for k in keys if raw[k] != image[k]}
            return native_revision.View(base, read, snapshot['objects'], values, keys,
                                        snapshot['repository_number'], snapshot['repository_version'])
        states = [overlay(*item) for item in states]

        for mode in ('partial','complete'):
            samples = [sample(git, mode, view, xml) for view, xml in zip(states,exports)]
            head, _, seed, _ = samples[-1]
            series = {}
            for i, (left,right) in enumerate(zip(states,states[1:])):
                _, meta, prior, files = samples[i]
                expected = samples[i+1][3]
                row = dict(number=right.number,repository_version=right.version,series=series,preceding=meta)
                args = left,right,head,seed,receipts(left,right),t.config
                started = perf_counter()
                step, updates = structural_history.project_transition(row,*args)
                elapsed = perf_counter()-started
                deps = step.dependents
                print('Historical references',mode,right.number,round(elapsed,3),'s, Git',
                      round(deps.seconds,3),'s, candidates/updated/direct/fallback',
                      len(deps.keys),deps.updated,deps.projected,deps.fallback,flush=True)
                self.assertEqual(step.renamed, {doc:names[i+1]})
                self.assertEqual(deps.edited, {stream} if i == 1 else set())
                self.assertEqual(series['structure_inventory'][1]['files'],prior['files'])
                self.assertEqual(updates, {p:b for p,b in expected.items() if files.get(p)!=b})
                self.assertEqual(files.keys()-expected.keys(),step.paths.keys())
                with history_git.HistoryGit(git) as writer:
                    view, added, removed = structural_history.write_tree(writer,meta,prior['files'],step,updates)
                    self.assertEqual(view.tree, samples[i+1][0].tree)
                    self.assertEqual(added, expected.keys()-files.keys())
                    self.assertEqual(removed, files.keys()-expected.keys())
                    writer.checkpoint('refs/crs-sync/'+'a'*64+'/'+str(i)*64,dict(tree=view.tree))
                self.assertIn(('cfg:DocumentRef.'+names[i+1]).encode(),updates[t.form])
                self.assertEqual(b'EditedValue' in updates[t.form],i>=1)
                catalog = updates['Catalogs/CRSAPI_TestCatalog.xml']
                self.assertIn(('<Name>'+original+'</Name>').encode(),catalog)
                self.assertGreaterEqual(deps.projected, 1)
                for key in set(deps.keys.values()) - deps.edited:
                    self.assertEqual(prior['entries'][key]['version'],samples[i+1][2]['entries'][key]['version'])
                if i == 0:
                    with mock.patch.object(right, 'source_generation', 'foreign'):
                        with self.assertRaisesRegex(ValueError, 'source generation'):
                            structural_history.project_transition(row,*args)
                    with mock.patch.object(rename_dependencies.reference_name_projection,
                                           'project_covered',return_value={}):
                        fallback, repeated = structural_history.project_transition(dict(row,series={}),*args)
                    self.assertEqual(repeated,updates)
                    self.assertEqual(fallback.dependents.fallback,len(set(deps.keys.values())))
        self.assertEqual(store.load_metadata()[0]['generation'],base['generation'])

    def check_inventory_proof(self, left, right, samples, step):
        raw = samples[1][3]['ConfigDumpInfo.xml']
        expected = samples[2][3]['ConfigDumpInfo.xml']
        blocks = complete_delta.blocks(raw, history=True)
        with mock.patch('subprocess.Popen', side_effect=AssertionError('unexpected process')), \
                mock.patch('crs_tools.formats.cf_records.write_cf', side_effect=AssertionError('temporary CF')):
            result, target = complete_delta.revision_blocks(blocks, left, right)
        self.assertEqual(result, expected)
        step.verify_sections(target, samples[2][3])
        records = right.state['objects']
        command = next(iter(records[self.owner]['externals']))
        self.assertEqual(target.versions[command],blocks.versions[command])
        self.assertNotEqual(target.names[command],blocks.names[command])
        for token in (b'Catalog.ObjA.',command.split('.')[0].encode(),blocks.versions[self.owner].encode()):
            bad = raw.replace(token,b'f'*len(token),1)
            self.assertNotEqual(raw,bad)
            with self.assertRaises(ValueError):
                complete_delta.revision_blocks(complete_delta.blocks(bad,history=True),left,right)
        with self.assertRaisesRegex(ValueError,'outside the version delta'):
            with mock.patch.dict(right.state['objects'][self.owner],local=left.state['objects'][self.owner]['local']):
                complete_delta.revision_blocks(blocks,left,right)
        def altered(body, oid=self.owner):
            return native_revision.View(right.state,right,records,{oid:native_metadata.compress(body)},
                                        set(right.state['entries']),right.number,right.version)
        body = right(self.owner)[1]
        root = right.state['root_id']
        missing = native_collections.project_root_members(right(root)[1],root,self.t.platform,
                                                          records.keys()-{self.owner})
        with mock.patch.dict(records[root],local=str(uuid.uuid4())):
            with self.assertRaisesRegex(ValueError,'registration'):
                complete_delta.revision_blocks(blocks,left,altered(missing,root))
        title = next(name.split('.')[1] for key,name in blocks.names.items()
                     if name.startswith('Catalog.') and name.count('.')==1 and key!=self.owner)
        with self.assertRaisesRegex(ValueError,'Ambiguous'):
            complete_delta.revision_blocks(blocks,left,altered(body.replace(b'"ObjB"',('"'+title+'"').encode())))

    def _check_type_transition(self, source, index, left, right, rows, expected, owner):
        from crs_tools.exports import historical_types as types
        from crs_tools.formats.xml_qnames import XR
        from crs_tools.metadata import compiled_graph

        def ref(data, tree):
            if owner not in data['objects']:
                return set()
            d = data['objects'][owner]['definition']
            node = ET.fromstring(tree.blob(d['path']))[0]
            alias = 'cfg:CatalogRef.'+d['name']
            return {compiled_graph.generated_type_aliases(dict(node=node))[alias]}
        before = ref(index,source)
        after = ref(expected[2],expected[0])
        expected = expected[2]
        def resolve(old, new):
            return types.resolve(index,source,left,right,rows,old,new)

        previous, current = resolve(before,after)
        for side, data in ((previous,index),(current,expected)):
            for tid,item in side.items():
                self.assertEqual(item.owner,owner)
                self.assertEqual(item.name,data['objects'][owner]['definition']['name'])
                self.assertEqual(item.path,data['objects'][owner]['definition']['path'])
        if before and after:
            tid, = before
            self.assertEqual(current[tid].alias,'cfg:CatalogRef.'+current[tid].name)
            with mock.patch.dict(index['type_owners'],{tid:[owner,owner]}), self.assertRaisesRegex(ValueError,'Ambiguous'):
                resolve(before,after)
            with mock.patch.dict(index,type_binding=('foreign',)), self.assertRaisesRegex(ValueError,'Foreign'):
                resolve(before,after)
            with mock.patch.dict(index['objects'][owner]['definition'],name='Stale'), self.assertRaises(ValueError):
                resolve(before,after)
            with mock.patch.dict(right.state['entries'],{owner:'0'*64}), self.assertRaises(ValueError):
                resolve(before,after)
            with mock.patch.object(right,'source_generation','foreign'), self.assertRaisesRegex(ValueError,'Foreign'):
                resolve(before,after)
            declaration = ET.fromstring(source.blob(previous[tid].path))[0]
            value = next(declaration.iter(XR+'ValueId')).text
            with self.assertRaises(ValueError):
                resolve(before,{value})
            with self.assertRaises(ValueError):
                resolve(before,{owner})
        if before and not after:
            with self.assertRaises(types.Unavailable):
                resolve(before,before)
            # Replace a catalog by an unrelated one under the same name.
            root = left.state['root_id']
            new_id, new_type = str(uuid.uuid4()), str(uuid.uuid4())
            old_type, = before
            objects = copy.deepcopy(left.state['objects'])
            objects[new_id] = objects.pop(owner)
            for record in objects.values():
                if record['parent_id'] == owner:
                    record['parent_id'] = new_id
            changed = {key if key != owner else new_id:native_metadata.compress(
                left(key)[1].replace(owner.encode(),new_id.encode()).replace(old_type.encode(),new_type.encode()))
                for key in (owner,root)}
            replacement = native_revision.View(left.state,left,objects,changed,
                left.state['entries'].keys()-{owner}|{new_id},right.number,right.version)
            delta = {owner,new_id,root}
            old, new = types.resolve(index,source,left,replacement,delta,before,{new_type})
            self.assertEqual(old[old_type].name,new[new_type].name)
            self.assertEqual(new[new_type].owner,new_id)
            with self.assertRaises(types.Unavailable):
                types.resolve(index,source,left,replacement,delta,before,before)
            with mock.patch.dict(replacement.state['objects'][new_id], parent_id=owner), self.assertRaises(ValueError):
                types.resolve(index,source,left,replacement,delta,before,{new_type})

    def test_historical_mixed_subtrees_against_independent_exports(self):
        self.mixed_subtrees(False)

    def test_historical_mixed_subtrees_reorder_another_root_list(self):
        self.mixed_subtrees(True)

    def test_historical_reorder_with_replacement_in_one_root_list(self):
        self.mixed_subtrees(True, replace_form=True)

    def test_existing_owner_module_membership(self):
        self.module_membership(False)

    def test_existing_owner_gains_and_loses_form_with_module(self):
        self.module_membership(True)

    def module_membership(self, with_form):
        t = self.t
        oid = self.owner
        key = oid+'.0'
        path = self.old+'/Ext/ObjectModule.bsl'
        git = git_baseline.Git(self.sync['git_directory'])
        git.initialize()
        generation = uuid.uuid4().hex
        states, exports = [], []
        for number in (1,2,3):
            image = t.original.copy()
            state = copy.deepcopy(t.state)
            objects = state['objects']
            if with_form and number==2:
                image[self.child] = image[self.child].replace(b'"Main"',b'"OwnerSpecificForm"')
            if with_form and number!=2:
                for name in (self.child,*objects.pop(self.child)['externals']):
                    image.pop(name)
                image[oid] = native_collections.project_members(image[oid],oid,'Catalog',t.platform,objects)
                objects[oid]['local'] = str(uuid.uuid4())
            if number==2:
                self.assertNotIn(key,image)
                image[key] = '// Проверка\r\n'.encode('utf-8-sig')
                objects[oid]['externals'][key] = str(uuid.uuid4())
            state['repository_number'] = number
            self.publish(image,state)
            values = {k:native_metadata.compress(image[k]) for k in xml_inventory.owners(objects)}
            state.update(entries={k:native.digest(image[k]) for k in ('root','version')},
                         packed_entries={},generation=generation)
            def reader(k,raw=image):
                return native_metadata.compress(raw[k]),raw[k]
            states.append(native_revision.View(state,reader,objects,values,set(values),number,state['repository_version']))
            exports.append(export.index_files(self.xml))
        for mode in ('partial','complete'):
            samples = [sample(git,mode,v,x) for v,x in zip(states,exports)]
            for i,(left,right) in enumerate(zip(states,states[1:])):
                source,meta,initial,files = samples[i]
                head,_,seed,expected = samples[i+1]
                row = dict(number=right.number,repository_version=right.version,series={},preceding=meta)
                inputs = row,left,right,head,seed,receipts(left,right),t.config if with_form else {}
                step, updates = structural_history.project_transition(*inputs)
                self.assertEqual(step.modules.incoming,{key:path} if not i else {})
                self.assertEqual(step.modules.outgoing,{key:path} if i else {})
                self.assertEqual(updates,{p:v for p,v in expected.items() if files.get(p)!=v})
                with history_git.HistoryGit(git) as writer:
                    view,added,removed = structural_history.write_tree(writer,meta,initial['files'],step,updates)
                    self.assertEqual(view.tree,head.tree)
                    self.assertEqual(added,expected.keys()-files.keys())
                    self.assertEqual(removed,files.keys()-expected.keys())
                    writer.checkpoint('refs/crs-sync/'+'d'*64+'/'+view.tree.ljust(64,'0'),dict(tree=view.tree))
                _,selected = structural_history.project_transition(*inputs,final_files=seed['files'])
                self.assertEqual(selected,updates)
                with self.assertRaises(ValueError):
                    step.verify_dependencies({**updates,path:b'wrong'})
                with self.assertRaisesRegex(ValueError,'receipt'):
                    structural_history.project_transition(*inputs[:5],{},{})
                delta = native_revision.Delta({oid:right.state['objects'][oid]}, {}, {})
                prior = complete_delta.blocks(files['ConfigDumpInfo.xml'],history=True) if mode=='complete' else None
                for series in ({},{'native_view':left}):
                    self.assertTrue(structural_history.changed_streams(
                        dict(row,series=series),delta,right.state,seed,files,prior))
                initial['root_id'] = t.state['root_id']
                def prove():
                    return structural_delta.modules(initial,source,left,right,step.links,partial_delta.project_module)
                present = left if i else right
                with mock.patch.dict(present.state['entries'],{key:'0'*64}):
                    with self.assertRaisesRegex(ValueError,'checksum'):
                        prove()
                with mock.patch.dict(initial['objects'][oid],parent_id=oid):
                    with self.assertRaisesRegex(ValueError,'registration'):
                        prove()
                if not i:
                    with mock.patch.dict(initial['files'],{path.upper():{}}):
                        with self.assertRaisesRegex(ValueError,'Conflicting'):
                            prove()
                else:
                    with mock.patch.dict(initial['entries'][key],version=str(uuid.uuid4())):
                        with self.assertRaisesRegex(ValueError,'binding'):
                            prove()
                    altered = dict(files)
                    altered[path] += b'// tampered'
                    fake,_,inventory_before,_ = sample(git,mode,left,altered)
                    with self.assertRaisesRegex(ValueError,'content'):
                        structural_delta.modules(dict(inventory_before,root_id=t.state['root_id']),fake,left,right,step.links,partial_delta.project_module)

    def mixed_subtrees(self, reorder, *, replace_form=False):
        t = self.t
        root = t.state['root_id']
        old, new = self.owner, str(uuid.uuid4())
        git = git_baseline.Git(self.sync['git_directory'])
        git.initialize()
        states, exports = [], []
        generation = uuid.uuid4().hex
        if reorder:
            classes = inventory._registered_classes('Configuration')
            kind = 'CommonForm' if replace_form else 'Language'
            first, = (k for k,r in t.state['objects'].items()
                      if r['parent_id']==root and classes[r['class_id']]==kind)
            second = str(uuid.uuid4())
        for number in (1,2):
            image = t.original.copy()
            state = copy.deepcopy(t.state)
            objects = state['objects']
            if reorder:
                cls = objects[first]['class_id']
                order = [first,second] if number==1 else [second,first]
                if replace_form:
                    extra = str(uuid.uuid4())
                    for oid,name in ((second,b'Stable'),(extra,b'OldForm' if number==1 else b'NewForm')):
                        objects[oid] = dict(objects[first],local=oid,original=oid,externals={oid+'.0':oid})
                        image[oid] = image[first].replace(first.encode(),oid.encode()).replace(
                            b'CRSAPI_StartPage',name)
                        image[oid+'.0'] = image[first+'.0']
                    order.insert(1,extra)
                else:
                    # Only the order of the languages changes, keeping the default language.
                    objects[second] = dict(objects[first],local=second,original=second)
                    image[second] = image[first].replace(first.encode(),second.encode()).replace(
                        'Русский'.encode(),b'English').replace(b'"ru"}',b'"en"}')
                member = f'{{{cls},1,{first}}}'.encode()
                self.assertEqual(image[root].count(member),1)
                image[root] = image[root].replace(member, ('{'+cls+','+str(len(order))+','+','.join(order)+'}').encode())
            if number==2:
                for key in (self.child,*objects.pop(self.child)['externals']):
                    image.pop(key)
                objects[new] = objects.pop(old)
                objects[new]['local'] = str(uuid.uuid4())
                image[new] = native_collections.project_members(
                    image.pop(old),old,'Catalog',t.platform,objects).replace(
                        old.encode(),new.encode()).replace(b'"NewStoredCatalog"',b'"OtherCatalog"')
                streams = {}
                for key in objects[new]['externals']:
                    prefix, suffix = key.split('.')
                    target = new if prefix==old else str(uuid.uuid4())
                    image[new] = image[new].replace(prefix.encode(),target.encode())
                    image[target+'.'+suffix] = image.pop(key)
                    streams[target+'.'+suffix] = str(uuid.uuid4())
                objects[new]['externals'] = streams
                image[root] = image[root].replace(old.encode(),new.encode())
                objects[root]['local'] = str(uuid.uuid4())
            state['repository_number'] = number
            self.publish(image,state)
            values = {k:native_metadata.compress(image[k]) for k in xml_inventory.owners(objects)}
            state.update(entries={k:native.digest(image[k]) for k in ('root','version')},
                         packed_entries={},generation=generation)
            def reader(k,raw=image):
                return native_metadata.compress(raw[k]),raw[k]
            states.append(native_revision.View(state,reader,objects,values,set(values),number,state['repository_version']))
            exports.append(export.index_files(self.xml))
        left,right = states
        for mode in ('partial','complete'):
            source,meta,initial,files = sample(git,mode,left,exports[0])
            head,after,seed,expected = sample(git,mode,right,exports[1])
            row = dict(number=2,repository_version=right.version,series={},preceding=meta)
            inputs = row,left,right,head,seed,receipts(left,right),t.config
            step,updates = structural_history.project_transition(*inputs)
            if reorder:
                path = 'Configuration.xml'
                self.assertNotEqual(files[path],expected[path])
                self.assertEqual(step.root_projection,(path,expected[path]))
                for bad in (files[path],expected[path]+b' '):
                    with self.assertRaisesRegex(ValueError,'verified registration order'):
                        step.verify({**updates,path:bad})
                with self.assertRaisesRegex(ValueError,'reorder'):
                    inventory.registrations(root,'Configuration',left(root)[1],right(root)[1],
                        left.state['objects'],right.state['objects'],t.platform)
            else:
                self.assertIsNone(step.root_projection)
            self.assertEqual(step.discarded,files.keys()-expected.keys())
            self.assertEqual(updates,{p:v for p,v in expected.items() if files.get(p)!=v})
            with history_git.HistoryGit(git) as writer:
                view,added,removed = structural_history.write_tree(writer,meta,initial['files'],step,updates)
                self.assertEqual(view.tree,head.tree)
                self.assertEqual(added,expected.keys()-files.keys())
                self.assertEqual(removed,files.keys()-expected.keys())
                writer.checkpoint('refs/crs-sync/'+'d'*64+'/'+view.tree.ljust(64,'0'),dict(tree=view.tree))
            with mock.patch.object(partial_delta.partial_delta_export,'project',side_effect=AssertionError):
                final,selected = structural_history.project_transition(*inputs,final_files=seed['files'])
                self.assertEqual(updates,selected)
                self.assertEqual(final.discarded,removed)
            step.removed = set()
            with self.assertRaisesRegex(ValueError,'mixed historical membership'):
                step.require_projectable(historical=True)
            with self.assertRaisesRegex(ValueError,'addition paths'):
                structural_history._check_targets(initial,final,dict(updates,**{'Foreign.xml':b'bad'}),seed)

    def test_historical_addition_and_rename(self):
        self.historical_addition_and_rename()

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Isolated Designer not selected')
    def test_historical_addition_and_rename_designer(self):
        self.platform_tool = os.environ['CRS_TEST_DESIGNER_851']
        self.historical_addition_and_rename()

    def historical_addition_and_rename(self):
        doc, label, form = self.reference_fixture()
        t = self.t
        root = t.state['root_id']
        extra, generation = str(uuid.uuid4()), uuid.uuid4().hex
        git = git_baseline.Git(self.sync['git_directory'])
        git.initialize()
        states, exports = [], []
        for number in (1,2):
            image = t.original.copy()
            state = copy.deepcopy(t.state)
            objects = state['objects']
            if number==2:
                image[doc] = image[doc].replace(('"'+label+'"').encode(), b'"RenamedDocument"')
                objects[doc]['local'] = str(uuid.uuid4())
                cls = objects[form]['class_id']
                member = f'{{{cls},1,{form}}}'.encode()
                self.assertEqual(image[root].count(member),1)
                image[root] = image[root].replace(member,f'{{{cls},2,{form},{extra}}}'.encode())
                objects[root]['local'] = str(uuid.uuid4())
                objects[extra] = dict(objects[form],local=extra,original=extra,externals={extra+'.0':extra})
                image[extra] = image[form].replace(form.encode(),extra.encode()).replace(
                    b'CRSAPI_StartPage',b'SecondForm')
                image[extra+'.0'] = image[form+'.0']
            state['repository_number'] = number
            self.publish(image,state)
            values = {k:native_metadata.compress(image[k]) for k in xml_inventory.owners(objects)}
            state.update(entries={k:native.digest(image[k]) for k in ('root','version')},
                         packed_entries={},generation=generation)
            def reader(k,raw=image):
                return native_metadata.compress(raw[k]),raw[k]
            states.append(native_revision.View(state,reader,objects,values,set(values),number,state['repository_version']))
            exports.append(export.index_files(self.xml))
        left,right = states
        for mode in ('partial','complete'):
            source,meta,initial,files = sample(git,mode,left,exports[0])
            head,_,seed,expected = sample(git,mode,right,exports[1])
            row = dict(number=2,repository_version=right.version,series={},preceding=meta)
            inputs = row,left,right,head,seed,receipts(left,right),t.config
            step,updates = structural_history.project_transition(*inputs)
            self.assertEqual(step.renamed,{doc:'RenamedDocument'})
            self.assertEqual(set(step.added),{extra})
            self.assertEqual(updates,{p:v for p,v in expected.items() if files.get(p)!=v})
            with history_git.HistoryGit(git) as writer:
                view,added,removed = structural_history.write_tree(writer,meta,initial['files'],step,updates)
                self.assertEqual((view.tree,added,removed),(head.tree,expected.keys()-files.keys(),files.keys()-expected.keys()))
                writer.checkpoint('refs/crs-sync/'+'d'*64+'/'+view.tree.ljust(64,'0'),dict(tree=view.tree))
            with mock.patch.object(partial_delta.partial_delta_export,'project',side_effect=AssertionError):
                final,selected = structural_history.project_transition(*inputs,final_files=seed['files'])
                self.assertEqual(selected,updates)
            for path in [next(iter(final.paths.values())),final.added[extra]['path']]:
                with self.assertRaises(ValueError):
                    final.verify({p:v for p,v in selected.items() if p!=path})
            row['verify_final'] = True
            row['series'].update(index_blocks=environment_snapshot.IndexBlocks(),git_history=history_git.HistoryGit)
            args = dict(profile='only',endpoint='tcp://localhost/offline',number=2)
            result,proof = structural_history.finish(row,args,initial['files'],selected,
                structure=final,final=head,final_files=seed['files'])
            self.assertEqual(proof['membership_sha256'],environment_snapshot.membership_digest(
                meta,dict(result[0],tree=head.tree),expected.keys()-files.keys(),files.keys()-expected.keys()))
            target = final.added[extra]['path']
            stale = dict(selected)
            stale[target] = next(raw for path,raw in final.dependents.originals.items()
                                 if rename_dependencies._stale(raw,final.former_names))
            with self.assertRaisesRegex(rename_dependencies.ProjectionError,'stale target'):
                structural_history._check_targets(initial,final,stale,seed)
            foreign = dict(seed,files=dict(seed['files']))
            foreign['files'][next(iter(final.paths))] = {}
            with self.assertRaisesRegex(ValueError,'mixed move destinations'):
                structural_history._check_targets(initial,final,selected,foreign)
            with self.assertRaisesRegex(ValueError,'mixed historical move'):
                final.removed = {doc}
                final.require_projectable(historical=True)

    def test_adjacent_structural_plans(self):
        from crs_tools.repository import cf_versions

        t = self.t
        root = t.state['root_id']
        owner, child = self.owner, self.child
        git = git_baseline.Git(self.sync['git_directory'])
        git.initialize()
        states, exports = [], []
        generation = uuid.uuid4().hex
        # The first and last trees have no A or B. Export each version independently.
        for number, (label, form) in enumerate(((None,False),('ObjA',False),('ObjB',False),
                                                  ('ObjB',True),(None,False)),1):
            image = t.original.copy()
            state = copy.deepcopy(t.state)
            objects = state['objects']
            for oid in ([] if form else [child]) + ([] if label else [owner]):
                for key in (oid,*objects.pop(oid)['externals']):
                    image.pop(key)
            image[root] = native_collections.project_root_members(image[root],root,t.platform,objects)
            if label:
                image[owner] = native_collections.project_members(
                    image[owner],owner,'Catalog',t.platform,objects).replace(b'"NewStoredCatalog"',b'"'+label.encode()+b'"')
                objects[owner]['local'] = str(uuid.uuid4())
            if number in (1,5):
                objects[root]['local'] = str(uuid.uuid4())
            state['repository_number'] = number
            self.publish(image,state)
            values = {k:native_metadata.compress(image[k]) for k in xml_inventory.owners(objects)}
            state.update(entries={},packed_entries={},generation=generation)
            states.append(native_revision.View(state,None,objects,values,set(values),number,state['repository_version']))
            exports.append(export.index_files(self.xml))
        self.assertEqual(set(exports[0]),set(exports[-1]))
        self.assertNotIn(owner,states[0].state['objects'])
        self.assertNotIn(owner,states[-1].state['objects'])

        def summary(plan):
            return (plan.added,plan.renamed,plan.removed,plan.moving,plan.paths,plan.parents,plan.plans,
                    plan.links.before,plan.links.after)

        expected = {}
        for mode in ('partial','complete'):
            samples = [sample(git, mode, view, xml) for view, xml in zip(states,exports)]
            head,_,seed,_ = samples[-1]
            series = {}
            elapsed = 0
            writer = self.enterContext(history_git.HistoryGit(git))
            chain = []
            for i, (left,right) in enumerate(zip(states,states[1:])):
                source, meta, oracle, _ = samples[i]
                row = dict(number=right.number,repository_version=right.version,series=series,preceding=meta)
                rows = receipts(left,right)
                links = inventory.dependencies(left.state['objects'],right.state['objects'],root,oracle['entries'])
                final = structural_delta.plan(oracle,left.state['objects'],right.state,left,right,
                                              links,set(rows),source)
                started = perf_counter()
                with mock.patch.object(git_baseline.Tree,'inventory',side_effect=AssertionError('full scan')):
                    step = structural_history.plan(row,left,right,head,seed,rows)
                elapsed += perf_counter()-started
                built = series['structure_inventory'][1]
                self._check_type_transition(source,built,left,right,rows,samples[i+1],owner)
                if i == 1:
                    restored = dict(row,series={})
                    _, recovered = structural_history.inventory_at(restored,left,head,seed)
                    self._check_type_transition(source,recovered,left,right,rows,samples[i+1],owner)
                for field in ('files','objects','type_owners'):
                    self.assertEqual(built[field],oracle[field],field)
                self.assertEqual({k:set(v['outputs']) for k,v in built['entries'].items()},
                                 {k:set(v['outputs']) for k,v in oracle['entries'].items()})
                self.assertEqual(summary(final),summary(step))
                self.assertEqual(expected.setdefault(i,summary(step)),summary(step))
                with mock.patch.object(baseline.platform_export,'export',side_effect=AssertionError('platform export')):
                    projected = structural_history.project_inventory(row,left,right,head,seed,rows)
                if mode == 'complete':
                    self.assertEqual(projected[0],samples[i+1][3]['ConfigDumpInfo.xml'])
                else:
                    self.assertIsNone(projected)
                for proof in (step,final):
                    proof.verify(samples[i+1][3])
                target, after, _, raw = samples[i+1]
                updates = {p:b for p,b in raw.items() if samples[i][3].get(p)!=b}
                view, added, removed = structural_history.write_tree(writer,meta,oracle['files'],step,updates)
                self.assertEqual(view.tree, target.tree)
                digest = environment_snapshot.membership_digest(meta, after, added, removed)
                chain.append(('src/cf',dict(membership_sha256=digest),after))
                writer.checkpoint('refs/crs-sync/'+'b'*64+'/'+str(i)*64,dict(tree=view.tree))
                self.assertEqual(git.files(view.tree), raw)
                if i == 3:
                    start, end = {'src/cf':samples[0][1]}, {'src/cf':after}
                    environment_snapshot._cf_history(git,start,end,chain,None,None)
                    for n in range(len(chain)):
                        bad = list(chain)
                        bad[n] = ('src/cf',{},bad[n][2])
                        with self.assertRaisesRegex(ValueError,'Unverified intermediate'):
                            environment_snapshot._cf_history(git,start,end,bad,None,None)
                if i == 0:
                    self.assertEqual(step.added[owner]['path'],'Catalogs/ObjA.xml')
                    other = next(k for k,r in oracle['objects'].items()
                                 if r['definition']['kind']=='Catalog')
                    title = oracle['objects'][other]['definition']['name']
                    records = copy.deepcopy(right.state['objects'])
                    records[other]['local'] = str(uuid.uuid4())
                    changed = right(other)[1].replace(('"'+title+'"').encode(),b'"IndependentMove"')
                    mixed = native_revision.View(right.state,right,records,
                                {other:native_metadata.compress(changed)},set(right.state['entries']),
                                right.number,right.version)
                    combined = structural_history.plan(row,left,mixed,head,seed,receipts(left,mixed))
                    self.assertEqual(combined.renamed,{other:'IndependentMove'})
                    self.assertEqual(combined.added,step.added)
                    with self.assertRaisesRegex(ValueError,'Mixed'):
                        combined.require_projectable()
                    missing = native_revision.View(right.state,right,right.state['objects'],
                                {root:left(root)[0]},set(right.state['entries']),right.number,right.version)
                    with self.assertRaisesRegex(ValueError,'registration'):
                        structural_history.plan(row,left,missing,head,seed,rows)
                elif i == 1:
                    if mode == 'complete':
                        self.check_inventory_proof(left,right,samples,step)
                    self.assertEqual(step.renamed,{owner:'ObjB'})
                    self.assertEqual(step.paths['Catalogs/ObjA.xml'],'Catalogs/ObjB.xml')
                    with self.assertRaises(ValueError):
                        structural_history.plan(dict(row,series={},preceding=dict(meta,index_sha256='0'*64)),
                                                left,right,head,seed,rows)
                    with self.assertRaises(ValueError):
                        structural_history.plan(row,left,right,head,seed,{})
                    for key in ('id','class_id','parent_id','local'):
                        wrong = {owner:dict(rows[owner],**{key:str(uuid.uuid4())})}
                        with self.assertRaises(ValueError):
                            structural_history.plan(row,left,right,head,seed,wrong)
                elif i == 2:
                    self.assertEqual(step.added[child]['path'],'Catalogs/ObjB/Forms/Main.xml')
                    with self.assertRaises(ValueError):
                        step.verify({p:b for p,b in samples[i+1][3].items() if p!=step.added[child]['path']})
                    # A missed independent step must use the actual previous tree, even on restart.
                    resumed = structural_history.plan(dict(row,series={}),left,right,head,seed,rows)
                    self.assertEqual(summary(step),summary(resumed))
                else:
                    self.assertEqual(step.removed,{owner,child,*left.state['objects'][owner]['externals'],
                                                  *left.state['objects'][child]['externals']})
                    self.assertEqual(built['files']['Catalogs/ObjB'+self.module]['owner_ids'],[child])
                    # The fast BSL path advances Git without advancing the structural inventory.
                    path = 'Catalogs/ObjB'+self.module
                    raw = samples[i][3][path]+b'\r\n// independent step\r\n'
                    token = str(uuid.uuid4())
                    records = copy.deepcopy(left.state['objects'])
                    records[child]['externals'][self.stream] = token
                    interim = native_revision.View(left.state,left,records,{},set(left.state['entries']),
                                                  left.number,str(uuid.uuid4()))
                    updates = {path:raw}
                    if mode=='complete':
                        dump = 'ConfigDumpInfo.xml'
                        original = cf_versions.expected_versions(left.state)[self.stream]
                        updates[dump] = samples[i][3][dump].replace(original.encode(),
                                               repository_metadata.wire_version(token).encode())
                    tree = git_baseline.Tree(git,git.tree(updates,base=source.tree))
                    meta = dict(meta,tree=tree.tree,repository_version=interim.version,
                                index_sha256=environment_snapshot.index_hash(tree.inventory()))
                    _,advanced = structural_history.inventory_at(dict(row,preceding=meta),interim,head,seed)
                    self.assertEqual(advanced['files'][path]['sha256'],native.digest(raw))
                    self.assertEqual(advanced['type_owners'],built['type_owners'])
            print('Adjacent CF plans',mode,round(elapsed,3),'s, 4 steps',flush=True)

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
        image[self.owner] = t.original[self.owner]
        other = str(uuid.uuid4())
        current[other] = current.pop(self.child)
        current[other]['externals'] = {}
        image[other] = image.pop(self.child).replace(self.child.encode(),other.encode())
        with self.assertRaisesRegex(ValueError,'Conflicting subtree addition'):
            plan()
        self.assertEqual(self.before.tree,git_baseline.Source(baseline.header(t.cache.directory)).tree)
