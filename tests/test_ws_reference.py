"""Verify WSDL definition ownership and addressed WSReference changes."""
import os
import unittest
from uuid import uuid4

import test_configuration_commit as complete_fixtures
import test_object_resources as fixtures
import test_partial_resources as partial_fixtures
from test_common_commands import remove_registrations
from test_partial_structure_preparation import packet_objects
from test_settings_storage import set_property
from test_web_services import register
import export_coverage
import object_resources
import xml_compare
import xml_namespaces


NAME = 'AddressedWebReference'
DECLARATION = f'WSReferences/{NAME}.xml'
EXT = f'WSReferences/{NAME}/Ext'
WSDL = EXT + '/WSDefinition.xml'
OLD_IMPORT = EXT + '/1.xsd'
NEW_IMPORT = EXT + '/2.xsd'
WSDL_XML = b'''<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:xsd="http://www.w3.org/2001/XMLSchema"
    xmlns:tns="urn:crs:ws-reference" targetNamespace="urn:crs:ws-reference">
  <types><xsd:schema targetNamespace="urn:crs:ws-reference" xmlns:target="urn:crs:ws-reference">
    <xsd:import namespace="urn:crs:imports" schemaLocation="1.xsd"/>
    <xsd:simpleType name="Code"><xsd:restriction base="xsd:string"/></xsd:simpleType>
    <xsd:element name="Message" type="target:Code"/>
  </xsd:schema></types>
</definitions>
'''
IMPORT_XML = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:crs:imports"/>'


def write(directory, path, raw):
    file = directory / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(raw)
    return file


def write_reference(directory):
    oid, type_id, value_id = (str(uuid4()) for _ in range(3))
    declaration = (
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
        f'<WSReference uuid="{oid}"><InternalInfo><xr:GeneratedType name="WSReferenceManager.{NAME}" category="Manager">'
        f'<xr:TypeId>{type_id}</xr:TypeId><xr:ValueId>{value_id}</xr:ValueId></xr:GeneratedType></InternalInfo>'
        f'<Properties><Name>{NAME}</Name><Synonym/><Comment/><LocationURL>https://example.invalid/reference.wsdl</LocationURL>'
        '</Properties></WSReference></MetaDataObject>').encode()
    register(directory / 'Configuration.xml', 'WSReference', NAME)
    write(directory, DECLARATION, declaration)
    write(directory, WSDL, WSDL_XML)
    write(directory, OLD_IMPORT, IMPORT_XML)
    return oid


class WSDefinitionComparisonTests(unittest.TestCase):
    def test_only_equivalent_schema_qnames_are_accepted(self):
        altered_prefix = WSDL_XML.replace(b'target:Code', b'tns:Code')
        self.assertTrue(xml_compare.file_equal(WSDL, WSDL_XML, altered_prefix))
        self.assertFalse(xml_compare.file_equal(WSDL, WSDL_XML, altered_prefix.replace(b'urn:crs:ws-reference" targetNamespace',
                                                                                     b'urn:crs:other" targetNamespace')))
        self.assertFalse(xml_compare.file_equal(OLD_IMPORT, IMPORT_XML, IMPORT_XML + b'\n'))

    def test_import_ownership_can_be_recovered_from_primary_output(self):
        outputs = {'entry.0': [WSDL]}
        siblings = [WSDL, OLD_IMPORT, EXT + '/nested/other.xsd', DECLARATION]
        self.assertEqual(export_coverage.companion_outputs(outputs, siblings, lambda _: WSDL_XML),
                         {'entry.0': [WSDL, OLD_IMPORT]})
        outputs['competing.0'] = [OLD_IMPORT]
        with self.assertRaisesRegex(ValueError, 'competing native owners'):
            export_coverage.companion_outputs(outputs, siblings, lambda _: WSDL_XML)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class WSReferencePreparationTests(unittest.TestCase):
    def test_addressed_create_edit_replace_definition_and_delete(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        owner = life.oid
        oid = write_reference(life.working)
        sent = packet_objects(created := life.prepare())
        key = oid + '.0'
        self.assertEqual(set(sent), {oid, owner})
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'1.xsd': IMPORT_XML})
        life.promote_locally(created)
        original_stream = life.model.image[key]

        fixture.source_resource(oid, {key})
        self.assertEqual((life.working / OLD_IMPORT).read_bytes(), IMPORT_XML)
        self.assertTrue(xml_compare.file_equal(WSDL, (life.working / WSDL).read_bytes(), WSDL_XML))
        files = {path: (life.working / path).read_bytes() for path in (DECLARATION, WSDL, OLD_IMPORT)}
        records = object_resources.xml_records(files)
        with self.assertRaisesRegex(ValueError, 'omitted native asset'):
            export_coverage.require_complete_export({key: original_stream}, records,
                {name: raw for name, raw in files.items() if name != OLD_IMPORT})
        files[OLD_IMPORT] += b'\n'
        with self.assertRaisesRegex(ValueError, 'changed native WSReference import'):
            export_coverage.require_complete_export({key: original_stream}, records, files)

        fixture.source_resource(oid, set())
        life.calls.clear()
        set_property(life.working / DECLARATION, 'LocationURL', 'https://example.invalid/updated.wsdl')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        self.assertNotIn(key, {row['name'] for _, streams in life.calls for row in streams})
        life.promote_locally(edited)
        self.assertEqual(life.model.image[key], original_stream)

        fixture.source_resource(oid, set())
        write(life.working, NEW_IMPORT, IMPORT_XML + b'\n')
        for with_declaration in (True, False):
            if not with_declaration:
                (life.working / DECLARATION).unlink()
            with self.assertRaisesRegex(ValueError, 'Materialize the whole WSReference definition'):
                life.prepare()
        write(life.working, WSDL, WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        body = life.model.image[oid]
        sent = packet_objects(replaced := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1], body)
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'2.xsd': IMPORT_XML + b'\n'})
        self.assertIn(OLD_IMPORT, replaced['review']['deleted_files'])
        life.promote_locally(replaced)
        fixture.source_resource(oid, {key})
        self.assertEqual((life.working / NEW_IMPORT).read_bytes(), IMPORT_XML + b'\n')
        self.assertFalse((life.working / OLD_IMPORT).exists())

        configuration = life.root_source()
        remove_registrations(configuration, ('WSReference', NAME))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [oid])
        self.assertEqual(set(sent), {owner})
        life.promote_locally(deleted)
        self.assertNotIn(key, life.model.image)

    def test_partial_baseline_replaces_same_bundle_and_tracks_import_removal(self):
        fixture = partial_fixtures.PartialResourceFamilyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        oid = write_reference(life.working)
        life.promote_locally(life.prepare())
        key = oid + '.0'
        fixture.initialize(oid)
        self.assertEqual(set(fixture.coverage['entries'][key]['outputs']), {WSDL, OLD_IMPORT})
        (fixture.working / DECLARATION).unlink()
        (fixture.working / OLD_IMPORT).unlink()
        write(fixture.working, WSDL, WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        write(fixture.working, NEW_IMPORT, IMPORT_XML + b'\n')

        dto, _ = fixture.prepare()
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1], life.model.image[oid])
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'2.xsd': IMPORT_XML + b'\n'})

    def test_complete_xml_adds_reference_and_import_in_one_packet(self):
        fixture = complete_fixtures.CompleteStandaloneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        oid = write_reference(fixture.working)
        dto, sent = fixture.prepare_and_advance(direct_cache=True)
        key = oid + '.0'
        self.assertEqual(dto['new_ids'], [oid])
        self.assertEqual(set(sent), {fixture.root, oid})
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'1.xsd': IMPORT_XML})
