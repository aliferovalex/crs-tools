"""Verify a shared document numerator and its retained links."""
import os
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

import test_object_resources as fixtures
from test_partial_structure_preparation import packet_objects
from test_settings_storage import set_property
from test_web_services import register
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


Q = '{' + xml_namespaces.MD + '}'
XR = '{' + xml_namespaces.READABLE + '}'
KIND = 'DocumentNumerator'
NAME = 'AddressedNumbering'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DocumentNumeratorPreparationTests(unittest.TestCase):
    def test_create_change_and_delete_a_shared_numerator(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        document, row = next((oid, rows[0]) for oid, rows in life.case.objects.items()
                             if native.val(rows[0][2]) == metadata_identifiers.class_id('Document'))
        context = fixture.source_resource(document, set())
        document_path = context.data['objects'][document]['definition']['path']
        original = (context.frozen / document_path).read_text(encoding='utf-8-sig')
        body = E.fromstring(original)[0]
        properties = body.find(Q + 'Properties')
        fields = ('NumberType', 'NumberLength', 'NumberAllowedLength', 'NumberPeriodicity', 'CheckUnique')
        numerator, path = fixture.add_object(KIND, NAME, [(field, properties.findtext(Q + field)) for field in fields])
        root = life.oid
        numerator_path = path.relative_to(life.working)

        # Duplicate the fixture document with fresh identities and no owned children.
        self.assertFalse(len(body.find(Q + 'ChildObjects')))
        another_name = 'AddressedSecondDocument'
        another_document = str(uuid4())
        cloned = original.replace(native.val(row[9]), another_name).replace(document, another_document)
        for generated in body.iter(XR + 'GeneratedType'):
            for label in ('TypeId', 'ValueId'):
                cloned = cloned.replace(generated.findtext(XR + label), str(uuid4()))
        another_path = f'Documents/{another_name}.xml'
        register(life.working / 'Configuration.xml', 'Document', another_name)
        for name, text in ((document_path, original), (another_path, cloned)):
            path = life.working / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding='utf-8')
            set_property(path, 'Numerator', KIND + '.' + NAME)
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, document, another_document, numerator})
        for oid in (document, another_document):
            self.assertIn(numerator, native.metadata_relations(sent[oid][0][0][14]))
            self.assertIn(numerator.encode(), sent[oid][1])
        life.promote_locally(created)
        retained = {oid: life.model.image[oid] for oid in (document, another_document)}

        fixture.source_resource(numerator, set())
        path = life.working / numerator_path
        set_property(path, 'CheckUnique', 'false')
        self.assertEqual(set(packet_objects(updated := life.prepare())), {numerator})
        life.promote_locally(updated)
        self.assertEqual({oid: life.model.image[oid] for oid in retained}, retained)
        source = fixture.source_resource(numerator, set())
        self.assertEqual(E.fromstring((source.frozen / numerator_path).read_bytes())[0]
                         .findtext(Q + 'Properties/' + Q + 'CheckUnique'), 'false')

        configuration = life.root_source()
        text = configuration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        children.remove(next(node for node in children.findall(Q + KIND) if node.text == NAME))
        configuration.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        path = life.working / document_path
        path.parent.mkdir(exist_ok=True)
        path.write_text(original, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'graph references deleted metadata'):
            life.prepare()
        (life.working / another_path).write_text(cloned, encoding='utf-8')
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [numerator])
        self.assertEqual(set(sent), {root, document, another_document})
        for oid in (document, another_document):
            self.assertNotIn(numerator, native.metadata_relations(sent[oid][0][0][14]))
