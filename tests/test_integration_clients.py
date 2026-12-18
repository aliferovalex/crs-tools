"""Verify native packets for integration services, WebSocket clients and bots."""
import os
import unittest
from uuid import UUID, uuid4

import test_configuration_commit as complete_fixtures
import test_object_resources as fixtures
from test_common_commands import remove_registrations
from test_partial_structure_preparation import packet_objects
from test_repository_cache import snapshot
from test_settings_storage import set_property
from test_web_services import register
from test_ws_reference import write
from crs_tools.metadata import metadata_structure
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


MODULE = 'Ext/Module.bsl'
SPECS = (('WebSocketClient', 'AddressedSocket', '.0'),
         ('IntegrationService', 'AddressedChannels', '.0'),
         ('Bot', 'AddressedBot', '.1'))
MODULE_BSL = (
    b'// Test fixture for integration modules\n'
    b'Procedure ReceiveMessage(Data) Export\n    Message("Before");\nEndProcedure\n'
)


def manager(name, type_id, value_id):
    return (f'<InternalInfo><xr:GeneratedType name="{name}" category="Manager">'
            f'<xr:TypeId>{type_id}</xr:TypeId><xr:ValueId>{value_id}</xr:ValueId></xr:GeneratedType></InternalInfo>')


def channel(name, identities, external, direction):
    oid, type_id, value_id = identities
    handler = 'ReceiveMessage' if direction == 'Receive' else ''
    generated = manager(f'IntegrationServiceChannelManager.AddressedChannels.{name}', type_id, value_id)
    return (f'<IntegrationServiceChannel uuid="{oid}">{generated}<Properties><Name>{name}</Name><Synonym/><Comment/>'
            f'<ExternalIntegrationServiceChannelName>{external}</ExternalIntegrationServiceChannelName>'
            f'<ReceiveMessageProcessing>{handler}</ReceiveMessageProcessing><MessageDirection>{direction}</MessageDirection>'
            '<Transactioned>false</Transactioned></Properties></IntegrationServiceChannel>')


def declaration(kind, name, oid, properties, *, internal='', children=''):
    return (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
            ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xs="http://www.w3.org/2001/XMLSchema"'
            ' xmlns:v8="http://v8.1c.ru/8.1/data/core" version="2.21">'
            f'<{kind} uuid="{oid}">{internal}<Properties><Name>{name}</Name><Synonym/><Comment/>{properties}</Properties>'
            f'{children}</{kind}></MetaDataObject>').encode('utf-8')


def channels_xml(name, oid, service_ids, children):
    return declaration('IntegrationService', name, oid,
        '<ExternalIntegrationServiceAddress>https://example.invalid/integration</ExternalIntegrationServiceAddress>',
        internal=manager(f'IntegrationServiceManager.{name}', *service_ids), children=f'<ChildObjects>{children}</ChildObjects>')


def write_integrations(directory, service_ids, source_channels):
    objects = {}
    for kind, name, suffix in SPECS:
        oid = str(uuid4())
        path = f'{metadata_structure.folder(kind)}/{name}.xml'
        if kind == 'WebSocketClient':
            raw = declaration(kind, name, oid,
                '<Predefined>true</Predefined><AutoConnect>false</AutoConnect><ServerURL>wss://example.invalid/socket</ServerURL>'
                '<User/><Password/><Headers xsi:type="xr:ValueList"><xr:Item><xr:Presentation/><xr:CheckState>0</xr:CheckState>'
                '<xr:Value xsi:type="v8:KeyAndValue"><v8:Key xsi:type="xs:string">X-Fixture</v8:Key>'
                '<v8:Value xsi:type="xs:string">integration-test</v8:Value></xr:Value></xr:Item></Headers>'
                '<UseOSProxy>false</UseOSProxy><UseOSAuthentication>false</UseOSAuthentication><Timeout>5</Timeout>')
            changed = 'Timeout', '15'
        elif kind == 'IntegrationService':
            raw = channels_xml(name, oid, service_ids, source_channels)
            changed = None
        else:
            raw = declaration(kind, name, oid, '<Predefined>false</Predefined><Picture/>')
            changed = 'Predefined', 'true'
        write(directory, path, raw)
        write(directory, path[:-4] + '/' + MODULE, MODULE_BSL)
        register(directory / 'Configuration.xml', kind, name)
        objects[kind] = (name, oid, path, oid + suffix, changed)
    return objects


class IntegrationChannelComparisonTests(unittest.TestCase):
    def test_only_confirmed_scalar_order_is_equivalent(self):
        identities = tuple(str(uuid4()) for _ in range(3))
        receive = channel('Incoming', identities, 'external.input', 'Receive')
        send = channel('Outgoing', tuple(str(uuid4()) for _ in range(3)), 'external.output', 'Send')
        oid, *service_ids = (str(uuid4()) for _ in range(3))
        source = channels_xml('AddressedChannels', oid, service_ids, receive + send)
        reordered = source.replace(
            b'<ReceiveMessageProcessing>ReceiveMessage</ReceiveMessageProcessing><MessageDirection>Receive</MessageDirection>',
            b'<MessageDirection>Receive</MessageDirection><ReceiveMessageProcessing>ReceiveMessage</ReceiveMessageProcessing>')
        path = 'IntegrationServices/AddressedChannels.xml'
        self.assertNotEqual(source, reordered)
        self.assertTrue(xml_compare.file_equal(path, source, reordered))
        for invalid in (reordered.replace(b'>ReceiveMessage<', b'>OtherHandler<'),
                        reordered.replace(b'>Receive<', b'>Send<'),
                        reordered.replace(identities[0].encode(), str(uuid4()).encode()),
                        channels_xml('AddressedChannels', oid, service_ids, send + receive)):
            self.assertFalse(xml_compare.file_equal(path, source, invalid))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class IntegrationClientPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def test_create_edit_and_delete_integrations_and_modules(self):
        life = self.life
        life.root_source()
        root = life.oid
        receive, send, added = [tuple(str(uuid4()) for _ in range(3)) for _ in range(3)]
        service_ids = tuple(str(uuid4()) for _ in range(2))
        source_channels = channel('Incoming', receive, 'external.input', 'Receive') + channel('Outgoing', send, 'external.output', 'Send')
        updated_channels = channel('Incoming', receive, 'external.updated', 'Receive') + channel('Alternate', added, 'external.alternate', 'Send')
        objects = write_integrations(life.working, service_ids, source_channels)

        sent = packet_objects(created := life.prepare())
        ids = {oid for _, oid, _, _, _ in objects.values()}
        self.assertEqual(set(sent), {root, *ids})
        for _, oid, _, key, _ in objects.values():
            self.assertEqual(set(sent[oid][2]), {key})
        service = objects['IntegrationService'][1]
        for value in (*service_ids, *receive, *send):
            self.assertIn(value.encode(), sent[service][1])
        life.promote_locally(created)

        for name, oid, path, key, changed in objects.values():
            self.fixture.source_resource(oid, set())
            original_module = life.model.image[key]
            life.calls.clear()
            if changed:
                set_property(life.working / path, *changed)
            else:
                write(life.working, path, channels_xml(name, oid, service_ids, updated_channels))
            sent = packet_objects(edited := life.prepare())
            self.assertEqual(set(sent), {oid})
            self.assertFalse(sent[oid][2])
            self.assertNotIn(key, {row['name'] for _, streams in life.calls for row in streams})
            if changed is None:
                for value in (*service_ids, *receive, *added):
                    self.assertIn(value.encode(), sent[oid][1])
                for value in send:
                    self.assertNotIn(value.encode(), sent[oid][1])
            life.promote_locally(edited)
            self.assertEqual(life.model.image[key], original_module)

            view = self.fixture.source_resource(oid, {key})
            source = (view.frozen / path).read_bytes()
            if changed:
                tag, value = changed
                self.assertIn(f'<{tag}>{value}</{tag}>'.encode(), source)
            else:
                for value in (b'external.updated', b'external.alternate'):
                    self.assertIn(value, source)
                self.assertNotIn(b'external.output', source)
            self.replace_module(oid, key, path, original_module)

        configuration = life.root_source()
        remove_registrations(configuration, *((kind, name) for kind, name, _ in SPECS))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(set(deleted['removed_ids']), ids)
        self.assertEqual(set(sent), {root})
        life.promote_locally(deleted)
        self.assertFalse({key for _, _, _, key, _ in objects.values()} & life.model.image.keys())

    def replace_module(self, oid, key, path, original_module):
        life = self.life
        docs = life.case.objects[oid]
        row = docs[0]
        versions = [UUID(native.val(row[index])).bytes_le + bytes(4) for index in (7, 8)]
        source = packet_builder.description(row, *versions)
        source.update(version_number=int(native.val(row[5])), self_version_number=int(native.val(row[6])))
        body = life.model.image[oid]
        stored = snapshot(oid, docs, body, {key: original_module})
        file = life.working / (path[:-4] + '/' + MODULE)
        bsl = file.read_text(encoding='utf-8-sig').replace('"Before"', '"After"')
        changed = module_commit.prepare(dict(object_id=oid, platform=life.request['platform'],
            repository=life.case.sources['repository'], repository_version=life.case.sources['repository_version'],
            snapshot=stored, source=source, module_path=MODULE, module_text=bsl,
            compiler=dict(backend='ibcmd', executable=life.request['executable'])))
        sent = packet_objects(changed)
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1], body)
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertNotEqual(sent[oid][2][key], original_module)
        life.promote_locally(changed)
        self.fixture.source_resource(oid, {key})
        self.assertIn(b'"After"', (life.working / (path[:-4] + '/' + MODULE)).read_bytes())


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CompleteIntegrationClientPreparationTests(unittest.TestCase):
    def test_create_integrations_with_modules_from_complete_xml(self):
        fixture = complete_fixtures.CompleteStandaloneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        service_ids = tuple(str(uuid4()) for _ in range(2))
        receive = tuple(str(uuid4()) for _ in range(3))
        objects = write_integrations(fixture.working, service_ids, channel('Incoming', receive, 'external.input', 'Receive'))
        dto, sent = fixture.prepare_and_advance(direct_cache=True)
        ids = {oid for _, oid, _, _, _ in objects.values()}
        self.assertEqual(set(dto['new_ids']), ids)
        self.assertEqual(set(sent), {fixture.root, *ids})
        for _, oid, _, key, _ in objects.values():
            self.assertEqual(set(sent[oid][2]), {key})
        for identity in (*service_ids, *receive):
            self.assertIn(identity.encode(), sent[objects['IntegrationService'][1]][1])
