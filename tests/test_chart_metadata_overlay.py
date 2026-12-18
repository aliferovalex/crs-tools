"""Native ChartOfAccounts fixture for the complete metadata overlay."""
import base64
import json
import os
from pathlib import Path
import unittest
from unittest import mock
import uuid
import zlib

from test_partial_inline import tabular_section
import test_configuration_commit as complete_tests
from test_module_commit import native_module
from test_repository_cache import context, snapshot

from crs_tools.exports import configuration_export
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import compiled_graph
from crs_tools.exports import export_coverage
from crs_tools.build import ibcmd_backend
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_tabular
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces

Q = configuration_export.Q
KIND = 'ChartOfAccounts'


def captured_sample():
    archive = json.loads((Path(__file__).parent / 'fixtures/native_tabular_standard.json').read_text(encoding='utf-8'))
    cases = json.loads(zlib.decompress(base64.b64decode(archive['zlib'])))['cases']
    return next(row for row in cases if row['kind'] == KIND and row['phase'] == 'default')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Select an ibcmd-rs build with ChartOfAccounts tabular export')
class CompleteChartMetadataOverlayTests(unittest.TestCase):
    def setUp(self):
        self.model = model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        sample = captured_sample()
        raw = sample['xml']
        tree, scopes = xml_namespaces.parse(raw)
        owner = tree[0]
        self.owner = owner.get('uuid')
        properties = owner.find(Q + 'Properties')
        name = properties.findtext(Q + 'Name')
        children = owner.find(Q + 'ChildObjects')
        self.section = children.find(Q + 'TabularSection')
        children[:] = []
        # The form from the capture is not part of this fixture's configuration.
        for child in properties:
            if (child.text or '').startswith(KIND + '.' + name + '.Form.'):
                child.text = None
        self.relative = Path(metadata_structure.folder(KIND)) / (name + '.xml')
        declaration = model.working / self.relative
        declaration.parent.mkdir(exist_ok=True)
        declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        model.register_root_child(KIND, name)
        model.prepare_and_advance()

        # Seed the repository fixture with the original collection recorded by
        # Configurator, independently of the compiler used by the tests.
        record = model.objects[self.owner][0]
        bodies = native.Parser(model.image[self.owner].decode('utf-8-sig')).documents()
        slot = native_tabular.layout(KIND)['slot']
        bodies[0][slot] = native.Parser(sample['body']).documents()[0][slot]
        model.image[self.owner] = native.native_body_bytes(bodies)
        features = [node.get('uuid') for node in self.section.iter() if node.get('uuid')]
        record[13] = [native.atom(len(features)), *map(native.atom, features)]
        version = str(uuid.uuid4())
        record[7:9] = [native.atom(version), native.atom(version)]
        self.publish_basis('native-chart')

    def publish_basis(self, directory):
        model = self.model
        state, _ = model.cache.load_state()
        state['objects'] = repository_cache.inventory(context(model.objects))[1]
        state['repository_version'] = str(uuid.uuid4())
        model.image['versions'] = repository_cache.service_versions(model.image, state['objects'])
        published = model.cache.publish(model.image, state)
        model.working = model.fixture.case.work / directory
        model.basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(model.cache.directory),
                                                  generation=published['generation'], executable=model.executable,
                                                  working_directory=str(model.working)))
        self.declaration = model.working / self.relative

    def change(self, edit):
        raw = self.declaration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        edit(tree[0])
        self.declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')

    def collection(self):
        body = native.Parser(self.model.image[self.owner].decode('utf-8-sig')).documents()[0]
        return native_tabular.collection(body, KIND)

    def edit_sections(self, owner):
        children = owner.find(Q+'ChildObjects')
        table = children.find(Q+'TabularSection')
        column = table.find(Q+'ChildObjects/'+Q+'Attribute')
        column.find(Q+'Properties/'+Q+'Name').text = 'RenamedChartColumn'
        new_table = tabular_section(KIND,owner.findtext(Q+'Properties/'+Q+'Name'))
        new_table.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        new_table.set('xmlns:v8',xml_namespaces.CORE)
        new_table.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        new_table.find(Q+'Properties/'+Q+'Name').text = 'AdditionalRows'
        for element in new_table.findall(Q+'InternalInfo/'+compiled_graph.XR+'GeneratedType'):
            element.set('name',element.get('name').removesuffix('.Rows')+'.AdditionalRows')
        new_column = new_table.find(Q+'ChildObjects/'+Q+'Attribute')
        field_type = new_column.find(Q+'Properties/'+Q+'Type')
        field_type[:] = [field_type[0]]
        field_type[0].text = 'cfg:CatalogRef.'+self.model.catalog_path.stem
        children.append(new_table)

    def test_builds_and_exports_whole_tabular_changes_with_a_reference_column(self):
        self.change(self.edit_sections)
        submitted = self.declaration.read_bytes()
        dto, _ = self.model.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'], [self.owner])
        self.assertEqual(len(self.collection()),2)
        verified = Path(self.model.basis['baseline_directory'])/self.relative
        self.assertTrue(xml_compare.file_equal(self.relative.as_posix(),verified.read_bytes(),submitted))

    def test_partial_and_addressed_keep_the_same_chart_body_and_column_type(self):
        model = self.model
        partial = model.fixture
        case = partial.case
        state,_ = model.cache.load_state()
        case.working = case.work/'partial-chart-sections'
        case.basis = repository_baseline.initialize(dict(cache_directory=str(model.cache.directory),
            generation=state['generation'],executable=model.executable,
            working_directory=str(case.working),allow_partial=True))
        case.coverage = partial_baseline.verify(Path(case.basis['manifest_file']).parent,case.basis,all_files=True)
        case.image = model.image
        case.data.update(context=context(model.objects),repository_version=state['repository_version'])
        case.data['snapshots'] = {oid:snapshot(oid,docs,case.image[oid],{
            key:case.image[key] for key in serialization_context.external_versions(docs[0][11])
        }) for oid,docs in model.objects.items()}
        partial.fixture.root = case.working/'Configuration.xml'
        partial_workspace.materialize(dict(cache_directory=str(case.cache.directory),
            baseline_id=case.basis['baseline_id'],object_ids=[self.owner]))
        self.declaration = case.working/self.relative
        self.change(self.edit_sections)

        packet,compiled = partial.prepare()
        addressed = partial.prepare_addressed(self.owner,[self.declaration],set())
        from test_partial_structure_preparation import packet_objects
        prepared = partial.verify_packet(packet,compiled)[self.owner]
        self.assertEqual(prepared[1],packet_objects(addressed)[self.owner][1])
        self.assertEqual(packet['changed_ids'],[self.owner])
        result = partial.advance(packet,compiled)
        self.assertTrue(result['updated'])

    def reject_load(self, *, reject_remainder=False):
        execute = ibcmd_backend.Compiler.execute
        bases = {'base.cf'}
        if reject_remainder:
            bases.add('metadata-overlay.cf')

        def reject(compiler, *args):
            if args[:2] == ('cf', 'load') and Path(args[5]).name in bases:
                raise ibcmd_backend.CompilationRejected('whole load rejected by the fixture')
            return execute(compiler, *args)

        return mock.patch.object(ibcmd_backend.Compiler, 'execute', reject)

    def test_changes_owner_comment_and_retains_native_tabular_section(self):
        model = self.model
        before = dict(model.image)
        sections = [native.render(row) for row in self.collection()]
        self.assertEqual(len(sections), 1)

        def comment(owner):
            owner.find(Q + 'Properties/' + Q + 'Comment').text = 'Retain the native sheet'

        self.change(comment)
        with self.reject_load():
            dto, _ = model.prepare_and_advance(expected_route='metadata-overlay')
        self.assertEqual(dto['changed_ids'], [self.owner])
        self.assertEqual([native.render(row) for row in self.collection()], sections)
        self.assertEqual({name for name in before if before[name] != model.image.get(name)},
                         {self.owner, 'versions'})

    def test_removes_the_native_tabular_section(self):
        model = self.model

        def remove(owner):
            children = owner.find(Q + 'ChildObjects')
            children.remove(children.find(Q + 'TabularSection'))

        self.change(remove)
        dto, _ = model.prepare_and_advance()
        self.assertEqual(dto['changed_ids'], [self.owner])
        self.assertFalse(self.collection())

    def test_composes_the_chart_with_a_module_edit_and_then_a_new_constant(self):
        model = self.model
        sections = [native.render(row) for row in self.collection()]
        key = self.owner + '.15'
        original_bsl = '// Existing chart manager module\r\n'
        original_module = native_module(original_bsl, info=b'\xef\xbb\xbf{3,1,0,"source-info",0}')
        version = str(uuid.uuid4())
        streams = model.objects[self.owner][0][11]
        streams[0] = native.atom(int(native.val(streams[0])) + 1)
        streams.extend((native.atom(key, True), native.atom(version)))
        model.image[key] = original_module
        self.publish_basis('native-chart-with-module')
        manager = self.declaration.with_suffix('') / 'Ext/ManagerModule.bsl'
        self.assertEqual(manager.read_text(encoding='utf-8-sig'), original_bsl.replace('\r\n', '\n'))
        module = model.working / 'Ext/SessionModule.bsl'

        def edit_chart(value):
            self.change(lambda owner: setattr(owner.find(Q + 'Properties/' + Q + 'Comment'), 'text', value))

        edit_chart('Change accounting metadata with a module')
        module.write_bytes(module.read_bytes() + b'\r\n// Module changed with the chart\r\n')
        with self.reject_load():
            dto, sent = model.prepare_and_advance(expected_route='metadata-overlay-load')
        self.assertEqual(set(dto['changed_ids']), {self.owner, model.root})
        self.assertEqual(set(sent[model.root][2]), {model.module_key})
        self.assertEqual([native.render(row) for row in self.collection()], sections)
        self.assertEqual(model.image[key], original_module)

        edit_chart('Change accounting metadata with a new object')
        name = 'MixedPackageConstant'
        added, declaration = model.fixture.fixture.clone('Constant', name, register=False)
        path = model.working / declaration.relative_to(model.fixture.case.working)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(declaration.read_bytes())
        model.register_root_child('Constant', name)
        with self.reject_load(reject_remainder=True):
            dto, sent = model.prepare_and_advance()
        self.assertEqual(set(dto['changed_ids']), {self.owner, model.root})
        self.assertEqual(dto['new_ids'], [added])
        self.assertFalse(sent[self.owner][2])
        self.assertEqual([native.render(row) for row in self.collection()], sections)
        self.assertEqual(model.image[key], original_module)
        self.assertEqual(serialization_context.external_versions(model.objects[self.owner][0][11])[key], version)

        edit_chart('Change accounting metadata and the manager module')
        target_bsl = '// Updated chart manager module\r\n'
        manager.write_bytes(target_bsl.encode('utf-8-sig'))
        module.write_bytes(module.read_bytes() + b'\r\n// Independent session module edit\r\n')
        with self.reject_load(reject_remainder=True):
            dto, sent = model.prepare_and_advance()
        self.assertEqual(set(dto['changed_ids']), {self.owner, model.root})
        raw = sent[self.owner][2][key]
        self.assertEqual(export_coverage._module(raw), target_bsl)
        self.assertEqual(module_commit.module_companions(raw), module_commit.module_companions(original_module))
        self.assertNotEqual(serialization_context.external_versions(model.objects[self.owner][0][11])[key], version)
