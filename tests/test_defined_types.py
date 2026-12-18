"""Verify addressed DefinedType packages and native TypeId dependencies."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock
from uuid import uuid4
from xml.etree import ElementTree as E
import zlib

import test_agent_mcp as protocol
import test_object_resources as fixtures
from test_partial_structure_preparation import packet_objects
from test_repository_xml_view import ReadRepository
from test_web_services import register
from crs_tools.changes import metadata_type_references
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


Q = '{' + xml_namespaces.MD + '}'
CORE = '{' + xml_namespaces.CORE + '}'
XSD = 'http://www.w3.org/2001/XMLSchema'
XSI = 'http://www.w3.org/2001/XMLSchema-instance'
TYPE_NAME = 'AddressedCodeType'
TYPE_ALIAS = 'cfg:DefinedType.' + TYPE_NAME


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DefinedTypePreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def with_typed_attribute(self, source, field_id):
        seed = Path(__file__).with_name('fixtures') / 'compiled_attribute_types.json'
        payload = json.loads(seed.read_text(encoding='utf-8'))['zlib']
        example = json.loads(zlib.decompress(base64.b64decode(payload)))['stages']['before']['owner_xml']
        attribute = re.search(r'<Attribute\b.*?</Attribute>', example, re.S)[0]
        attribute = re.sub(r'<Type>.*?</Type>', f'<Type><v8:TypeSet>{TYPE_ALIAS}</v8:TypeSet></Type>',
                           attribute, flags=re.S)
        element = E.fromstring(attribute.replace('<Attribute ',
            f'<Attribute xmlns="{xml_namespaces.MD}" xmlns:v8="{xml_namespaces.CORE}" xmlns:xsi="{XSI}" ', 1))
        element.set('uuid', field_id)
        element.set('xmlns:xs', XSD)
        element.set('xmlns:cfg', metadata_type_references.CONFIG_NAMESPACE)
        element.find(Q + 'Properties/' + Q + 'Name').text = 'CodeValue'
        tree, scopes = xml_namespaces.parse(source)
        tree[0].find(Q + 'ChildObjects').insert(0, element)
        return xml_namespaces.render(tree, source, scopes).encode()

    def type_xml(self, owner, type_id, value_id, length):
        return (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
                f' xmlns:v8="{xml_namespaces.CORE}" xmlns:xs="{XSD}" version="2.21"><DefinedType uuid="{owner}">'
                f'<InternalInfo><xr:GeneratedType name="DefinedType.{TYPE_NAME}" category="DefinedType">'
                f'<xr:TypeId>{type_id}</xr:TypeId><xr:ValueId>{value_id}</xr:ValueId></xr:GeneratedType></InternalInfo>'
                f'<Properties><Name>{TYPE_NAME}</Name><Synonym/><Comment/><Type><v8:Type>xs:string</v8:Type>'
                f'<v8:StringQualifiers><v8:Length>{length}</v8:Length><v8:AllowedLength>Variable</v8:AllowedLength>'
                '</v8:StringQualifiers></Type></Properties></DefinedType></MetaDataObject>').encode()

    def assert_scoped_catalog(self, catalog, defined_type, field):
        life = self.life
        server = ReadRepository(life.case.objects, life.model.image)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            with protocol.repository_socket('http', dict.fromkeys(methods, server.reply)) as (url, _):
                configuration = protocol.connection_config(Path(temporary), url)
                profile = json.loads(configuration.read_text(encoding='utf-8'))
                profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
                configuration.write_text(json.dumps(profile), encoding='utf-8')
                runner = protocol.mcp.CLIRunner(configuration, temporary)
                result = runner(dict(schema=1, action='objects.read', profile='lab',
                    params=dict(object_id=catalog, format='xml', declaration_only=True)))
        self.assertTrue(result['ok'], result)
        representation = result['result']['representation']
        self.assertEqual(representation['status'], 'available', representation)
        definition, = representation['files']
        tree, scopes = xml_namespaces.parse(definition['text'])
        attribute = next(node for node in tree.iter(Q + 'Attribute') if node.get('uuid') == field)
        type_set = attribute.find(Q + 'Properties/' + Q + 'Type/' + CORE + 'TypeSet')
        self.assertIsNotNone(type_set)
        self.assertEqual(metadata_type_references.declared_type(type_set, scopes), TYPE_ALIAS)
        self.assertIn((server.version, defined_type, []), server.snapshots)
        self.assertFalse(any(streams for _, _, streams in server.snapshots))

    def assert_rejects_another_compiler_diagnostic(self, owner):
        run = subprocess.run
        emitted = []

        def extra_diagnostic(args, *pos, **kwargs):
            output = run(args, *pos, **kwargs)
            if (args[1:2] == ['mssql-dump-config'] and not output.returncode and '--object' in args
                    and args[args.index('--object') + 1] == 'DefinedType.' + TYPE_NAME):
                report = json.loads(output.stdout.decode('utf-8-sig'))
                assets = report['tables'][0]['source_assets']
                code = 'source_asset.unknown'
                assets['reasons'][code] = 1
                assets['affected_assets'].append(dict(source_row_id=owner, code=code,
                                                      classification='source_asset_candidate_missing'))
                output.stdout = json.dumps(report).encode()
                emitted.append(True)
            return output

        with mock.patch.object(subprocess, 'run', side_effect=extra_diagnostic):
            with self.assertRaisesRegex(ValueError, 'cannot render the complete scoped metadata declaration'):
                self.life.prepare()
        self.assertTrue(emitted)

    def test_create_edit_read_and_delete_with_linked_catalog_attribute(self):
        life = self.life
        catalog = life.oid
        context = self.fixture.source_resource(catalog, set())
        catalog_path = context.data['objects'][catalog]['definition']['path']
        original = (context.frozen / catalog_path).read_text(encoding='utf-8-sig')
        owner, type_id, value_id, field = (str(uuid4()) for _ in range(4))
        relative = f'DefinedTypes/{TYPE_NAME}.xml'

        configuration = life.root_source()
        root = life.oid
        register(configuration, 'DefinedType', TYPE_NAME)
        for path, data in ((relative, self.type_xml(owner, type_id, value_id, 120)),
                           (catalog_path, self.with_typed_attribute(original, field))):
            output = life.working / path
            output.parent.mkdir(exist_ok=True)
            output.write_bytes(data)
        self.assert_rejects_another_compiler_diagnostic(owner)
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, owner, catalog})
        self.assertIn(owner, native.metadata_relations(sent[catalog][0][0][14]))
        self.assertIn(type_id.encode(), sent[catalog][1])
        life.promote_locally(created)
        catalog_body = life.model.image[catalog]
        self.assert_scoped_catalog(catalog, owner, field)

        self.fixture.select(owner)
        definition = life.working / relative
        definition.parent.mkdir()
        definition.write_bytes(self.type_xml(owner, type_id, value_id, 180))
        sent = packet_objects(updated := life.prepare())
        self.assertEqual(set(sent), {owner})
        for identity in (owner, type_id, value_id):
            self.assertIn(identity.encode(), sent[owner][1])
        life.promote_locally(updated)
        self.assertEqual(life.model.image[catalog], catalog_body)

        configuration = life.root_source()
        text = configuration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        children.remove(next(node for node in children.findall(Q + 'DefinedType') if node.text == TYPE_NAME))
        configuration.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'graph references deleted metadata'):
            life.prepare()
        catalog_file = life.working / catalog_path
        catalog_file.parent.mkdir(exist_ok=True)
        catalog_file.write_text(original, encoding='utf-8')
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [owner])
        self.assertEqual(set(sent), {root, catalog})
        self.assertNotIn(type_id.encode(), sent[catalog][1])
