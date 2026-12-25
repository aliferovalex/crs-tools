"""Check native-only changes and inline declarations at the XML publication boundary."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid
from xml.etree import ElementTree as ET

from crs_tools.changes import partial_delta_inventory as inventory
from crs_tools.exports import partial_delta_export as delta
from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import metadata_structure


def identity(oid, name):
    return '{3,{1,0,' + oid + '},"' + name + '"}'


def reader(text):
    return lambda oid: (None, text)


class RegisterFormatTests(unittest.TestCase):
    def setUp(self):
        self.oid = str(uuid.uuid4())
        self.root = str(uuid.uuid4())
        self.path = 'InformationRegisters/Log.xml'
        self.xml = (f'<MetaDataObject xmlns="{Q[1:-1]}"><InformationRegister uuid="{self.oid}">'
                    '<Properties><Name>Log</Name></Properties></InformationRegister></MetaDataObject>').encode()
        profile = metadata_structure.profile('InformationRegister')
        self.obj = dict(definition=dict(name='Log', kind='InformationRegister', path=self.path),
                        class_id=profile['class_id'], parent_id=self.root, entries=[self.oid], externals={})
        self.collection = next(c['native']['collection_id'] for c in profile['collections']
                               if c['xml_name'] == 'Resource')
        self.fields = [identity(str(uuid.uuid4()), name) for name in ('A', 'B')]
        self.left = self.body(7)
        self.right = self.body(8)

    def body(self, version, *, tail=None, owner='Log', count=2, collection=None, compact=False):
        if tail is None:
            tail = ',0,{1,' + native.ZERO + '}' if version == 8 else ''
        items = ','.join('{{' + str(version) + ',' + prop + ',0,1,1' + tail + '},0}' for prop in self.fields)
        raw = ('{1,' + identity(self.oid, owner) + ',1,{' + (collection or self.collection)
               + ',' + str(count) + ',' + items + '}}')
        docs = native.Parser(raw).documents()
        return (native.text_bytes if compact else native.native_body_bytes)(docs)

    def test_resource_and_attribute_upgrade_requires_exact_target(self):
        layout = next(c['native'] for c in metadata_structure.profile('InformationRegister')['collections']
                      if c['xml_name'] == 'Attribute')

        def combined(raw, version):
            body, = native.Parser(raw.decode('utf-8-sig')).documents()
            fields, = native.Parser(self.body(version, collection=layout['collection_id'],
                tail='' if version == 4 else ',0,{1,' + native.ZERO + '}').decode('utf-8-sig')).documents()
            body[2] = native.atom(5)
            body.extend([[], [], [], fields[3]])
            return native.native_body_bytes([body])

        left, right = combined(self.left, 4), combined(self.right, 5)
        project = inventory.equivalent_body
        for source in (combined(self.right, 4), combined(self.left, 5)):
            self.assertEqual(project(self.oid, self.obj, reader(source), reader(right)), right)
        self.assertEqual(project(self.oid, self.obj, reader(left), reader(right)), right)
        self.assertIsNone(project(self.oid, self.obj, reader(left), reader(right.replace(b'"A"', b'"C"'))))
        self.assertIsNone(project(self.oid, self.obj, reader(left), reader(combined(self.right, 4))))

    def test_exact_format_and_all_properties(self):
        def project(old, new):
            return inventory.equivalent_body(self.oid, self.obj, reader(old), reader(new))
        for compact in (True, False):
            new = self.body(8, compact=compact)
            self.assertEqual(project(self.body(7, compact=compact), new), new)
        for old, new in [(self.left, self.body(8, tail=',1,{1,' + native.ZERO + '}')),
                         (self.left, self.body(8, owner='Other')), (self.left, self.left),
                         (self.right, self.left), (self.left, self.right + b' '),
                         (self.body(7, count=3), self.body(8, count=3)),
                         (self.body(7, collection='0'), self.body(8, collection='0')),
                         (self.body(7, owner='Other'), self.body(8, owner='Other'))]:
            self.assertIsNone(project(old, new))
        self.obj['class_id'] = 'another'
        self.assertIsNone(project(self.left, self.right))

    def test_only_proven_record_may_have_unchanged_output(self):
        records = {self.oid: self.obj}
        data = dict(root_id=self.root, objects=records,
                    entries={self.oid: dict(status='supported', outputs=[self.path], owner_id=self.oid)},
                    files={self.path: dict(sha256=delta.digest(self.xml), owner_ids=[self.oid])})
        selection = {self.oid}
        factory = mock.MagicMock()
        seen = []

        def export(driver, folder, basis, state, read, versions, bodies, keys, **kwargs):
            seen.append(read(self.oid)[1])
            return {self.path: self.xml}

        def run(new):
            return delta.project(data, dict(objects=records, platform='8.3.27.1936'), records,
                                 reader(self.left), reader(new), selection, dict(ibcmd='test'), None,
                                 set(), set(), set(), compiler_factory=factory)

        with tempfile.TemporaryDirectory() as work, mock.patch.object(delta.ibcmd_runtime, 'require'), \
                mock.patch.object(delta, '_projection_groups', return_value=[(selection,) * 3]), \
                mock.patch.object(delta, 'export_fragment', side_effect=export):
            factory.return_value.__enter__.return_value.work = Path(work)
            self.assertEqual(run(self.right), {})
            self.assertEqual(seen, [self.right, self.right])
            with self.assertRaisesRegex(ValueError, 'no observable'):
                run(self.body(8, owner='Other'))
            data['files'][self.path]['sha256'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'does not reproduce'):
                run(self.right)


class InlineDeltaTests(unittest.TestCase):
    def test_addition_requires_a_new_native_identity_in_the_owner(self):
        oid, child, existing = [str(uuid.uuid4()) for _ in range(3)]
        data = dict(root_id='root', objects={oid: dict(parent_id='root', definition=dict(kind='Catalog',name='Items'))})

        def node(*children):
            fields = ''.join(f'<Attribute uuid="{key}"><Properties><Name>{name}</Name></Properties></Attribute>'
                             for key, name in children)
            return ET.fromstring(f'<Catalog xmlns="{Q[1:-1]}" uuid="{oid}"><Properties><Name>Items</Name>'
                                 f'</Properties><ChildObjects>{fields}</ChildObjects></Catalog>')

        original = (existing, 'Item')
        added = (child, 'Field')
        owner = identity(oid, 'Items')
        field = identity(*added)

        def check(new, *, old='', taken=False, before=None, other_owner=owner):
            left = reader(('{' + owner + old + '}').encode())
            right = reader(('{' + other_owner + new + '}').encode())
            return delta.inline_renames(data, oid, node(original) if before is None else before,
                                        node(original, added), old=left, new=right,
                                        records={oid, child} if taken else {oid})

        self.assertEqual(check(',' + field), {})
        for new, opts in [('', {}), (',' + field + ',' + field, {}), (',' + identity(child, 'Wrong'), {}),
                          (',' + field, dict(old=',' + field)), (',' + field, dict(taken=True)),
                          (',' + field, dict(other_owner=identity(str(uuid.uuid4()), 'Other'))),
                          (',' + field, dict(before=node((existing, 'Old')))),
                          (',' + field, dict(before=node(original, (str(uuid.uuid4()), 'Field'))))]:
            with self.assertRaises(ValueError):
                check(new, **opts)
