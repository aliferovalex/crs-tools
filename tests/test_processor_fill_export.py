"""Verify XML recovery and addressed preparation with a native empty FillValue."""

import os
from pathlib import Path
import unittest
from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_tabular
from crs_tools.changes import owner_presentation_changes
from crs_tools.workspace import partial_workspace
from crs_tools.build import partial_preparation
from crs_tools.exports import processor_fill_export as fills
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context
import test_owned_templates as fixtures
from crs_tools.formats import xml_namespaces
from crs_tools.formats.native_metadata import splice
from test_legacy_exchange_plan_export import revision33
import test_partial_resources
from test_partial_inline import tabular_section
from test_partial_structure_preparation import packet_objects, source_docs
from test_settings_storage import set_property


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class ProcessorFillExportTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.OwnedTemplateTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        self.oid, self.path = self.case.write_owner('DataProcessor')
        text = self.path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        section = tabular_section('DataProcessor', fills.xml_name(root[0]))
        children = root[0].find(fills.Q+'ChildObjects')
        if children is None:
            children = ET.SubElement(root[0], fills.Q+'ChildObjects')
        children.append(section)
        root.set('xmlns:xs', fills.XSD)
        self.path.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        self.image = self.life.model.image
        raw = self.image[self.oid]
        self.assertIsNone(fills.project(raw, self.oid))
        text = raw.decode('utf-8-sig')
        slot = self.slot(raw)
        self.source = self.image[self.oid] = splice(raw, text, [(slot.start, slot.end, fills.EMPTY_REF)])

    @staticmethod
    def slot(raw):
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        section, = native_tabular.collection(body, 'DataProcessor')
        entry = native_tabular.attributes(section)[0]
        return fills.tabular_attribute(entry)[2]

    def test_addressed_read_and_packet_retain_native_empty_reference(self):
        view = self.case.resource.source_resource(self.oid, set())
        definition = view.data['objects'][self.oid]['definition']['path']
        before = (view.frozen / definition).read_bytes()
        node = ET.fromstring(before).find('.//'+fills.Q+'Attribute/'+fills.Q+'Properties/'+fills.Q+'FillValue')
        self.assertEqual(node.attrib, {fills.XSI+'type': 'xr:DesignTimeRef'})
        set_property(self.life.working / definition, 'Comment', 'Prepared empty design time fill')

        dto = self.life.prepare()

        self.assertEqual(dto['changed_ids'], [self.oid])
        self.assertEqual(dto['review']['compiler'], owner_presentation_changes.COMPILER)
        docs, body, streams = packet_objects(dto)[self.oid]
        self.assertIn(b'Prepared empty design time fill', body)
        self.assertEqual(native.render(self.slot(body)), fills.EMPTY_REF)
        self.assertFalse(streams)
        origin = self.life.case.objects[self.oid][0]
        saved = source_docs(docs)[0]
        self.assertEqual(native.render(saved[13]), native.render(origin[13]))
        self.assertEqual(serialization_context.external_versions(saved[11]),
                         serialization_context.external_versions(origin[11]))
        self.assertEqual(self.image[self.oid], self.source)

    def test_indexed_export_binds_recovered_xml_to_the_original_body(self):
        self.case.resource.source_resource(self.oid, set())
        base = self.life.case.work
        image = dict(self.image)
        _, rows, _ = repository_cache.inventory(self.life.case.fixture['context'])
        image['versions'] = repository_cache.service_versions(image, rows)
        source = base/'empty-fill.cf'
        target = base/'empty-fill-xml'
        cf_records.write_cf(source, image)
        options = dict(compiler=dict(backend='ibcmd', executable=self.life.request['executable']))
        with ibcmd_backend.Compiler(options, base_free=True) as compiler:
            report = compiler.export_configuration(source, target, self.life.request['platform'], indexed=True)
        row = next(row for row in report['export']['storage']['entries'] if row['logical_key'] == self.oid)
        self.assertEqual(row['disposition'], 'supported')
        definition = 'DataProcessors/' + self.path.name
        self.assertEqual(row['outputs'], [definition])
        declaration = ET.parse(target/definition).getroot()[0]
        self.assertEqual(declaration.get('uuid'), self.oid)
        fill = declaration.find('.//'+fills.Q+'Attribute/'+fills.Q+'Properties/'+fills.Q+'FillValue')
        self.assertEqual(fill.attrib, {fills.XSI+'type': 'xr:DesignTimeRef'})
        self.assertFalse((fill.text or '').strip())
        self.assertEqual(cf_records.read_records(source, [self.oid])[self.oid], self.source)
        original_version = repository_cache.versions(image['versions'])[self.oid]
        index = ET.parse(target/'ConfigDumpInfo.xml').getroot()
        versions = [node.get('configVersion') for node in index.iter() if node.get('id') == self.oid]
        self.assertEqual(versions, [UUID(original_version).bytes_le.hex()+'00000000'])

    def test_partial_workspace_combines_processor_and_legacy_plan_comments(self):
        plan_id = next(oid for oid, docs in self.life.case.objects.items()
                       if native.val(docs[0][2]) == metadata_identifiers.class_id('ExchangePlan'))
        self.image[plan_id] = revision33(self.image[plan_id])
        partial = test_partial_resources.PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(self.oid)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'], object_ids=[plan_id]))
        definitions = {oid: partial.coverage['objects'][oid]['definition'] for oid in (self.oid, plan_id)}
        frozen = Path(partial.basis['manifest_file']).parent / 'xml'
        for oid, definition in definitions.items():
            path = partial.working / definition['path']
            set_property(path, 'Comment', 'Combined owner edit ' + oid)
        definition = definitions[self.oid]
        path = partial.working / definition['path']
        source_xml = (frozen / definition['path']).read_bytes()
        comment_xml = path.read_bytes()
        set_property(path, 'UseStandardCommands', 'false')
        self.assertIsNone(owner_presentation_changes.plan(self.oid, definition, source_xml, path.read_bytes()))
        path.write_bytes(comment_xml)

        compiled = repository_baseline.run(dict(mode='compile_partial', cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'], executable=self.life.request['executable'],
            output_directory=str(self.life.case.work / 'combined-owner-comments')))
        result = partial_preparation.prepare(dict(cache_directory=str(partial.cache.directory),
            compilation_directory=str(Path(compiled['review_file']).parent), review_sha256=compiled['review_sha256'],
            repository_id=partial.state['repository_id'], repository='fixture', platform=partial.state['platform'],
            repository_version=partial.state['repository_version'], repository_version_after=partial.state['repository_version'],
            context=partial.ctx, snapshots=partial.snapshots))

        self.assertEqual(compiled['compiler'], owner_presentation_changes.COMPILER)
        self.assertEqual(set(compiled['changed_records']), definitions.keys())
        self.assertTrue(all(row['action'] == 0 for row in result['externals']))
        records = packet_objects(result)
        self.assertEqual(records.keys(), definitions.keys())
        for oid, definition in definitions.items():
            docs, body, streams = records[oid]
            original = self.life.case.objects[oid][0]
            edit = owner_presentation_changes.plan(oid, definition, (frozen / definition['path']).read_bytes(),
                                                  (partial.working / definition['path']).read_bytes())
            owner_presentation_changes.verify(self.image[oid], body, edit)
            self.assertFalse(streams)
            self.assertEqual(serialization_context.external_versions(source_docs(docs)[0][11]),
                             serialization_context.external_versions(original[11]))

    def test_addressed_preparation_clears_and_restores_the_empty_reference(self):
        view = self.case.resource.source_resource(self.oid, set())
        definition = view.data['objects'][self.oid]['definition']['path']
        path = self.life.working / definition
        original = path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(original)
        field = root.find('.//'+fills.Q+'Attribute/'+fills.Q+'Properties/'+fills.Q+'FillValue')
        field.attrib.clear()
        field.set(fills.XSI+'nil', 'true')
        path.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')

        cleared = self.life.prepare()
        self.assert_fill_packet(cleared, '{"U"}')
        self.life.promote_locally(cleared)
        self.case.resource.source_resource(self.oid, set())
        (self.life.working / definition).write_text(original, encoding='utf-8')

        restored = self.life.prepare()
        self.assert_fill_packet(restored, fills.EMPTY_REF)

    def assert_fill_packet(self, result, value):
        self.assertEqual(result['changed_ids'], [self.oid])
        self.assertEqual(result['review']['compiler'], 'ibcmd-bootstrap-addressed-lifecycle')
        docs, body, streams = packet_objects(result)[self.oid]
        self.assertEqual(native.render(self.slot(body)), value)
        self.assertEqual(native.render(docs[0][13]), native.render(self.life.case.objects[self.oid][0][13]))
        self.assertFalse(streams)
