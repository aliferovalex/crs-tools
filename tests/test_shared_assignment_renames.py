"""Verify shared numbering and settings assignments after stable UUID renames."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

from test_filter_and_external_source import declaration
from test_functional_options import add_definition
from test_partial_structure_preparation import packet_objects
from test_settings_storage import Q, set_property
from test_web_services import register
from test_ws_reference import write
from crs_tools.exports import configuration_export
from crs_tools.changes import declaration_name_projection as projection
from crs_tools.formats import xml_namespaces


ROOT_SETTINGS = {'CommonSettingsStorage': 'SharedSettings', 'ReportsUserSettingsStorage': 'SharedVariants',
                 'FormDataSettingsStorage': 'SharedFormSettings'}
REPORT_SETTINGS = {'SettingsStorage': 'SharedSettings', 'VariantsStorage': 'SharedVariants'}


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class SharedAssignmentRenameTests(unittest.TestCase):
    def seed(self, working, configuration, clone):
        first, first_path = clone('Document', 'NumberedDocumentOne')
        second, second_path = clone('Document', 'NumberedDocumentTwo')
        source = E.fromstring(first_path.read_bytes())[0].find(Q+'Properties')
        settings = ('NumberType', 'NumberLength', 'NumberAllowedLength', 'NumberPeriodicity', 'CheckUnique')
        properties = ''.join(f'<{name}>{source.findtext(Q+name)}</{name}>' for name in settings)
        numerator, numerator_path = add_definition(working, 'DocumentNumerator', 'DocumentNumerators',
                                                     'SharedNumerator', properties)
        alternate, _ = add_definition(working, 'DocumentNumerator', 'DocumentNumerators',
                                      'AlternateNumerator', properties)
        for path in (first_path, second_path):
            set_property(path, 'Numerator', 'DocumentNumerator.SharedNumerator')
        renames = [(numerator, working/numerator_path, 'DocumentNumerator')]
        identities = {'SharedNumerator': numerator, 'AlternateNumerator': alternate}
        for name in ROOT_SETTINGS.values():
            oid = str(uuid4())
            raw, _ = declaration('SettingsStorage', name, oid, ('Manager',),
                                  '<DefaultSaveForm/><DefaultLoadForm/><AuxiliarySaveForm/><AuxiliaryLoadForm/>')
            register(configuration, 'SettingsStorage', name)
            path = write(working, f'SettingsStorages/{name}.xml', raw)
            renames.append((oid, path, 'SettingsStorage'))
            identities[name] = oid
        for prop, name in ROOT_SETTINGS.items():
            set_property(configuration, prop, f'SettingsStorage.{name}')
        report = str(uuid4())
        name = 'SharedSettingsReport'
        raw, _ = declaration('Report', name, report, ('Object','Manager'),
            '<UseStandardCommands>true</UseStandardCommands><DefaultForm/><AuxiliaryForm/><MainDataCompositionSchema/>'
            '<DefaultSettingsForm/><AuxiliarySettingsForm/><DefaultVariantForm/><AuxiliaryVariantForm/>'
            '<VariantsStorage>SettingsStorage.SharedVariants</VariantsStorage><SettingsStorage>SettingsStorage.SharedSettings</SettingsStorage>'
            '<IncludeHelpInContents>false</IncludeHelpInContents><ExtendedPresentation/><Explanation/>')
        register(configuration, 'Report', name)
        report_path = write(working, f'Reports/{name}.xml', raw)
        consumers = [
            (first, first_path.relative_to(working).as_posix(), 'Document', {'Numerator': 'SharedNumerator'}),
            (second, second_path.relative_to(working).as_posix(), 'Document', {'Numerator': 'SharedNumerator'}),
            (report, report_path.relative_to(working).as_posix(), 'Report', REPORT_SETTINGS),
        ]
        return renames, identities, consumers

    def assert_assignments(self, body, record, identities, platform='8.5.1.1529'):
        oid, _, kind, assignments = record
        slots = projection.source_slots(body, oid, kind, platform)
        self.assertEqual(slots, {projection.PROPERTIES+Q+prop: {identities[name]} for prop, name in assignments.items()})

    def assert_xml(self, raw, record, *, edited=False):
        _, _, kind, assignments = record
        props = E.fromstring(raw)[0].find(Q+'Properties')
        for prop, name in assignments.items():
            target = 'DocumentNumerator' if kind == 'Document' else 'SettingsStorage'
            self.assertEqual(props.findtext(Q+prop), f'{target}.Renamed{name}')
        if edited:
            self.assertEqual(props.findtext(Q+'Comment'), 'Independent assignment edit')

    def complete_rename(self, *, change_consumers):
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_structure_compilation import PartialStoredCompilationTests

        model = CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        helper = PartialStoredCompilationTests()
        helper.root = model.working/'Configuration.xml'
        helper.case = SimpleNamespace(working=model.working, basis=model.basis,
            coverage={'objects': {oid: {'definition': row} for oid, row in records.items()}, 'files': {}})
        renames, identities, consumers = self.seed(model.working, helper.root, helper.clone)
        model.prepare_and_advance(direct_cache=True)
        root = (model.root, 'Configuration.xml', 'Configuration', ROOT_SETTINGS)
        original_bodies = {row[0]: model.image[row[0]] for row in [root,*consumers]}
        for record in [root,*consumers]:
            self.assert_assignments(model.image[record[0]], record, identities)
        root_text = helper.root.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(root_text)
        children = tree[0].find(Q+'ChildObjects')
        for _, declaration, kind in renames:
            current = 'Renamed'+declaration.stem
            entry = next(node for node in children.findall(Q+kind) if node.text == declaration.stem)
            entry.text = current
            moved = declaration.with_name(current+'.xml')
            moved.write_bytes(declaration.read_bytes().replace(declaration.stem.encode(), current.encode()))
            declaration.unlink()
        helper.root.write_text(xml_namespaces.render(tree, root_text, scopes), encoding='utf-8')
        edited = [consumers[0],consumers[2]] if change_consumers else []
        for _, path, _, _ in edited:
            set_property(model.working/path, 'Comment', 'Independent assignment edit')

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(dto['projected_reference_files']), {row[1] for row in [root,*consumers]})
        self.assertEqual(set(packet), {identity for identity, _, _ in renames} | {row[0] for row in edited})
        for record in [root,*consumers]:
            oid, path, _, _ = record
            self.assert_assignments(model.image[oid], record, identities)
            if record not in edited:
                self.assertEqual(model.image[oid], original_bodies[oid])
            self.assert_xml((model.working/path).read_bytes(), record, edited=record in edited)
            self.assert_xml((Path(model.basis['baseline_directory'])/path).read_bytes(), record, edited=record in edited)
        return model, [root,*consumers]

    def test_complete_reuses_all_consumer_bodies_for_rename_only(self):
        self.complete_rename(change_consumers=False)

    def test_complete_projects_assignments_with_independent_edits(self):
        self.complete_rename(change_consumers=True)

    def test_partial_and_addressed_project_assignments_and_keep_explicit_choice(self):
        from test_partial_rename import PartialRenameTests

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        root_id = case.ids['Configuration']
        configuration = case.working/'Configuration.xml'
        renames, identities, consumers = self.seed(case.working, configuration, model.model.fixture.clone)
        model.model.advance(*model.model.prepare())
        root = (root_id, 'Configuration.xml', 'Configuration', ROOT_SETTINGS)
        root_before = case.image[root_id]
        model.materialize([root_id, *[row[0] for row in renames], *[row[0] for row in consumers]])
        moved = [model.rename(oid, 'Renamed'+path.stem, materialize=False)[1] for oid, path, _ in renames]
        for _, path, _, _ in consumers:
            set_property(case.working/path, 'Comment', 'Independent assignment edit')
        selected = [configuration,*moved,*[case.working/row[1] for row in consumers]]
        originals = {path: path.read_bytes() for path in selected}

        addressed = model.model.prepare_addressed(root_id, selected, set())
        sent = packet_objects(addressed)
        self.assertNotIn(root_id, sent)
        for record in [root,*consumers]:
            self.assert_xml(addressed['target_files'][record[1]], record, edited=record != root)
            if record != root:
                self.assert_assignments(sent[record[0]][1], record, identities)
        self.assertEqual({path: path.read_bytes() for path in selected}, originals)

        document = case.working/consumers[0][1]
        report_file = case.working/consumers[2][1]
        set_property(document, 'Numerator', 'DocumentNumerator.AlternateNumerator')
        set_property(report_file, 'VariantsStorage', 'SettingsStorage.RenamedSharedFormSettings')
        set_property(configuration, 'ReportsUserSettingsStorage', 'SettingsStorage.RenamedSharedSettings')
        explicit = model.model.prepare_addressed(root_id, selected, set())
        explicit_packet = packet_objects(explicit)
        replacements = [(consumers[0], {'Numerator': 'AlternateNumerator'}),
                        (consumers[2], dict(REPORT_SETTINGS, VariantsStorage='SharedFormSettings')),
                        (root, dict(ROOT_SETTINGS, ReportsUserSettingsStorage='SharedSettings'))]
        for record, assignments in replacements:
            explicit_record = (*record[:3], assignments)
            self.assert_assignments(explicit_packet[record[0]][1], explicit_record, identities)
        for path in (document, report_file, configuration):
            path.write_bytes(originals[path])

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assertNotIn(root_id, sent)
        for record in consumers:
            self.assert_assignments(sent[record[0]][1], record, identities)
        self.assertEqual(set(compiled['projected_reference_files']), {row[1] for row in [root,*consumers]})
        model.model.advance(dto, compiled)
        self.assertEqual(case.image[root_id], root_before)
        for record in [root,*consumers]:
            self.assert_xml((case.working/record[1]).read_bytes(), record, edited=record != root)
