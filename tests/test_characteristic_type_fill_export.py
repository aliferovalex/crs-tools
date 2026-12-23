"""Exercise ValueType recovery and ordinary packet preparation."""

import os
import unittest
from unittest.mock import patch
from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.exports import characteristic_type_fill_export as fills
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.cache import repository_cache
import test_object_lifecycle as fixtures
import test_tabular_standard as samples
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects, source_docs
from test_settings_storage import set_property


NAMES = ('PredefinedDataName', 'ValueType', 'Description', 'Code', 'IsFolder',
         'Parent', 'Predefined', 'DeletionMark', 'Ref')
XSD = 'http://www.w3.org/2001/XMLSchema'


class AlternateScopeTests(unittest.TestCase):
    def test_only_known_primitive_arms_are_independent(self):
        for pattern, expected in (
                ('{"Pattern",{"B"},{"N",12,2,0}}', True),
                ('{"Pattern",{"B"},{"#",5d800000-0000-0000-0000-000000000000}}', False),
                ('{"Pattern",{"N",12}}', False),
                ('{"Pattern",{"Unknown"}}', False),
                ('{"Pattern"}', False)):
            with self.subTest(pattern=pattern):
                node, = native.Parser(pattern).documents()
                self.assertEqual(fills.independent_pattern(node), expected)


def add_standard_attributes(owner):
    properties = owner.find(fills.Q+'Properties')
    block = ET.Element(fills.Q+'StandardAttributes')
    properties.insert(list(properties).index(properties.find(fills.Q+'Characteristics')), block)
    for name in NAMES:
        attribute = ET.SubElement(block, fills.XR+'StandardAttribute', name=name)
        defaults = (
            ('LinkByType', None), ('FillChecking', 'DontCheck'), ('MultiLine', 'false'),
            ('FillFromFillingValue', 'true' if name == 'ValueType' else 'false'), ('CreateOnInput', 'Auto'),
            ('TypeReductionMode', 'TransformValues'), ('MaxValue', None), ('ToolTip', None),
            ('ExtendedEdit', 'false'), ('Format', None), ('ChoiceForm', None), ('QuickChoice', 'Auto'),
            ('ChoiceHistoryOnInput', 'Auto'), ('EditFormat', None), ('PasswordMode', 'false'),
            ('DataHistory', 'Use'), ('MarkNegatives', 'false'), ('MinValue', None), ('Synonym', None),
            ('Comment', None), ('FullTextSearch', 'Use'), ('ChoiceParameterLinks', None),
            ('FillValue', None), ('Mask', None), ('ChoiceParameters', None),
        )
        for key, value in defaults:
            field = ET.SubElement(attribute, fills.XR+key)
            field.text = value
            if key in ('MinValue', 'MaxValue', 'FillValue'):
                field.set(fills.XSI+'nil', 'true')
    field = owner.find(fills.FILL_PATH)
    field.attrib.clear()
    field.set(fills.XSI+'type', 'v8:TypeDescription')
    field.set('xmlns:v8', xml_namespaces.CORE)
    field.set('xmlns:xs', XSD)
    ET.SubElement(field, fills.CORE+'Type').text = 'xs:boolean'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CharacteristicTypeFillTests(unittest.TestCase):
    def setUp(self):
        self.life = fixtures.ObjectLifecycleTests()
        self.life.setUp()
        self.addCleanup(self.life.doCleanups)
        root_path = self.life.root_source()
        samples.TabularStandardTests.setUpClass()
        sample = next(row['xml'] for row in samples.TabularStandardTests.cases
                      if (row['kind'], row['phase']) == ('ChartOfCharacteristicType', 'default'))
        chart, scopes = xml_namespaces.parse(sample)
        owner = chart[0]
        self.name = owner.findtext(fills.Q+'Properties/'+fills.Q+'Name')
        self.oid = owner.get('uuid')
        self.definition = 'ChartsOfCharacteristicTypes/'+self.name+'.xml'
        children = owner.find(fills.Q+'ChildObjects')
        children[:] = [row for row in children if row.tag != fills.Q+'Form']
        add_standard_attributes(owner)
        path = self.life.working / self.definition
        path.parent.mkdir()
        path.write_text(xml_namespaces.render(chart, sample, scopes), encoding='utf-8')
        original = root_path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(original)
        children = root[0].find(fills.Q+'ChildObjects')
        ET.SubElement(children, fills.Q+fills.KIND).text = self.name
        order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:] = sorted(children, key=lambda node: order.index(node.tag.removeprefix(fills.Q)))
        root_path.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        self.source = self.life.model.image[self.oid]

    @staticmethod
    def pattern(raw):
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        return native.render(fills.value_type_fill(body[1])), native.render(body[1][18])

    def select(self):
        from test_object_resources import ObjectResourceTests

        # Reuse the addressed snapshot and a working directory containing only the chart.
        resources = ObjectResourceTests()
        resources.life = self.life
        return resources.source_resource(self.oid, set())

    def assert_packet(self, dto, pattern):
        self.assertEqual(dto['changed_ids'], [self.oid])
        docs, body, streams = packet_objects(dto)[self.oid]
        self.assertEqual(self.pattern(body), (pattern, self.pattern(self.source)[1]))
        self.assertFalse(streams)
        prior = self.life.case.objects[self.oid][0]
        saved = source_docs(docs)[0]
        self.assertEqual(native.render(saved[11]), native.render(prior[11]))
        self.assertEqual(metadata_context.children(saved), metadata_context.children(prior))
        self.assertEqual(set(map(native.val, saved[13][1:])), set(map(native.val, prior[13][1:])))
        self.assertEqual(native.metadata_relations(saved[14]), native.metadata_relations(prior[14]))
        self.assertEqual(self.life.model.image[self.oid], self.source)

    def test_addressed_preparation_changes_the_fill_pattern(self):
        self.select()
        path = self.life.working / self.definition
        original = path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(original)
        field = root[0].find(fills.FILL_PATH+'/'+fills.CORE+'Type')
        self.assertEqual(field.text, 'xs:boolean')
        field.text = 'xs:decimal'
        qualifiers = ET.SubElement(root[0].find(fills.FILL_PATH), fills.CORE+'NumberQualifiers')
        for key, value in (('Digits', '12'), ('FractionDigits', '2'), ('AllowedSign', 'Any')):
            ET.SubElement(qualifiers, fills.CORE+key).text = value
        path.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')

        self.assert_packet(self.life.prepare(), '{"Pattern",{"N",12,2,0}}')

    def test_addressed_preparation_keeps_the_fill_on_a_comment_edit(self):
        self.select()
        set_property(self.life.working / self.definition, 'Comment', 'Prepared ValueType comment')
        result = self.life.prepare()
        self.assert_packet(result, '{"Pattern",{"B"}}')
        self.assertIn(b'Prepared ValueType comment', packet_objects(result)[self.oid][1])

    def indexed_export(self, inspect, *, simulate_omission=False):
        image = dict(self.life.model.image)
        _, rows, _ = repository_cache.inventory(self.life.case.fixture['context'])
        image['versions'] = repository_cache.service_versions(image, rows)
        source = self.life.case.work/'value-type.cf'
        output = self.life.case.work/('omitted-xml' if simulate_omission else 'value-type-xml')
        cf_records.write_cf(source, image)

        options = dict(compiler=dict(backend='ibcmd', executable=self.life.request['executable']))
        with ibcmd_backend.Compiler(options, base_free=True) as compiler:
            original = compiler._stock_export

            def observe(source, directory, platform, **options):
                report = original(source, directory, platform, **options)
                if simulate_omission and source.name == 'value-type.cf':
                    # Exercise recovery even when the native exporter now emits this chart.
                    from crs_tools.exports.calculation_form_export import replace_index
                    export = report['export']
                    storage = export['storage']
                    row, = [r for r in storage['entries'] if r['logical_key'] == self.oid]
                    if row['disposition'] == 'supported':
                        self.assertEqual(row['outputs'], [self.definition])
                        declaration = directory/self.definition
                        index, lines = replace_index(directory, source,
                            {self.definition: (self.oid, declaration.read_bytes(), None)})
                        index.write_bytes(lines.encode())
                        declaration.unlink()
                        storage['supported'] -= 1
                        storage['opaque'] += 1
                        export['files_written'] -= 1
                        row.update(disposition='opaque', outputs=[],
                                   message='metadata_source.chartofcharacteristictypes.unknown.legacy_option_none')
                return report

            from crs_tools.exports import native_export_recovery
            stock = native_export_recovery.stock_context

            def observe_donor(driver, source, directory, platform, members, selected):
                report = stock(driver, source, directory, platform, members, selected)
                inspect(source, directory, report, original, platform)
                return report

            with patch.object(compiler, '_stock_export', observe), patch.object(
                    native_export_recovery, 'stock_context', observe_donor):
                report = compiler.export_configuration(source, output, self.life.request['platform'], indexed=True)

        row = next(row for row in report['export']['storage']['entries'] if row['logical_key'] == self.oid)
        self.assertEqual(row['disposition'], 'supported')
        self.assertEqual(row['outputs'], [self.definition])
        if simulate_omission:
            self.assertEqual(row['message'], 'Recovered verified native export')
        parsed = ET.parse(output/self.definition).getroot()[0]
        self.assertEqual(parsed.get('uuid'), self.oid)
        self.assertEqual(parsed.findtext(fills.Q+'Properties/'+fills.Q+'Type/'+fills.CORE+'Type'), 'xs:string')
        self.assertEqual(parsed.findtext(fills.FILL_PATH+'/'+fills.CORE+'Type'), 'xs:boolean')
        version = repository_cache.versions(image['versions'])[self.oid]
        index = ET.parse(output/'ConfigDumpInfo.xml').getroot()
        self.assertEqual([node.get('configVersion') for node in index.iter() if node.get('id') == self.oid],
                         [UUID(version).bytes_le.hex()+'00000000'])

    def test_indexed_export_preserves_original_type_and_version(self):
        calls = {}

        def compare(source, directory, report, original, platform):
            calls.setdefault(source.parent, []).append(source.name)
            members = cf_records.read_cf(source)
            root = str(cf_records.root_identity(members['root']))
            self.assertEqual(set(members), cf_records.SERVICE_RECORDS | {root, self.oid})
            self.assertEqual(set(repository_cache.versions(members['versions'])) - {''}, set(members))
            full = source.with_name('control.cf')
            cf_records.replace_records(source.with_name('source.cf'), full, {self.oid: members[self.oid]})
            target = source.with_name('control')
            original(full, target, platform, allow_partial=True, indexed=False)
            self.assertGreater(len(cf_records.read_cf(full)), len(members))
            self.assertEqual((directory/self.definition).read_bytes(), (target/self.definition).read_bytes())

        self.indexed_export(compare)
        if not calls:
            self.indexed_export(compare, simulate_omission=True)
        self.assertTrue(calls)
        for exports in calls.values():
            self.assertEqual(exports, ['scoped-types.cf'])

    def test_missing_scoped_output_retries_with_the_full_context(self):
        calls = {}

        def omit(source, directory, report, original, platform):
            calls.setdefault(source.parent, []).append(source.name)
            if source.name == 'scoped-types.cf':
                row = next(r for r in report['export']['storage']['entries'] if r['logical_key'] == self.oid)
                row['outputs'] = []

        self.indexed_export(omit, simulate_omission=True)
        self.assertTrue(calls)
        for exports in calls.values():
            self.assertEqual(exports, ['scoped-types.cf', 'types.cf'])
