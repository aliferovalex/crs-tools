"""Verify addressed packets for the default language and an ordinary interface."""
import os
import unittest
from xml.etree import ElementTree as E

import test_object_resources as fixtures
from test_common_commands import remove_registrations
from test_partial_structure_preparation import packet_objects
from test_settings_storage import Q, set_property
from crs_tools.formats import native_metadata as native


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class LanguageAndInterfacePreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def test_create_and_edit_default_language_then_remove_it_with_root_update(self):
        life = self.life
        name = 'AddressedSecondLanguage'
        oid, path = self.fixture.add_object('Language', name, [('LanguageCode', 'es')])
        language_path = path.relative_to(life.working)
        config = life.working / 'Configuration.xml'
        root = life.oid
        previous = E.fromstring(config.read_bytes())[0].findtext(Q + 'Properties/' + Q + 'DefaultLanguage')
        self.assertTrue(previous.startswith('Language.'))
        set_property(config, 'DefaultLanguage', 'Language.' + name)

        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, oid})
        self.assertIn(oid, native.metadata_relations(sent[root][0][0][14]))
        self.assertGreater(sent[root][1].count(oid.encode()), 1)
        life.promote_locally(created)
        changed_root = life.model.image[root]

        self.fixture.source_resource(oid, set())
        set_property(life.working / language_path, 'LanguageCode', 'pt')
        self.assertEqual(set(packet_objects(edited := life.prepare())), {oid})
        life.promote_locally(edited)
        self.assertEqual(life.model.image[root], changed_root)
        view = self.fixture.source_resource(oid, set())
        node = E.fromstring((view.frozen / language_path).read_bytes())[0]
        self.assertEqual(node.findtext(Q + 'Properties/' + Q + 'LanguageCode'), 'pt')

        config = life.root_source()
        remove_registrations(config, ('Language', name))
        with self.assertRaisesRegex(ValueError, '(?i)language|deleted metadata'):
            life.prepare()
        set_property(config, 'DefaultLanguage', previous)
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(set(sent), {root})
        self.assertEqual(deleted['removed_ids'], [oid])
        self.assertNotIn(oid.encode(), sent[root][1])
        self.assertNotIn(oid, native.metadata_relations(sent[root][0][0][14]))
        life.promote_locally(deleted)
        config = life.root_source()
        self.assertEqual(E.fromstring(config.read_bytes())[0].findtext(Q + 'Properties/' + Q + 'DefaultLanguage'), previous)

    def test_create_edit_and_delete_ordinary_interface(self):
        life = self.life
        name = 'AddressedMenu'
        oid, path = self.fixture.add_object('Interface', name, [('Switchable', 'true')])
        interface_path = path.relative_to(life.working)
        root = life.oid
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, oid})
        self.assertFalse(sent[oid][2])
        life.promote_locally(created)

        self.fixture.source_resource(oid, set())
        set_property(life.working / interface_path, 'Switchable', 'false')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        life.promote_locally(edited)
        view = self.fixture.source_resource(oid, set())
        node = E.fromstring((view.frozen / interface_path).read_bytes())[0]
        self.assertEqual(node.get('uuid'), oid)
        self.assertEqual(node.findtext(Q + 'Properties/' + Q + 'Switchable'), 'false')

        config = life.root_source()
        remove_registrations(config, ('Interface', name))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [oid])
        self.assertEqual(set(sent), {root})
        life.promote_locally(deleted)
        self.assertNotIn(oid, life.model.image)
