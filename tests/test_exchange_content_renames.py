"""Verify stored participant rename projection in the whole exchange plan content."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree as E

import test_configuration_commit as complete
import test_partial_rename as partial
from test_partial_structure_preparation import packet_objects
from test_stored_interface_selector_renames import RENAMED, move_sources
from crs_tools.exports import configuration_export
from crs_tools.changes import exchange_content_name_projection as projection
from crs_tools.metadata import native_resource_references
from crs_tools.changes.partial_exchange_content import CONTENT_PATH, SUFFIX, members
from crs_tools.cache import repository_cache
from crs_tools.changes import standalone_exchange
from crs_tools.formats import xml_namespaces


class ExchangeContentProofTests(unittest.TestCase):
    def test_native_source_mode_must_match_before_projecting_a_name(self):
        oid = str(uuid4())
        old, new = 'Catalog.Before', 'Catalog.After'
        path = 'ExchangePlans/Example/Ext/Content.xml'
        names = SimpleNamespace(renamed={old: new}, old={old: (oid, oid, ())},
                                change=lambda label, ids: new if label == old and oid in ids else None)
        raw = (f'<ExchangePlanContent xmlns="{projection.Q[1:-1]}" version="2.21">'
               f'<Item><Metadata>{old}</Metadata><AutoRecord>Allow</AutoRecord></Item></ExchangePlanContent>').encode()
        with patch.object(native_resource_references, 'exchange_plan_modes', return_value={oid: 0}):
            self.assertEqual(projection.project_file(names, raw, raw, path, path, lambda: b''), (raw, raw))
        with patch.object(native_resource_references, 'exchange_plan_modes', return_value={oid: 1}):
            edited = raw.replace(b'>Allow<', b'>Deny<')
            old_xml, new_xml = projection.project_file(names, raw, edited, path, path, lambda: b'')
            self.assertEqual(members(path, old_xml), {new: 'Allow'})
            self.assertEqual(members(path, new_xml), {new: 'Deny'})

    def test_standalone_uses_native_list_and_selector_slots(self):
        catalog, plan = str(uuid4()), str(uuid4())
        old, new = 'Catalog.Before', 'Catalog.After'
        old_plan, new_plan = 'ExchangePlan.Before', 'ExchangePlan.After'
        ids = {old: catalog, old_plan: plan}
        renames = {old: new, old_plan: new_plan}
        names = SimpleNamespace(renamed=renames, old={label: (oid, oid, ()) for label, oid in ids.items()},
                                change=lambda label, available: renames[label] if ids[label] in available else None)
        raw = (f'<StandaloneContent xmlns="{standalone_exchange.Q[1:-1]}" version="2.21">'
               f'<UsedItem><Metadata>{old}</Metadata></UsedItem>'
               f'<PriorityItem><Metadata>{old_plan}</Metadata><Priority>LocalServer</Priority></PriorityItem>'
               f'<DataExchangeSettings><ExchangePlanUUID>{old_plan}</ExchangePlanUUID>'
               '<ExchangeOnChangeData>true</ExchangeOnChangeData><ExchangePeriod>300</ExchangePeriod>'
               '<TransactionCount>1000</TransactionCount><InactiveNodesCleanupTimeout>0</InactiveNodesCleanupTimeout>'
               '</DataExchangeSettings></StandaloneContent>').encode()
        with patch.object(standalone_exchange, 'contents', return_value=([], [catalog], [], [plan])):
            _, effective = standalone_exchange.project_names(names, raw, raw, lambda: b'')
        tree, _, selector, _ = standalone_exchange.settings(effective)
        q = standalone_exchange.Q
        self.assertEqual(tree.findtext(q+'UsedItem/'+q+'Metadata'), old)
        self.assertEqual(tree.findtext(q+'PriorityItem/'+q+'Metadata'), old_plan)
        self.assertEqual(selector.text, new_plan)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class ExchangeContentRenameTests(unittest.TestCase):
    def complete_rename(self, *, change_mode):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        catalog = records[model.catalog]['name']
        path = records[model.plan_id]['path'][:-4]+CONTENT_PATH
        definition, resource = model.catalog_path, model.working/path
        key = model.plan_id+SUFFIX
        original_stream = model.image[key]
        original_version = repository_cache.versions(model.image['versions'])[key]
        original_modes = native_resource_references.exchange_plan_modes(original_stream)
        original_standalone = model.image[model.key]
        standalone_version = repository_cache.versions(model.image['versions'])[model.key]
        original_xml = resource.read_bytes()
        self.assertEqual(original_modes[model.catalog], 1)
        self.assertEqual(members(path, original_xml)['Catalog.'+catalog], 'Allow')
        moved = move_sources(model.working, {'Catalog': (model.catalog, catalog, definition)})
        self.assertEqual(moved[0].stem, RENAMED['Catalog'])
        if change_mode:
            resource.write_bytes(original_xml.replace(b'>Allow<', b'>Deny<', 1))

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(dto['projected_reference_files']), {path, standalone_exchange.PATH})
        self.assertIn(model.catalog, packet)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        expected = dict(original_modes)
        if change_mode:
            self.assertEqual(set(packet[model.plan_id][2]), {key})
            expected[model.catalog] = 0
        else:
            self.assertNotIn(model.plan_id, packet)
            self.assertEqual(model.image[key], original_stream)
            self.assertEqual(repository_cache.versions(model.image['versions'])[key], original_version)
        self.assertEqual(native_resource_references.exchange_plan_modes(model.image[key]), expected)
        self.assertEqual(model.image[model.key], original_standalone)
        self.assertEqual(repository_cache.versions(model.image['versions'])[model.key], standalone_version)
        expected_xml = members(path, original_xml)
        del expected_xml['Catalog.'+catalog]
        expected_xml['Catalog.'+RENAMED['Catalog']] = 'Deny' if change_mode else 'Allow'
        for directory in (model.working, Path(model.basis['baseline_directory'])):
            self.assertEqual(members(path, (directory/path).read_bytes()), expected_xml)
            self.assertIn(('Catalog.'+RENAMED['Catalog']).encode(), (directory/standalone_exchange.PATH).read_bytes())

    def test_complete_reuses_the_original_content_stream_and_version(self):
        self.complete_rename(change_mode=False)

    def test_complete_keeps_a_mode_edit_alongside_the_rename(self):
        self.complete_rename(change_mode=True)

    def test_complete_retains_the_native_selector_when_the_exchange_plan_is_renamed(self):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        path = model.working/standalone_exchange.PATH
        raw = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        settings = tree.find(standalone_exchange.SETTINGS)
        if settings is None:
            settings = E.SubElement(tree, standalone_exchange.SETTINGS)
        else:
            settings.clear()
        E.SubElement(settings, standalone_exchange.SELECTOR).text = model.plan_name
        for field, value in zip(standalone_exchange.OPTION_NAMES, ('false', '600', '1500', '30')):
            E.SubElement(settings, standalone_exchange.Q+field).text = value
        path.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        model.prepare_and_advance(direct_cache=True)
        old = model.image[model.key]
        version = repository_cache.versions(model.image['versions'])[model.key]
        record = configuration_export.inventory(model.working)[2][model.plan_id]
        renamed = 'RenamedBoundExchangePlan'
        move_sources(model.working,
                     {'ExchangePlan': (model.plan_id, record['name'], model.working/record['path'])},
                     {'ExchangePlan': renamed})
        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(model.plan_id, packet)
        self.assertEqual(dto['projected_reference_files'], [standalone_exchange.PATH])
        self.assertEqual(model.image[model.key], old)
        self.assertEqual(repository_cache.versions(model.image['versions'])[model.key], version)
        self.assertEqual(standalone_exchange.contents(old)[3], [model.plan_id, '0', '600', '1500', '0', '30'])
        _, _, final, _ = standalone_exchange.settings(path.read_bytes())
        self.assertEqual(final.text, 'ExchangePlan.'+renamed)

    def test_partial_and_addressed_keep_a_mode_edit_and_explicit_replacement(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        catalog, root = case.ids['Catalog'], case.ids['Configuration']
        alternate, _ = model.model.fixture.clone('Catalog', 'AlternateExchangeParticipant')
        model.model.advance(*model.model.prepare())
        plan, = (oid for oid, row in case.coverage['objects'].items() if row['definition']
                 and row['definition']['kind'] == 'ExchangePlan')
        definition = case.coverage['objects'][plan]['definition']['path']
        path = definition[:-4]+CONTENT_PATH
        key = plan+SUFFIX
        self.assertEqual(case.coverage['entries'][key]['outputs'], [path])
        model.materialize([root, catalog, plan])
        resource = case.working/path
        old = 'Catalog.'+case.coverage['objects'][catalog]['definition']['name']
        new = 'Catalog.'+RENAMED['Catalog']
        original = resource.read_bytes()
        before = native_resource_references.exchange_plan_modes(case.image[key])
        _, moved = model.rename(catalog, RENAMED['Catalog'], materialize=False)
        edited = original.replace(b'>Allow<', b'>Deny<', 1)
        resource.write_bytes(edited)
        selected = [case.working/'Configuration.xml', moved, resource]
        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        expected = dict(before)
        expected[catalog] = 0
        self.assertEqual(native_resource_references.exchange_plan_modes(packet[plan][2][key]), expected)
        self.assertEqual(members(path, addressed['target_files'][path])[new], 'Deny')
        self.assertEqual(resource.read_bytes(), edited)

        resource.write_bytes(edited.replace(old.encode(), b'Catalog.AlternateExchangeParticipant'))
        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        replaced = dict(expected)
        del replaced[catalog]
        replaced[alternate] = 0
        self.assertEqual(native_resource_references.exchange_plan_modes(packet[plan][2][key]), replaced)
        resource.write_bytes(edited)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertEqual(set(compiled['projected_reference_files']), {path, standalone_exchange.PATH})
        self.assertEqual(native_resource_references.exchange_plan_modes(packet[plan][2][key]), expected)
        model.model.advance(dto, compiled)
        self.assertEqual(members(path, resource.read_bytes())[new], 'Deny')

    def test_scoped_standalone_preserves_a_move_between_lists_and_settings_edit(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        root, catalog = case.ids['Configuration'], case.ids['Catalog']
        path, q = standalone_exchange.PATH, standalone_exchange.Q
        key, = (key for key, entry in case.coverage['entries'].items() if entry['outputs'] == [path])
        before = standalone_exchange.contents(case.image[key])
        self.assertIn(catalog, before[0])
        model.materialize([root, catalog])
        resource = case.working/path
        source = resource.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(source)
        old = 'Catalog.'+case.coverage['objects'][catalog]['definition']['name']
        item = next(item for item in tree.findall(q+'UsedItem') if item.findtext(q+'Metadata') == old)
        tree.remove(item)
        item.tag = q+'UnusedItem'
        tree.insert(list(tree).index(tree.find(q+'DataExchangeSettings')), item)
        tree.find(q+'DataExchangeSettings/'+q+'ExchangePeriod').text = '600'
        submitted = xml_namespaces.render(tree, source, scopes).encode('utf-8')
        _, moved = model.rename(catalog, RENAMED['Catalog'], materialize=False)
        resource.write_bytes(submitted)

        addressed = model.model.prepare_addressed(root, [case.working/'Configuration.xml', moved, resource], set())
        packet = packet_objects(addressed)
        after = standalone_exchange.contents(packet[root][2][key])
        self.assertEqual(set(after[0]), set(before[0])-{catalog})
        self.assertEqual(set(after[1]), set(before[1])|{catalog})
        self.assertEqual(after[3][2], '600')
        expected = 'Catalog.'+RENAMED['Catalog']
        result = E.fromstring(addressed['target_files'][path])
        self.assertIn(expected, [node.findtext(q+'Metadata') for node in result.findall(q+'UnusedItem')])
        self.assertEqual(resource.read_bytes(), submitted)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertIn(path, compiled['projected_reference_files'])
        self.assertEqual(standalone_exchange.contents(packet[root][2][key]), after)
        model.model.advance(dto, compiled)
        result = E.fromstring(resource.read_bytes())
        self.assertIn(expected, [node.findtext(q+'Metadata') for node in result.findall(q+'UnusedItem')])
