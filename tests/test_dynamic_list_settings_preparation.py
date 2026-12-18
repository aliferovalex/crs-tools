"""Verify prepared Configuration packets for the verified dynamic list assignment."""
import os
from pathlib import Path
import re
import unittest
from unittest import mock
from uuid import uuid4
from xml.etree import ElementTree as E

import test_shared_assignment_renames as shared
from test_filter_and_external_source import declaration
from test_partial_structure_preparation import packet_objects
from test_settings_storage import Q, set_property
from test_web_services import register
from test_ws_reference import write
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.formats import native_metadata as native
from crs_tools.build import ibcmd_backend
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces


PROPERTY = 'DynamicListsUserSettingsStorage'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DynamicListSettingsPreparationTests(unittest.TestCase):
    def assert_native(self, body, root, platform, expected):
        documents = native.Parser(body.decode('utf-8-sig')).documents()
        slot = reader.dynamic_list_settings_storage_field(documents, root, platform)
        self.assertIsNotNone(slot)
        self.assertEqual(native.val(slot), expected)

    def assert_xml(self, raw, expected, *, comment=None):
        props = E.fromstring(raw)[0].find(Q+'Properties')
        self.assertEqual(props.findtext(Q+PROPERTY) or '', expected or '')
        if comment is not None:
            self.assertEqual(props.findtext(Q+'Comment'), comment)

    def complete_rename_and_edit_report(self, model, name, oid):
        configuration = model.working/'Configuration.xml'
        root_before = model.image[model.root]
        current = 'Moved'+name
        storage = model.working/'SettingsStorages'/f'{name}.xml'
        storage.with_name(current+'.xml').write_bytes(storage.read_bytes().replace(name.encode(), current.encode()))
        storage.unlink()
        text = configuration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        registrations = tree[0].find(Q+'ChildObjects')
        registration, = [node for node in registrations.findall(Q+'SettingsStorage') if node.text == name]
        registration.text = current
        configuration.write_text(xml_namespaces.render(tree,text,scopes), encoding='utf-8')
        _, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(oid, packet)
        self.assertNotIn(model.root, packet)
        self.assertEqual(model.image[model.root], root_before)
        self.assert_xml(configuration.read_bytes(), 'SettingsStorage.'+current)

        report = model.working/'Reports'/'SharedSettingsReport.xml'
        report_id = E.fromstring(report.read_bytes())[0].get('uuid')
        set_property(report, 'Comment', 'Independent report edit while assigned')
        _, packet = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(packet), {report_id})
        self.assertEqual(model.image[model.root], root_before)
        self.assert_xml(configuration.read_bytes(), 'SettingsStorage.'+current)

    def complete_changes(self):
        helper = shared.SharedAssignmentRenameTests()
        self.addCleanup(helper.doCleanups)
        model, _ = helper.complete_rename(change_consumers=False)
        root, platform = model.root, model.state['platform']
        configuration = model.working/'Configuration.xml'
        settings = ['RenamedSharedSettings', 'RenamedSharedVariants']
        targets = {name: E.fromstring((model.working/f'SettingsStorages/{name}.xml').read_bytes())[0].get('uuid')
                   for name in settings}
        source_assignments = reader.settings_storage_assignments(
            native.Parser(model.image[root].decode('utf-8-sig')).documents(), root, platform)
        for name in [*settings, None]:
            with self.subTest(name=name):
                reference = 'SettingsStorage.'+name if name else None
                set_property(configuration, PROPERTY, reference)
                if name == settings[0]:
                    set_property(configuration, 'Comment', 'Independent root edit')
                _, packet = model.prepare_and_advance(direct_cache=True)
                self.assertEqual(set(packet), {root})
                body = packet[root][1]
                self.assert_native(body, root, platform, targets.get(name, native.ZERO))
                native_root = native.Parser(body.decode('utf-8-sig')).documents()
                self.assertEqual(reader.settings_storage_assignments(native_root, root, platform), source_assignments)
                frozen = Path(model.basis['baseline_directory'])/'Configuration.xml'
                self.assert_xml(frozen.read_bytes(), reference, comment='Independent root edit')
                if name == settings[0]:
                    self.complete_rename_and_edit_report(model, name, targets[name])
        return model

    def test_complete_assign_then_replace_and_clear(self):
        self.complete_changes()

    def test_complete_indexed_switches_assignment_and_preserves_unedited_root(self):
        helper = shared.SharedAssignmentRenameTests()
        self.addCleanup(helper.doCleanups)
        model, _ = helper.complete_rename(change_consumers=False)
        root, platform = model.root, model.state['platform']
        configuration = model.working/'Configuration.xml'
        root_version = lambda: repository_cache.versions(model.image['versions'])[root]
        execute = ibcmd_backend.Compiler._execute
        invocations = []

        def capture(compiler, *args):
            if args[:2] in {('cf','load'), ('cf','bootstrap'), ('cf','overlay')}:
                invocations.append((args[:2], Path(args[2])))
            return execute(compiler, *args)

        def capture_preparation():
            invocations.clear()
            with mock.patch.object(ibcmd_backend.Compiler, '_execute', autospec=True, side_effect=capture):
                return model.prepare_and_advance(direct_cache=True)

        def prepare_indexed():
            result = capture_preparation()
            self.assertEqual([command for command, _ in invocations], [('cf','load')])
            self.assertTrue(invocations[0][1].parent.name.startswith('dynamic-settings-load-'))
            return result

        for name in ('RenamedSharedSettings', 'RenamedSharedVariants', None):
            with self.subTest(name=name):
                reference = None if name is None else 'SettingsStorage.'+name
                identity = native.ZERO if name is None else E.fromstring(
                    (model.working/f'SettingsStorages/{name}.xml').read_bytes())[0].get('uuid')
                set_property(configuration, PROPERTY, reference)
                version = root_version()
                _, packet = prepare_indexed()
                self.assertEqual(set(packet), {root})
                self.assert_native(packet[root][1], root, platform, identity)
                self.assertNotEqual(root_version(), version)
                self.assert_xml(configuration.read_bytes(), reference)
                if name != 'RenamedSharedSettings':
                    continue
                # The stock indexed loader already supports this independent scalar edit.
                constant = next((model.working/'Constants').glob('*.xml'))
                raw, count = re.subn(rb'<Comment(?:\s*/>|>[^<]*</Comment>)',
                                     b'<Comment>Local indexed edit</Comment>', constant.read_bytes(), count=1)
                self.assertEqual(count, 1)
                constant.write_bytes(raw)
                constant_id = E.fromstring(raw)[0].get('uuid')
                prior = model.image[root]
                version = root_version()
                _, packet = prepare_indexed()
                self.assertEqual(set(packet), {constant_id})
                self.assertEqual(model.image[root], prior)
                self.assertEqual(root_version(), version)
                self.assert_xml(configuration.read_bytes(), reference)

                report = model.working/'Reports'/'SharedSettingsReport.xml'
                report_id = E.fromstring(report.read_bytes())[0].get('uuid')
                set_property(report, 'UseStandardCommands', 'false')
                _, packet = capture_preparation()
                self.assertEqual(invocations[0][0], ('cf','load'))
                self.assertTrue(any(command == ('cf','bootstrap') for command, _ in invocations))
                self.assertEqual(set(packet), {report_id})
                self.assertEqual(model.image[root], prior)
                self.assertEqual(root_version(), version)

    def test_partial_and_addressed_assign_replace_and_clear(self):
        from test_partial_rename import PartialRenameTests

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        configuration = case.working/'Configuration.xml'
        root, platform = case.ids['Configuration'], case.basis['platform']
        targets = {name: str(uuid4()) for name in ('DynamicListSettingsOne', 'DynamicListSettingsTwo')}
        new_files = []
        for name, oid in targets.items():
            raw, _ = declaration('SettingsStorage', name, oid, ('Manager',),
                                  '<DefaultSaveForm/><DefaultLoadForm/><AuxiliarySaveForm/><AuxiliaryLoadForm/>')
            register(configuration, 'SettingsStorage', name)
            new_files.append(write(case.working, f'SettingsStorages/{name}.xml', raw))
        first = next(iter(targets))
        set_property(configuration, PROPERTY, 'SettingsStorage.'+first)
        planned = model.model.prepare_addressed(root, [configuration,*new_files], set())
        self.assertEqual(set(planned['new_ids']), set(targets.values()))
        self.assert_native(packet_objects(planned)[root][1], root, platform, targets[first])
        initial, compiled = model.model.prepare()
        self.assert_native(model.model.verify_packet(initial, compiled)[root][1], root, platform, targets[first])
        model.model.advance(initial,compiled)

        for name in [*targets, None]:
            with self.subTest(name=name):
                reference = 'SettingsStorage.'+name if name else None
                set_property(configuration, PROPERTY, reference)
                if name:
                    set_property(configuration, 'Comment', 'Independent partial root edit')
                addressed = model.model.prepare_addressed(root, [configuration], set())
                sent = packet_objects(addressed)
                self.assertEqual(set(sent), {root})
                self.assert_native(sent[root][1], root, platform, targets.get(name, native.ZERO))
                self.assert_xml(addressed['target_files']['Configuration.xml'], reference,
                                comment='Independent partial root edit')

                dto, compiled = model.model.prepare()
                sent = model.model.verify_packet(dto, compiled)
                self.assertEqual(set(sent), {root})
                self.assert_native(sent[root][1], root, platform, targets.get(name, native.ZERO))
                model.model.advance(dto, compiled)
                self.assert_xml(configuration.read_bytes(), reference, comment='Independent partial root edit')
