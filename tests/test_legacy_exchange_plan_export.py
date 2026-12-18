"""Verify packet preparation from a revision-33 exchange plan."""

import os
import unittest
from xml.etree import ElementTree as ET

from crs_tools.exports import legacy_exchange_plan_export
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.changes import owner_presentation_changes
from crs_tools.changes import serialization_context
import test_partial_resources as fixtures
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects, source_docs
from test_settings_storage import set_property


def revision33(raw):
    body, = native.Parser(raw.decode('utf-8-sig')).documents()
    header = body[1]
    if native.val(header[0]) != '37':
        raise ValueError('Expected the current exchange plan fixture')
    header[0] = native.atom(33)
    del header[46:]
    common = header[12]
    common[0] = native.atom(1)
    common[1][0] = native.atom(0)
    del common[7:]
    return native.text_bytes([body])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class LegacyExchangePlanTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PartialResourceFamilyTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        self.oid = next(oid for oid, row in self.life.case.objects.items()
                        if native.val(row[0][2]) == metadata_identifiers.class_id('ExchangePlan'))
        self.image = self.life.model.image
        self.source = self.image[self.oid] = revision33(self.image[self.oid])
        body, = native.Parser(self.source.decode('utf-8-sig')).documents()
        header = body[1]
        self.identities = tuple(map(native.val, header[1:12]))
        self.assertIsNotNone(legacy_exchange_plan_export.project(self.source, self.oid))

    def assert_comment_packet(self, dto):
        self.assertEqual(dto['changed_ids'], [self.oid])
        docs, body, streams = packet_objects(dto)[self.oid]
        header = native.Parser(body.decode('utf-8-sig')).documents()[0][1]
        self.assertEqual(native.val(header[0]), '33')
        self.assertEqual(tuple(map(native.val, header[1:12])), self.identities)
        self.assertIn(b'Prepared legacy exchange plan', body)
        self.assertFalse(streams)
        before = self.life.case.objects[self.oid][0]
        saved = source_docs(docs)[0]
        self.assertEqual(serialization_context.external_versions(saved[11]),
                         serialization_context.external_versions(before[11]))

    def test_addressed_preparation_preserves_identities_and_resource_versions(self):
        view = self.case.resource.source_resource(self.oid, set())
        definition = view.data['objects'][self.oid]['definition']['path']
        set_property(self.life.working / definition, 'Comment', 'Prepared legacy exchange plan')
        self.assert_comment_packet(self.life.prepare())
        self.assertEqual(self.image[self.oid], self.source)

    def test_partial_workspace_prepares_legacy_plan_comment_and_presentation(self):
        self.case.initialize(self.oid)
        definition = self.case.coverage['objects'][self.oid]['definition']['path']
        path = self.case.working / definition
        set_property(path, 'Comment', 'Prepared legacy exchange plan')
        text = path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        q = legacy_exchange_plan_export.Q
        core = '{'+xml_namespaces.CORE+'}'
        field = root[0].find(q+'Properties/'+q+'ObjectPresentation')
        field[:] = []
        item = ET.SubElement(field, core+'item')
        ET.SubElement(item, core+'lang').text = 'ru'
        ET.SubElement(item, core+'content').text = 'Prepared presentation'
        path.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        packet, compiled = self.case.prepare(compiler=owner_presentation_changes.COMPILER)
        self.assertEqual(compiled['changed_records'], [self.oid])
        self.assert_comment_packet(packet)
        _, body, _ = packet_objects(packet)[self.oid]
        self.assertIn(b'Prepared presentation', body)
