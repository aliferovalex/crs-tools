"""Exercise ExchangePlan tabular changes with a compiler that exports them."""
import os
from pathlib import Path
import unittest
from unittest import mock
from xml.etree import ElementTree

import test_agent_addressed_sources as addressed_tests
import test_configuration_commit as complete_tests
from test_partial_inline import tabular_section
import test_partial_structure_preparation as partial_tests

import configuration_export
import metadata_context
import native_metadata
import partial_baseline
import serialization_context
import xml_namespaces

Q = configuration_export.Q
EXTENDED_COMPILER = os.environ.get('CRS_IBCMD_EXTENDED_TEST_EXE')


def add_section(path):
    original = path.read_text(encoding='utf-8-sig')
    tree, scopes = xml_namespaces.parse(original)
    owner = tree[0]
    section = tabular_section('ExchangePlan', owner.findtext(Q + 'Properties/' + Q + 'Name'))
    owner.find(Q + 'ChildObjects').append(section)
    path.write_text(xml_namespaces.render(tree, original, scopes), encoding='utf-8')
    return section


def features(docs):
    return {native_metadata.val(value) for value in docs[0][13][1:]}


@unittest.skipUnless(EXTENDED_COMPILER, 'Select an ibcmd-rs build with ExchangePlan tabular export')
class ExchangePlanTabularTests(unittest.TestCase):
    def fixture(self, fixture_type):
        model = fixture_type()
        self.addCleanup(model.doCleanups)
        with mock.patch.dict(os.environ, CRS_IBCMD_TEST_EXE=EXTENDED_COMPILER):
            model.setUp()
        return model

    def assert_packet(self, dto, sent, owner, expected_features, original_docs):
        self.assertEqual(dto['changed_ids'], [owner])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        docs, _, streams = sent[owner]
        self.assertFalse(streams)
        self.assertEqual(features(docs), expected_features)
        initial = serialization_context.external_versions(original_docs[0][11])
        self.assertTrue(initial)
        saved = serialization_context.external_versions(partial_tests.source_docs(docs)[0][11])
        self.assertEqual(saved, initial)

    def test_complete_plan_adds_and_removes_tabular_section(self):
        model = self.fixture(complete_tests.CompleteStandaloneTests)
        owner = model.plan_id
        definition = configuration_export.inventory(model.working)[2][owner]['path']
        declaration = model.working / definition
        original = declaration.read_bytes()
        original_docs = model.objects[owner]
        source_features = features(original_docs)
        section = add_section(declaration)
        new_features = {node.attrib['uuid'] for node in section.iter() if 'uuid' in node.attrib}
        dto, sent = model.prepare_and_advance()
        self.assert_packet(dto, sent, owner, source_features | new_features, original_docs)
        frozen = Path(model.basis['baseline_directory']) / definition
        self.assertEqual(ElementTree.fromstring(frozen.read_bytes()).find('.//' + Q + 'TabularSection').get('uuid'),
                         section.get('uuid'))

        declaration.write_bytes(original)
        dto, sent = model.prepare_and_advance()
        self.assert_packet(dto, sent, owner, source_features, original_docs)
        frozen = Path(model.basis['baseline_directory']) / definition
        self.assertIsNone(ElementTree.fromstring(frozen.read_bytes()).find('.//' + Q + 'TabularSection'))

    def test_partial_plan_adds_renames_and_removes_tabular_section(self):
        model = self.fixture(partial_tests.PartialStoredPreparationTests)
        case = model.case
        owner, definition = next(
            (oid, row['definition']['path'])
            for oid, row in case.coverage['objects'].items()
            if row.get('definition') and row['definition']['kind'] == 'ExchangePlan'
        )
        partial_baseline.materialize(dict(cache_directory=str(case.cache.directory),
                                          baseline_id=case.basis['baseline_id'], object_ids=[owner]))
        declaration = case.working / definition
        original = declaration.read_bytes()
        original_docs = metadata_context.context_objects(case.data['context'])[owner]
        source_features = features(original_docs)
        section = add_section(declaration)
        new_features = {node.attrib['uuid'] for node in section.iter() if 'uuid' in node.attrib}
        dto, compiled = model.prepare()
        self.assertEqual(set(compiled['inline_changes'][owner]['added']), new_features)
        self.assert_packet(dto, model.verify_packet(dto, compiled), owner, source_features | new_features, original_docs)
        model.advance(dto, compiled)

        raw = declaration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        column = tree.find('.//' + Q + 'TabularSection/' + Q + 'ChildObjects/' + Q + 'Attribute')
        column.find(Q + 'Properties/' + Q + 'Name').text = 'RenamedExchangeColumn'
        declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        dto, compiled = model.prepare()
        self.assertEqual(compiled['inline_changes'][owner]['renamed'], [column.get('uuid')])
        self.assert_packet(dto, model.verify_packet(dto, compiled), owner, source_features | new_features, original_docs)
        model.advance(dto, compiled)

        declaration.write_bytes(original)
        dto, compiled = model.prepare()
        self.assertEqual(set(compiled['inline_changes'][owner]['removed']), new_features)
        self.assert_packet(dto, model.verify_packet(dto, compiled), owner, source_features, original_docs)
        model.advance(dto, compiled)


    def test_addressed_mcp_adds_tabular_section_without_a_complete_cf(self):
        basis = self.fixture(partial_tests.PartialStoredPreparationTests).case
        owner, definition = next(
            (oid, row['definition']['path'])
            for oid, row in basis.coverage['objects'].items()
            if row.get('definition') and row['definition']['kind'] == 'ExchangePlan'
        )
        model = self.fixture(addressed_tests.AddressedAgentSourceTests)
        (model.life.working / model.life.model.name).unlink()
        declaration = model.life.working / definition
        declaration.parent.mkdir(parents=True, exist_ok=True)
        declaration.write_bytes((Path(basis.basis['baseline_directory']) / definition).read_bytes())
        section = add_section(declaration)
        new_features = {node.attrib['uuid'] for node in section.iter() if 'uuid' in node.attrib}
        original = model.life.case.objects[owner]
        model.select(owner)

        result, saved, streams = model.invoke(mcp_call=True)

        self.assertFalse(result['baseline_required'])
        self.assertEqual(result['plan']['changed_files'], [definition])
        self.assertEqual(saved['packet']['changed_ids'], [owner])
        self.assertEqual(set(saved['packet']['verification'][0]['features']), features(original) | new_features)
        self.assertEqual(streams, set(serialization_context.external_versions(original[0][11])))
        self.assertFalse([row for row in saved['packet']['externals'] if row['action'] == 1])
