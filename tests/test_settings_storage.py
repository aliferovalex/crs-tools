"""Verify settings storage, its managed form, and a dependent report."""
import os
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

import test_object_resources as fixtures
import test_owned_templates
from test_partial_structure_preparation import packet_objects
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


Q = '{' + xml_namespaces.MD + '}'
XR = '{' + xml_namespaces.READABLE + '}'
NAME = 'AddressedUserSettings'
STORAGE = 'SettingsStorage.' + NAME
SAVE_FORM = STORAGE + '.Form.SaveSettings'


def set_property(path, name, value):
    source = path.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(source)
    root[0].find(Q + 'Properties/' + Q + name).text = value
    path.write_text(xml_namespaces.render(root, source, scopes), encoding='utf-8')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class SettingsStoragePreparationTests(unittest.TestCase):
    def test_create_edit_and_delete_with_managed_form_and_report(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        storage, path = fixture.add_object('SettingsStorage', NAME, [
            ('DefaultSaveForm', None), ('DefaultLoadForm', None),
            ('AuxiliarySaveForm', None), ('AuxiliaryLoadForm', None)])
        root = life.oid
        tree = E.fromstring(path.read_bytes())
        internal = E.Element(Q + 'InternalInfo')
        tree[0].insert(0, internal)
        generated = E.SubElement(internal, XR + 'GeneratedType', name='SettingsStorageManager.' + NAME, category='Manager')
        for label in ('TypeId', 'ValueId'):
            E.SubElement(generated, XR + label).text = str(uuid4())
        path.write_bytes(E.tostring(tree, encoding='utf-8'))
        form, _ = life.add_form('SaveSettings', owner=path)
        set_property(path, 'DefaultSaveForm', SAVE_FORM)
        storage_path = path.relative_to(life.working)

        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, storage, form})
        self.assertEqual(set(sent[form][2]), {form + '.0'})
        self.assertEqual(native.val(sent[form][0][0][3]), storage)
        self.assertIn(form.encode(), sent[storage][1])
        life.promote_locally(created)
        original_form = life.model.image[form]
        original_layout = life.model.image[form + '.0']

        reports = test_owned_templates.OwnedTemplateTests()
        reports.life, reports.resource = life, fixture
        report, path = reports.write_owner('Report')
        set_property(path, 'SettingsStorage', STORAGE)
        report_path = path.relative_to(life.working)
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, report})
        self.assertIn(storage, native.metadata_relations(sent[report][0][0][14]))
        self.assertIn(storage.encode(), sent[report][1])
        life.promote_locally(created)
        original_report = life.model.image[report]

        fixture.source_resource(storage, set())
        path = life.working / storage_path
        set_property(path, 'DefaultSaveForm', None)
        set_property(path, 'AuxiliarySaveForm', SAVE_FORM)
        life.calls.clear()
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {storage})
        self.assertFalse(any(row['owner_id'] == form for _, streams in life.calls for row in streams))
        life.promote_locally(edited)
        self.assertEqual(life.model.image[form], original_form)
        self.assertEqual(life.model.image[form + '.0'], original_layout)
        self.assertEqual(life.model.image[report], original_report)
        source = fixture.source_resource(storage, set())
        properties = E.fromstring((source.frozen / storage_path).read_bytes())[0].find(Q + 'Properties')
        self.assertFalse(properties.findtext(Q + 'DefaultSaveForm'))
        self.assertEqual(properties.findtext(Q + 'AuxiliarySaveForm'), SAVE_FORM)

        source = fixture.source_resource(report, set())
        report_xml = (source.frozen / report_path).read_bytes()
        configuration = life.root_source()
        text = configuration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        children.remove(next(node for node in children.findall(Q + 'SettingsStorage') if node.text == NAME))
        configuration.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'graph references deleted metadata'):
            life.prepare()
        path = life.working / report_path
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(report_xml)
        set_property(path, 'SettingsStorage', None)
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(set(deleted['removed_ids']), {storage, form})
        self.assertEqual(set(sent), {root, report})
        self.assertNotIn(storage, native.metadata_relations(sent[report][0][0][14]))
