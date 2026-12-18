"""Verify whole WebService XML, XDTO references and addressed package contents."""
import os
from pathlib import Path
import unittest
from uuid import UUID, uuid4
from xml.etree import ElementTree as E

import test_configuration_commit as complete
import test_object_resources as resources
from test_partial_structure_preparation import packet_objects
from test_repository_cache import snapshot
from crs_tools.metadata import metadata_structure
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


Q = '{' + xml_namespaces.MD + '}'
PACKAGE = 'AddressedMessages'
SERVICE = 'AddressedPing'
NAMESPACE = 'urn:crs:addressed-messages'
SERVICE_PATH = f'WebServices/{SERVICE}.xml'
MODULE_PATH = SERVICE_PATH.removesuffix('.xml') + '/Ext/Module.bsl'
RENAMED_PACKAGE = 'Renamed' + PACKAGE
CORE_NAMESPACE = 'http://v8.1c.ru/8.1/data/core'


def register(configuration, kind, name):
    source = configuration.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(source)
    children = root[0].find(Q + 'ChildObjects')
    E.SubElement(children, Q + kind).text = name
    order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
    children[:] = sorted(children, key=lambda node: order.index(node.tag.removeprefix(Q)))
    configuration.write_text(xml_namespaces.render(root, source, scopes), encoding='utf-8')


def write_package(directory, name=PACKAGE, namespace=NAMESPACE):
    oid = str(uuid4())
    path = directory / 'XDTOPackages' / (name + '.xml')
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21"><XDTOPackage uuid="{oid}"><Properties>'
        f'<Name>{name}</Name><Synonym/><Comment/><Namespace>{namespace}</Namespace>'
        '</Properties></XDTOPackage></MetaDataObject>', encoding='utf-8')
    asset = path.with_suffix('') / 'Ext/Package.bin'
    asset.parent.mkdir(parents=True)
    asset.write_bytes((
        f'<package xmlns="http://v8.1c.ru/8.1/xdto" xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="{namespace}">'
        '<valueType name="TextValue" base="xs:string"/></package>').encode('utf-8-sig'))
    register(directory / 'Configuration.xml', 'XDTOPackage', name)
    return oid


def service_xml(oid, operation, parameter):
    return (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
            f' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:msg="{NAMESPACE}" version="2.21">'
            f'<WebService uuid="{oid}"><Properties><Name>{SERVICE}</Name><Synonym/><Comment/>'
            '<Namespace>urn:crs:addressed-ping</Namespace><XDTOPackages><xr:Item><xr:Presentation/>'
            f'<xr:CheckState>0</xr:CheckState><xr:Value xsi:type="xr:MDObjectRef">XDTOPackage.{PACKAGE}</xr:Value>'
            '</xr:Item></XDTOPackages><DescriptorFileName>addressed-ping.1cws</DescriptorFileName>'
            '<ReuseSessions>DontUse</ReuseSessions><SessionMaxAge>20</SessionMaxAge></Properties>'
            f'<ChildObjects><Operation uuid="{operation}"><Properties><Name>Ping</Name><Synonym/><Comment/>'
            '<XDTOReturningValueType>msg:TextValue</XDTOReturningValueType><Nillable>false</Nillable>'
            '<Transactioned>false</Transactioned><ProcedureName>Ping</ProcedureName><DataLockControlMode>Managed</DataLockControlMode>'
            f'</Properties><ChildObjects><Parameter uuid="{parameter}"><Properties><Name>Data</Name><Synonym/><Comment/>'
            '<XDTOValueType>msg:TextValue</XDTOValueType><Nillable>false</Nillable><TransferDirection>In</TransferDirection>'
            '</Properties></Parameter></ChildObjects></Operation></ChildObjects></WebService></MetaDataObject>').encode()


def write_service(directory):
    oid, operation, parameter = (str(uuid4()) for _ in range(3))
    path = directory / SERVICE_PATH
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(service_xml(oid, operation, parameter))
    module = directory / MODULE_PATH
    module.parent.mkdir(parents=True)
    module.write_bytes(
        b'// Test fixture for web service\n'
        b'Function Ping(Data) Export\n    Return Data;\nEndFunction\n')
    register(directory / 'Configuration.xml', 'WebService', SERVICE)
    return oid, operation, parameter


def rename_package(directory):
    source = directory / 'XDTOPackages' / (PACKAGE + '.xml')
    destination = source.with_name(RENAMED_PACKAGE + '.xml')
    destination.write_bytes(source.read_bytes().replace(PACKAGE.encode(), RENAMED_PACKAGE.encode()))
    source.unlink()
    source.with_suffix('').rename(destination.with_suffix(''))
    configuration = directory / 'Configuration.xml'
    original = configuration.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(original)
    entries = root[0].findall(Q+'ChildObjects/'+Q+'XDTOPackage')
    next(entry for entry in entries if entry.text == PACKAGE).text = RENAMED_PACKAGE
    configuration.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')


def typed_package_item(type_name, value):
    return (f'<xr:Item><xr:Presentation/><xr:CheckState>0</xr:CheckState>'
            f'<xr:Value xsi:type="{type_name}">{value}</xr:Value></xr:Item>').encode()


def mixed_package_list(raw):
    raw = raw.replace(b'xmlns:msg=', f'xmlns:xs="{xml_qnames.XSD}" xmlns:msg='.encode())
    return raw.replace(b'<XDTOPackages>', b'<XDTOPackages>'+typed_package_item('xs:string', CORE_NAMESPACE))


def alias_package_types(raw):
    return (raw.replace(b'xmlns:xr=', b'xmlns:readable=').replace(b'xr:', b'readable:')
            .replace(b'xmlns:xs=', b'xmlns:schema=').replace(b'xs:string', b'schema:string'))


class WebServiceTypeComparisonTests(unittest.TestCase):
    def test_expanded_type_identity_ignores_only_the_prefix(self):
        source = service_xml(*(str(uuid4()) for _ in range(3)))
        alias = source.replace(b'msg:', b'alias:').replace(b'xmlns:msg=', b'xmlns:alias=')
        self.assertTrue(xml_compare.file_equal(SERVICE_PATH, source, alias))
        for altered in (
                alias.replace(NAMESPACE.encode(), b'urn:crs:other-messages'),
                alias.replace(b'alias:TextValue', b'alias:OtherType'),
                alias.replace(b'<TransferDirection>In', b'<TransferDirection>Out')):
            self.assertFalse(xml_compare.file_equal(SERVICE_PATH, source, altered))

    def test_compiler_input_keeps_xml_names_and_local_types(self):
        source = service_xml(*(str(uuid4()) for _ in range(3))).decode()
        source = source.replace('xmlns:msg=', 'xmlns:ns0=').replace('msg:TextValue', 'ns0:TextValue')
        staged = xml_qnames.webservice_source(source)
        node_declaration = f' xmlns:ns0="{NAMESPACE}"'
        self.assertEqual(staged.count(node_declaration), 3)
        self.assertEqual(staged.replace(node_declaration, '', 3), source.replace(node_declaration, '', 1))
        self.assertEqual(xml_compare.document(staged), xml_compare.document(source))
        self.assertEqual(xml_qnames.webservice_source(staged), staged)

    def test_interleaving_and_aliases_preserve_only_the_two_native_orders(self):
        source = mixed_package_list(service_xml(*(str(uuid4()) for _ in range(3))))
        previous = typed_package_item('xr:MDObjectRef', f'XDTOPackage.{PACKAGE}')
        other = typed_package_item('xr:MDObjectRef', 'XDTOPackage.AlternateMessages')
        namespace = typed_package_item('xs:string', CORE_NAMESPACE)
        additional = typed_package_item('xs:string', 'http://v8.1c.ru/8.1/data/enterprise/current-config')
        interleaved = source.replace(previous, previous+additional+other)
        same = interleaved.replace(namespace+previous+additional+other, previous+other+namespace+additional)
        self.assertTrue(xml_compare.file_equal(SERVICE_PATH, interleaved, alias_package_types(same)))
        for changed in (other+previous+namespace+additional, previous+other+additional+namespace):
            self.assertFalse(xml_compare.file_equal(SERVICE_PATH, interleaved,
                same.replace(previous+other+namespace+additional, changed)))
        bad = alias_package_types(same).replace(xml_qnames.XSD.encode(), b'urn:wrong-schema')
        self.assertFalse(xml_compare.file_equal(SERVICE_PATH, interleaved, bad))
        bad = same.replace(CORE_NAMESPACE.encode(), b'urn:other-namespace')
        self.assertFalse(xml_compare.file_equal(SERVICE_PATH, interleaved, bad))

    def test_alias_staging_keeps_other_bindings_and_source_semantics(self):
        source = alias_package_types(mixed_package_list(service_xml(*(str(uuid4()) for _ in range(3)))))
        source = source.replace(b'xmlns:msg=', b'xmlns:ns0=').replace(b'msg:TextValue', b'ns0:TextValue')
        for variant in (source,
                        source.replace(b'xmlns:readable=', b'xmlns:xs=').replace(b'readable:', b'xs:')
                        .replace(CORE_NAMESPACE.encode(), b'xs:core'),
                        source.replace(b'xmlns:xsi=', b'xmlns:xs=').replace(b'xsi:type=', b'xs:type=')):
            with self.subTest(xml=variant[:240]):
                staged = xml_qnames.webservice_source(variant.decode())
                self.assertIn('type="xr:MDObjectRef"', staged)
                self.assertIn('type="xs:string"', staged)
                self.assertTrue(xml_compare.file_equal(SERVICE_PATH, variant, staged.encode()))
                self.assertEqual(xml_qnames.webservice_source(staged), staged)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class WebServicePreparationTests(unittest.TestCase):
    def assert_service_body(self, sent, service, package, operation, parameter):
        rows, body, _ = sent[service]
        self.assertIn(package, native.metadata_relations(rows[0][14]))
        for value in (package, operation, parameter, NAMESPACE, 'TextValue'):
            self.assertIn(value.encode(), body)

    def test_addressed_create_edit_module_and_delete(self):
        fixture = resources.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        root = life.oid
        package = write_package(life.working)
        life.promote_locally(life.prepare())
        package_body = life.model.image[package]

        life.root_source()
        service, operation, parameter = write_service(life.working)
        definition = life.working / SERVICE_PATH
        submitted = definition.read_bytes()
        creation = life.prepare()
        sent = packet_objects(creation)
        self.assertEqual(set(sent), {root, service})
        self.assertEqual(set(sent[service][2]), {service + '.0'})
        self.assert_service_body(sent, service, package, operation, parameter)
        self.assertEqual(definition.read_bytes(), submitted)
        life.promote_locally(creation)
        module_before = life.model.image[service + '.0']

        fixture.source_resource(service, set())
        definition = life.working / SERVICE_PATH
        edited = submitted.replace(b'<TransferDirection>In</TransferDirection>', b'<TransferDirection>InOut</TransferDirection>')
        definition.write_bytes(edited)
        update = life.prepare()
        sent = packet_objects(update)
        self.assertEqual(set(sent), {service})
        self.assertFalse(sent[service][2])
        self.assert_service_body(sent, service, package, operation, parameter)
        life.promote_locally(update)
        self.assertEqual(life.model.image[service + '.0'], module_before)
        fixture.source_resource(service, {service + '.0'})
        definition = life.working / SERVICE_PATH
        self.assertIn(b'<TransferDirection>InOut</TransferDirection>', definition.read_bytes())
        module = life.working / MODULE_PATH
        original = module.read_text(encoding='utf-8-sig')
        updated = original.replace('Return Data;', 'Return "Ping: " + Data;')
        self.assertNotEqual(updated, original)
        docs = life.case.objects[service]
        metadata = docs[0]
        versions = [UUID(native.val(metadata[index])).bytes_le + bytes(4) for index in (7, 8)]
        source = packet_builder.description(metadata, *versions)
        source.update(version_number=int(native.val(metadata[5])), self_version_number=int(native.val(metadata[6])))
        stored = snapshot(service, docs, life.model.image[service], {service + '.0': module_before})
        update = module_commit.prepare(dict(object_id=service, platform=life.request['platform'],
            repository=life.case.sources['repository'], repository_version=life.case.sources['repository_version'],
            snapshot=stored, source=source, module_path='Ext/Module.bsl', module_text=updated,
            compiler=dict(backend='ibcmd', executable=life.request['executable'])))
        sent = packet_objects(update)
        self.assertEqual(set(sent), {service})
        self.assertEqual(sent[service][1], life.model.image[service])
        self.assertEqual(set(sent[service][2]), {service + '.0'})
        life.promote_locally(update)

        configuration = life.root_source()
        source = configuration.read_text(encoding='utf-8-sig')
        xml, scopes = xml_namespaces.parse(source)
        children = xml[0].find(Q + 'ChildObjects')
        children.remove(next(node for node in children.findall(Q + 'WebService') if node.text == SERVICE))
        configuration.write_text(xml_namespaces.render(xml, source, scopes), encoding='utf-8')
        deletion = life.prepare()
        self.assertEqual(deletion['removed_ids'], [service])
        self.assertEqual(set(packet_objects(deletion)), {root})
        life.promote_locally(deletion)
        self.assertEqual(life.model.image[package], package_body)
        self.assertNotIn(service + '.0', life.model.image)

    def test_complete_xml_adds_service_and_package_in_one_packet(self):
        fixture = complete.CompleteStandaloneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        package = write_package(fixture.working)
        service, operation, parameter = write_service(fixture.working)
        definition = fixture.working / SERVICE_PATH
        original = definition.read_bytes()
        dto, sent = fixture.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(dto['new_ids']), {service, package})
        self.assertEqual(set(sent), {fixture.root, package, service})
        self.assertEqual(set(sent[service][2]), {service + '.0'})
        self.assertEqual(set(sent[package][2]), {package + '.0'})
        self.assert_service_body(sent, service, package, operation, parameter)
        self.assertEqual(definition.read_bytes(), original)

    def test_mixed_aliases_compile_in_complete_partial_and_addressed_preparation(self):
        from test_partial_rename import PartialRenameTests

        with self.subTest(route='complete'):
            fixture = complete.CompleteStandaloneTests()
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
            package = write_package(fixture.working)
            service, operation, parameter = write_service(fixture.working)
            definition = fixture.working/SERVICE_PATH
            submitted = alias_package_types(mixed_package_list(definition.read_bytes()))
            definition.write_bytes(submitted)
            _, sent = fixture.prepare_and_advance(direct_cache=True)
            self.assert_service_body(sent, service, package, operation, parameter)
            self.assertIn(CORE_NAMESPACE.encode(), sent[service][1])
            self.assertEqual(definition.read_bytes(), submitted)

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        package = write_package(case.working)
        service, operation, parameter = write_service(case.working)
        model.model.advance(*model.model.prepare())
        model.materialize([service])
        definition = case.working/SERVICE_PATH
        submitted = alias_package_types(mixed_package_list(definition.read_bytes()))
        submitted = submitted.replace(b'>In</TransferDirection>', b'>InOut</TransferDirection>')
        definition.write_bytes(submitted)
        with self.subTest(route='addressed'):
            dto = model.model.prepare_addressed(service, [definition], set())
            sent = packet_objects(dto)
            self.assertEqual(set(sent), {service})
            self.assert_service_body(sent, service, package, operation, parameter)
            self.assertIn(CORE_NAMESPACE.encode(), sent[service][1])
            self.assertFalse(sent[service][2])
            self.assertEqual(definition.read_bytes(), submitted)
        with self.subTest(route='partial'):
            dto, compiled = model.model.prepare()
            sent = model.model.verify_packet(dto, compiled)
            self.assertEqual(set(sent), {service})
            self.assert_service_body(sent, service, package, operation, parameter)
            self.assertIn(CORE_NAMESPACE.encode(), sent[service][1])
            self.assertFalse(sent[service][2])

    def assert_retained_reference(self, xml):
        props = E.fromstring(xml)[0].find(Q+'Properties')
        xr = '{'+xml_namespaces.READABLE+'}'
        self.assertEqual(props.findtext(Q+'XDTOPackages/'+xr+'Item/'+xr+'Value'),
                         f'XDTOPackage.{RENAMED_PACKAGE}')
        self.assertIn(b':TextValue', xml)
        self.assertIn(NAMESPACE.encode(), xml)

    def complete_package_rename(self, *, change_service, change_root=False):
        fixture = complete.CompleteStandaloneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        package = write_package(fixture.working)
        service, operation, parameter = write_service(fixture.working)
        fixture.prepare_and_advance(direct_cache=True)
        baseline = {key: fixture.image[key] for key in (service, service+'.0', package+'.0')}
        rename_package(fixture.working)
        if change_root:
            from test_settings_storage import set_property

            set_property(fixture.working/'Configuration.xml', 'Vendor', 'Independent XDTO rename edit')
        definition = fixture.working / SERVICE_PATH
        if change_service:
            definition.write_bytes(definition.read_bytes().replace(b'>In</TransferDirection>', b'>InOut</TransferDirection>'))
        dto, packet = fixture.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['projected_reference_files'], [SERVICE_PATH])
        expected = {package}
        if change_service:
            expected.add(service)
        if change_root:
            expected.add(fixture.root)
        self.assertEqual(set(packet), expected)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assert_retained_reference(definition.read_bytes())
        self.assert_retained_reference((Path(fixture.basis['baseline_directory'])/SERVICE_PATH).read_bytes())
        self.assertEqual(fixture.image[package+'.0'], baseline[package+'.0'])
        self.assertEqual(fixture.image[service+'.0'], baseline[service+'.0'])
        self.assertFalse(packet[package][2])
        if change_service:
            self.assert_service_body(packet, service, package, operation, parameter)
            self.assertNotEqual(fixture.image[service], baseline[service])
            self.assertIn(b'>InOut</TransferDirection>', definition.read_bytes())
        else:
            self.assertEqual(fixture.image[service], baseline[service])

    def test_complete_package_rename_keeps_service_streams(self):
        self.complete_package_rename(change_service=False)

    def test_complete_package_rename_keeps_independent_service_edit(self):
        self.complete_package_rename(change_service=True)

    def test_complete_package_rename_keeps_independent_root_edit(self):
        self.complete_package_rename(change_service=False, change_root=True)

    def test_partial_and_addressed_package_rename_keeps_selected_reference(self):
        from test_partial_rename import PartialRenameTests
        from crs_tools.changes import declaration_name_projection as projection

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        root = case.ids['Configuration']
        package = write_package(case.working)
        alternate_name, alternate_namespace = 'AlternateMessages', 'urn:crs:alternate-messages'
        alternate = write_package(case.working, alternate_name, alternate_namespace)
        service, operation, parameter = write_service(case.working)
        model.model.advance(*model.model.prepare())
        before = {key: case.image[key] for key in (service+'.0', package+'.0', alternate+'.0')}
        model.materialize([root, package, service])
        _, moved = model.rename(package, RENAMED_PACKAGE, materialize=False)
        configuration = case.working/'Configuration.xml'
        definition = case.working/SERVICE_PATH
        submitted = definition.read_bytes().replace(b'>In</TransferDirection>', b'>InOut</TransferDirection>')
        definition.write_bytes(submitted)
        selected = [configuration, moved, definition]

        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        self.assertEqual(set(packet), {package, service})
        self.assert_service_body(packet, service, package, operation, parameter)
        self.assert_retained_reference(addressed['target_files'][SERVICE_PATH])
        self.assertEqual(definition.read_bytes(), submitted)
        self.assertFalse(packet[service][2])

        explicit = submitted.replace(f'XDTOPackage.{PACKAGE}'.encode(), f'XDTOPackage.{alternate_name}'.encode())
        definition.write_bytes(explicit.replace(NAMESPACE.encode(), alternate_namespace.encode()))
        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        slots = projection.source_slots(packet[service][1], service, 'WebService')
        self.assertEqual(slots, {projection.XDTO_PACKAGES: {alternate}})
        self.assertIn(alternate_namespace.encode(), packet[service][1])
        definition.write_bytes(submitted)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertEqual(set(packet), {package, service})
        self.assertEqual(set(compiled['projected_reference_files']), {SERVICE_PATH})
        self.assert_service_body(packet, service, package, operation, parameter)
        model.model.advance(dto, compiled)
        self.assert_retained_reference(definition.read_bytes())
        self.assertEqual({key: case.image[key] for key in before}, before)
