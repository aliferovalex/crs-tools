"""Verify whole declarations and preparation with repeated presentation languages."""

import os
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET

from crs_tools.build import configuration_commit
from crs_tools.exports import export_coverage
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.changes import owner_presentation_changes
from crs_tools.exports import owner_declaration_export as presentations
from crs_tools.workspace import repository_baseline
import test_object_bootstrap
import test_partial_inline
import test_partial_resources as fixtures
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects


ORIGINAL = (('en', 'First presentation'), ('ru', 'Local presentation'), ('en', 'Last presentation'))
EDITED = (*ORIGINAL[:-1], ('en', 'Edited presentation'))


def set_entries(field, entries):
    field[:] = []
    for language, value in entries:
        item = ET.SubElement(field, presentations.CORE+'item')
        ET.SubElement(item, presentations.CORE+'lang').text = language
        ET.SubElement(item, presentations.CORE+'content').text = value


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class OwnerPresentationTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PartialResourceFamilyTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        self.image = self.life.model.image

    def seed(self, kind):
        oid = next(oid for oid, row in self.life.case.objects.items()
                   if native.val(row[0][2]) == metadata_identifiers.class_id(kind))
        raw = self.image[oid]
        text = raw.decode('utf-8-sig')
        offset = presentations.PROFILES[kind][3]
        field = native.Parser(text).documents()[0][1][offset]
        values = [native.atom(len(ORIGINAL))]
        values.extend(native.atom(value, True) for item in ORIGINAL for value in item)
        self.image[oid] = splice(raw, text, [(field.start, field.end, native.render(values))])
        return oid, offset

    def edit(self, path):
        raw = path.read_bytes()
        q = export_coverage.Q
        list_node = ET.fromstring(raw)[0].find(q+'Properties/'+q+'ObjectPresentation')
        self.assertEqual(presentations.xml_pairs(list_node), ORIGINAL)
        self.assertEqual(raw.count(b'Last presentation'), 1)
        path.write_bytes(raw.replace(b'Last presentation', b'Edited presentation'))

    def assert_packet(self, packet, oid, offset):
        self.assertEqual(packet['changed_ids'], [oid])
        _, body, streams = packet_objects(packet)[oid]
        self.assertEqual(streams, {})
        header = native.Parser(body.decode('utf-8-sig')).documents()[0][1]
        self.assertEqual(presentations.pairs(header[offset]), EDITED)

    def test_addressed_catalog_retains_duplicate_language_entries(self):
        oid, offset = self.seed('Catalog')
        view = self.case.resource.source_resource(oid, set())
        definition = view.data['objects'][oid]['definition']
        path = self.life.working/definition['path']
        self.edit(path)
        packet = self.life.prepare()
        self.assertEqual(packet['review']['compiler'], owner_presentation_changes.COMPILER)
        self.assert_packet(packet, oid, offset)
        original = (view.frozen/definition['path']).read_bytes()
        edit = owner_presentation_changes.plan(oid, definition, original, path.read_bytes())
        _, body, _ = packet_objects(packet)[oid]
        text = body.decode('utf-8-sig')
        length = native.Parser(text).documents()[0][1][19]
        altered = splice(body, text, [(length.start, length.end, str(int(native.val(length)) + 1))])
        with self.assertRaisesRegex(ValueError, 'changed other native fields'):
            owner_presentation_changes.verify(self.image[oid], altered, edit)
        unrelated = path.read_bytes().replace(definition['name'].encode(), b'RenamedPresentationOwner')
        self.assertIsNone(owner_presentation_changes.plan(oid, definition, original, unrelated))

    def test_addressed_document_can_add_a_second_entry_for_the_same_language(self):
        oid = next(oid for oid, row in self.life.case.objects.items()
                   if native.val(row[0][2]) == metadata_identifiers.class_id('Document'))
        view = self.case.resource.source_resource(oid, set())
        path = self.life.working/view.data['objects'][oid]['definition']['path']
        text = path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        q = export_coverage.Q
        field = root[0].find(q+'Properties/'+q+'ObjectPresentation')
        set_entries(field, EDITED)
        path.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        self.assert_packet(self.life.prepare(), oid, presentations.PROFILES['Document'][3])

    def test_partial_and_complete_workspaces_edit_presentations(self):
        catalog, catalog_offset = self.seed('Catalog')
        document, document_offset = self.seed('Document')
        self.case.initialize(document)
        definition = self.case.coverage['objects'][document]['definition']['path']
        self.edit(self.case.working/definition)
        partial, compiled = self.case.prepare(compiler=owner_presentation_changes.COMPILER)
        self.assertEqual(compiled['changed_records'], [document])
        self.assert_packet(partial, document, document_offset)

        state, source = self.case.cache.load_state()
        basis = repository_baseline.initialize(dict(cache_directory=str(self.case.cache.directory),
            generation=state['generation'], executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-owner-presentations')))
        working = Path(basis['working_directory'])
        definition = self.case.coverage['objects'][catalog]['definition']['path']
        self.edit(working/definition)
        request = dict(context=self.case.ctx, repository_id=state['repository_id'], repository='fixture',
            platform=state['platform'], repository_version=state['repository_version'],
            repository_version_after=state['repository_version'], directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd', executable=self.life.request['executable'], base_cf=str(source)))
        plan, _ = configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            complete = configuration_commit.compile_configuration(request, compiler,
                cache_source=(self.case.cache, state['generation']))
            self.assertEqual(compiler.route, owner_presentation_changes.COMPILER)
            self.assertEqual(compiler.before[document], compiler.after[document])
        self.assert_packet(complete, catalog, catalog_offset)

    def test_addressed_inline_localizations_survive_create_and_edit(self):
        case = test_object_bootstrap.ObjectBootstrapTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        q = export_coverage.Q
        section = test_partial_inline.tabular_section('Catalog', case.inline.owner_name)
        nested_attribute = section.find(q+'ChildObjects/'+q+'Attribute')
        self.assertIsNotNone(nested_attribute)
        case.inline.add_attribute()
        case.inline.insert(section)
        text = case.path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        direct = root[0].find(q+'ChildObjects/'+q+'Attribute')
        nested = root[0].find(q+'ChildObjects/'+q+'TabularSection/'+q+'ChildObjects/'+q+'Attribute')
        table = root[0].find(q+'ChildObjects/'+q+'TabularSection')
        for node, fields in ((root[0], ('Synonym',)), (table, ('Synonym', 'ToolTip')),
                             (direct, ('Synonym', 'Format', 'ToolTip', 'EditFormat')),
                             (nested, ('Synonym', 'Format', 'ToolTip', 'EditFormat'))):
            props = node.find(q+'Properties')
            for name in fields:
                field = props.find(q+name)
                if field is None:
                    field = ET.SubElement(props, q+name)
                set_entries(field, ORIGINAL)
        case.path.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        packet = case.prepare()
        self.assertEqual(packet['changed_ids'], [case.oid])
        case.promote_locally(packet)
        text = case.path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        properties = root[0].find(q+'ChildObjects/'+q+'TabularSection/'+q+'ChildObjects/'+q+'Attribute/'+q+'Properties')
        changed_fields = ('EditFormat', 'ToolTip')
        for field in changed_fields:
            node = properties.find(q+field)
            self.assertEqual(presentations.xml_pairs(node), ORIGINAL)
            set_entries(node, EDITED)
        target = xml_namespaces.render(root, text, scopes).encode('utf-8')
        qname = root[0].findtext(q+'Properties/'+q+'Name')
        path = case.path.relative_to(case.model.directory).as_posix()
        definition = dict(kind='Catalog',name=qname,path=path)
        edit = owner_presentation_changes.plan(case.oid, definition, text.encode('utf-8'), target)
        self.assertEqual({name for _, name in edit.fields}, set(changed_fields))
        properties.find(q+'Mask').text = 'Unrelated mask'
        mixed = xml_namespaces.render(root, text, scopes).encode('utf-8')
        self.assertIsNone(owner_presentation_changes.plan(case.oid, definition, text.encode('utf-8'), mixed))
        case.path.write_bytes(target)
        packet = case.prepare()
        self.assertEqual(packet['changed_ids'], [case.oid])
        _, body, streams = packet_objects(packet)[case.oid]
        self.assertEqual(packet['review']['compiler'], owner_presentation_changes.COMPILER)
        self.assertFalse(streams)
        _, (_, _, _, restored) = presentations.project(body, case.oid, 'Catalog')
        self.assertEqual(len(restored), 11)
        self.assertTrue(all(values == (EDITED if len(location) == 3 and name in changed_fields else ORIGINAL)
                            for location, name, values in restored))

    def test_addressed_type_link_lifecycle_in_existing_tabular_attribute(self):
        import copy
        import uuid

        case = test_object_bootstrap.ObjectBootstrapTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.inline.add_attribute()
        case.inline.add_tabular()
        text = case.path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        q, xr = export_coverage.Q, presentations.XR
        children = root[0].find(q+'ChildObjects')
        other = copy.deepcopy(children.find(q+'Attribute'))
        other.set('uuid', str(uuid.uuid4()))
        other.find(q+'Properties/'+q+'Name').text = 'InlineB'
        children.insert(list(children).index(children.find(q+'Attribute'))+1, other)
        case.path.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        case.promote_locally(case.prepare())

        link_path = (q+'ChildObjects/'+q+'TabularSection/'+q+'ChildObjects/'+q+'Attribute/'
                     +q+'Properties/'+q+'LinkByType')
        prefix = 'Catalog.'+case.inline.owner_name+'.Attribute.'
        for destination, item in (('InlineA', '4'), ('InlineA', '17'), ('InlineB', '2'), (None, None)):
            with self.subTest(destination=destination, item=item):
                source = case.path.read_text(encoding='utf-8-sig')
                root, scopes = xml_namespaces.parse(source)
                link = root[0].find(link_path)
                link[:] = []
                if destination:
                    ET.SubElement(link, xr+'DataPath').text = prefix+destination
                    ET.SubElement(link, xr+'LinkItem').text = item
                else:
                    link.text = '\n\t'
                case.path.write_text(xml_namespaces.render(root, source, scopes), encoding='utf-8')
                packet = case.prepare()
                self.assertEqual(packet['changed_ids'], [case.oid])
                self.assertEqual(packet['review']['compiler'], owner_presentation_changes.COMPILER)
                case.promote_locally(packet)
                link = ET.parse(case.path).getroot()[0].find(link_path)
                self.assertEqual(link.findtext(xr+'DataPath'), prefix+destination if destination else None)
                self.assertEqual(link.findtext(xr+'LinkItem'), item)
