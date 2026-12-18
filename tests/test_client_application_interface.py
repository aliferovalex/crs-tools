"""The whole client interface is compiled by ibcmd as one root resource."""
import os
import unittest
import uuid
from unittest import mock

import test_partial_resources as fixtures
from crs_tools.metadata import native_resource_references
from crs_tools.changes import packet_builder
from crs_tools.changes import xml_compare
from test_partial_structure_preparation import packet_objects


PATH = 'Ext/ClientApplicationInterface.xml'
SECTIONS = 'b553047f-c9aa-4157-978d-448ecad24248'
PANELS = (
    SECTIONS,
    '13322b22-3960-4d68-93a6-fe2dd7f28ca3',
    'c933ac92-92cd-459d-81cc-e0c8a83ced99',
    'cbab57f2-a0f3-4f0a-89ea-4cb19570ab75',
    'b2735bd3-d822-4430-ba59-c9e869693b24',
    '8e10648b-f52d-4ec2-b4dd-87de33778d95',
)


def layout(representation=None, *, omit=None, position=None):
    definitions = []
    for panel in PANELS:
        if panel == omit:
            continue
        start = f'<panelDef id="{panel}"'
        definitions.append(start + f'><spr>{representation}</spr></panelDef>'
                           if panel == SECTIONS and representation else start + '/>')
    area = f'<top><panel id="{position}"><uuid>{SECTIONS}</uuid></panel></top>' if position else ''
    return ('<ClientApplicationInterface xmlns="http://v8.1c.ru/8.2/managed-application/core" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="InterfaceLayouter">'
            + area + ''.join(definitions) + '</ClientApplicationInterface>').encode('utf-8')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class ClientApplicationInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PartialResourceFamilyTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        self.life.root_source()
        self.oid = self.life.oid
        self.path = self.life.working / PATH
        self.path.parent.mkdir(exist_ok=True)

    def create(self):
        self.path.write_bytes(layout())
        result = self.life.prepare()
        self.key = next(key for key in packet_objects(result)[self.oid][2] if key.endswith('.b'))
        self.assert_stream(result)
        self.life.promote_locally(result)

    def assert_stream(self, result):
        self.assertEqual(result['changed_ids'], [self.oid])
        _, body, streams = packet_objects(result)[self.oid]
        self.assertEqual(body, self.life.model.image[self.oid])
        self.assertEqual(set(streams), {self.key})
        native_resource_references.validate_client_application_interface(streams[self.key])

    def test_addressed_client_panel_representation_uses_one_stream(self):
        self.create()
        self.case.resource.source_resource(self.oid, {self.key})
        path = self.life.working / PATH
        self.assertTrue(xml_compare.file_equal(PATH, path.read_bytes(), layout()))
        path.write_bytes(layout('PictureOnLeftAndText'))
        self.assert_stream(self.life.prepare())

    def test_partial_client_panel_placement_promotes(self):
        self.create()
        self.case.initialize(self.oid)
        (self.case.working / PATH).write_bytes(layout('PictureOnLeftAndText', position=str(uuid.uuid4())))
        result, compiled = self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.assert_stream(result)
        self.assertEqual(compiled['changed_records'], [self.key])
        self.case.advance(result, compiled)

    def test_omitting_a_standard_panel_is_rejected_before_packaging(self):
        self.path.write_bytes(layout(omit=PANELS[1]))
        with mock.patch.object(packet_builder, 'assemble', side_effect=AssertionError('Incomplete panel set reached packet')):
            with self.assertRaisesRegex(ValueError, 'requires the complete standard panel definitions'):
                self.life.prepare()
