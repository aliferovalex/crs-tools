"""Verify whole role rights across UUID-preserving WebService operation renames."""
import os
from pathlib import Path
import unittest
from uuid import uuid4

import test_configuration_commit as complete
import test_partial_rename as partial
from test_partial_structure_preparation import packet_objects
from test_web_services import SERVICE, SERVICE_PATH, register, write_package, write_service
from test_ws_reference import write
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.cache import repository_cache
from crs_tools.changes import role_rights_native
from crs_tools.formats import xml_namespaces


OLD = f'WebService.{SERVICE}.Operation.Ping'
NEW = f'WebService.{SERVICE}.Operation.CheckPing'
OTHER = f'WebService.{SERVICE}.Operation.Echo'
ROLE = 'CallWebServiceOperation'
RIGHTS = f'Roles/{ROLE}/Ext/Rights.xml'


def seed(working):
    write_package(working)
    service, operation, param = write_service(working)
    definition = working/SERVICE_PATH
    raw = definition.read_bytes()
    start = raw.index(b'<Operation ')
    stop = raw.index(b'</Operation>')+len(b'</Operation>')
    alternate = str(uuid4())
    echo = (raw[start:stop].replace(operation.encode(), alternate.encode())
            .replace(param.encode(), str(uuid4()).encode()).replace(b'<Name>Ping</Name>', b'<Name>Echo</Name>'))
    definition.write_bytes(raw[:stop]+echo+raw[stop:])
    role = str(uuid4())
    register(working/'Configuration.xml', 'Role', ROLE)
    write(working, f'Roles/{ROLE}.xml',
          (f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21"><Role uuid="{role}">'
           f'<Properties><Name>{ROLE}</Name><Synonym/><Comment/></Properties></Role></MetaDataObject>').encode())
    write(working, RIGHTS,
          ('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
           ' xsi:type="Rights" version="2.21"><setForNewObjects>false</setForNewObjects>'
           '<setForAttributesByDefault>true</setForAttributesByDefault><independentRightsOfChildObjects>false'
           f'</independentRightsOfChildObjects><object><name>{OLD}</name>'
           '<right><name>Use</name><value>true</value></right></object></Rights>').encode())
    return service, operation, alternate, role


def rename_operation(definition):
    raw = definition.read_bytes()
    definition.write_bytes(raw.replace(b'<Name>Ping</Name>', b'<Name>CheckPing</Name>'))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class WebServiceOperationRightsTests(unittest.TestCase):
    def assert_native_operations(self, raw, service, service_name, operation, alternate):
        body = native.Parser(raw.decode('utf-8-sig')).documents()
        self.assertEqual(native_object_reader.webservice_operations(body, service, service_name, '8.5.1.1529'),
                         {'CheckPing': operation, 'Echo': alternate})

    def test_complete_reuses_rights_stream_and_updates_its_readable_path(self):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        service, operation, alternate, role = seed(model.working)
        model.prepare_and_advance(direct_cache=True)
        key = role+'.0'
        before = {name: model.image[name] for name in (service+'.0', role, key, 'versions')}
        rename_operation(model.working/SERVICE_PATH)

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(packet), {service})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(dto['projected_reference_files'], [RIGHTS])
        self.assert_native_operations(packet[service][1], service, SERVICE, operation, alternate)
        for name in (service+'.0', role, key):
            self.assertEqual(model.image[name], before[name])
            self.assertEqual(repository_cache.versions(model.image['versions'])[name],
                             repository_cache.versions(before['versions'])[name])
        self.assertEqual(role_rights_native.file_references(model.image[key]), {operation})
        for directory in (model.working, Path(model.basis['baseline_directory'])):
            self.assertIn(NEW.encode(), (directory/RIGHTS).read_bytes())

    def test_partial_and_addressed_keep_independent_rights_changes(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        root = case.ids['Configuration']
        service, operation, alternate, role = seed(case.working)
        model.model.advance(*model.model.prepare())
        key = role+'.0'
        original_stream = case.image[key]
        original_module = case.image[service+'.0']
        model.materialize([root, service, role])
        config = case.working/'Configuration.xml'
        rights = case.working/RIGHTS
        service_name = 'Renamed'+SERVICE
        _, definition = model.rename(service, service_name, materialize=False)
        rename_operation(definition)
        selected = [config, definition, rights]
        addressed = model.model.prepare_addressed(root, selected, set())
        self.assertEqual(set(packet_objects(addressed)), {service})
        dto, compiled = model.model.prepare()
        self.assertEqual(set(model.model.verify_packet(dto, compiled)), {service})
        unchanged = cf_records.read_records(compiled['compiled_cf'], {key, 'versions'})
        self.assertEqual(unchanged[key], original_stream)
        self.assertEqual(repository_cache.versions(unchanged['versions'])[key],
                         repository_cache.versions(case.image['versions'])[key])

        edited = rights.read_bytes().replace(b'<setForAttributesByDefault>true', b'<setForAttributesByDefault>false')
        rights.write_bytes(edited)
        expected = NEW.replace(f'WebService.{SERVICE}.', f'WebService.{service_name}.')

        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        self.assertEqual(set(packet), {service, role})
        self.assert_native_operations(packet[service][1], service, service_name, operation, alternate)
        self.assertEqual(role_rights_native.file_references(packet[role][2][key]), {operation})
        self.assertIn(expected.encode(), addressed['target_files'][RIGHTS])
        self.assertIn(b'<setForAttributesByDefault>false', addressed['target_files'][RIGHTS])
        self.assertEqual(rights.read_bytes(), edited)

        reassigned = OTHER.replace(f'WebService.{SERVICE}.', f'WebService.{service_name}.')
        rights.write_bytes(edited.replace(OLD.encode(), reassigned.encode()))
        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        self.assertEqual(role_rights_native.file_references(packet[role][2][key]), {alternate})
        self.assertIn(reassigned.encode(), addressed['target_files'][RIGHTS])
        rights.write_bytes(edited)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertEqual(set(packet), {service, role})
        self.assertEqual(set(compiled['projected_reference_files']), {RIGHTS})
        self.assertEqual(role_rights_native.file_references(packet[role][2][key]), {operation})
        self.assertNotEqual(packet[role][2][key], original_stream)
        image = cf_records.read_records(compiled['compiled_cf'], {service+'.0'})
        self.assertEqual(image[service+'.0'], original_module)
        model.model.advance(dto, compiled)
        self.assertIn(expected.encode(), rights.read_bytes())
        self.assertIn(b'<setForAttributesByDefault>false', rights.read_bytes())
