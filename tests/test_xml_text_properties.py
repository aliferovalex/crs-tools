"""Text-only part of PR #10 shared by final and historical CF projections."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from crs_tools.formats import native_metadata as n
from crs_tools.metadata import native_tabular
from crs_tools.workspace import complete_delta as delta, historical_xml
from test_historical_xml import OWNER, FIELD, SECTION, RECORD, document, declaration


def source():
    body, = n.Parser(document().decode('utf-8-sig')).documents()
    body[1], = n.Parser('{3,{1,0,'+OWNER+'},"Example",{2,"ru","Old","en","Title"},"",0,0,'+n.ZERO+',0}').documents()
    native_tabular.common(body[3][2])[2] = n.atom('Rows', True)
    return body


def xml():
    raw = declaration().decode('utf-8-sig')
    raw = raw.replace('Example</Name>', 'Example</Name><Synonym>'
        '<v8:item><v8:lang>ru</v8:lang><v8:content>Old</v8:content></v8:item>'
        '<v8:item><v8:lang>en</v8:lang><v8:content>Title</v8:content></v8:item></Synonym><Comment/>')
    raw = raw.replace('"><ChildObjects>', '"><Properties><Name>Rows</Name></Properties><ChildObjects>')
    return raw.encode('utf-8-sig')


def field(body):
    return body[3][2][2][2][0][1][1][1]


class TextProperties(TestCase):
    def setUp(self):
        self.body = source()

    def project(self, original=None):
        return historical_xml.declaration(n.text_bytes([source()]), n.text_bytes([self.body]),
                                          original or xml(), RECORD)

    def test_owner_and_attribute_text_in_one_record(self):
        self.body[1][3][4] = n.atom('New & more', True)
        self.body[1][4] = n.atom('Description', True)
        field(self.body)[3][2] = n.atom('After', True)
        expected = xml().replace(b'Title', b'New &amp; more').replace(
            b'<Comment/>', b'<Comment>Description</Comment>', 1).replace(b'Before', b'After')
        self.assertEqual(self.project(), expected)
        self.assertEqual(historical_xml.declaration(n.text_bytes([self.body]),
                         n.text_bytes([source()]), expected, RECORD), xml())

    def test_multiple_translations_are_bound_by_language_not_position(self):
        self.body[1][3][2] = n.atom('First', True)
        self.body[1][3][4] = n.atom('"Second" <value>', True)
        raw = xml()
        start = raw.index(b'<v8:item>')
        split = raw.index(b'<v8:item>', start+1)
        end = raw.index(b'</Synonym>')
        raw = raw[:start] + raw[split:end] + raw[start:split] + raw[end:]
        self.assertEqual(self.project(raw), raw.replace(b'Old', b'First').replace(
            b'Title', b'"Second" &lt;value&gt;'))

    def test_wrong_section_stale_translation_and_unexplained_byte_rejected(self):
        self.body[1][4] = n.atom('Edited', True)
        field(self.body)[4] = n.atom('New', True)
        for old in (xml().replace(SECTION.encode(), OWNER.encode()), xml().replace(b'Title', b'Stale'),
                    xml().replace(b'Flag', b'Other'), xml().replace(b'Rows', b'Other'),
                    xml().replace(b'>en<', b'>ru<')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.project(old)
        self.body[0] = n.atom(2)
        with self.assertRaises(ValueError):
            self.project()

    def test_unverified_language_change_does_not_apply_partial_text(self):
        for index, value in ((1,'en'), (1,'de'), (2,''), (0,'1')):
            self.body = source()
            self.body[1][4] = n.atom('Edited', True)
            self.body[1][3][index] = n.atom(value, index != 0)
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                self.project()

    def test_catalog_tabular_field_and_owner_use_no_converter(self):
        layout = native_tabular.layout('Catalog')

        def catalog(body):
            row = body[3][2]
            row[2][0] = n.atom(layout['attribute_collection_id'])
            return n.text_bytes([body[:3]+[n.atom(0), n.atom(0), [n.atom(layout['collection_id']), n.atom(1), row]]])

        self.body[1][3][2] = n.atom('Catalog title', True)
        field(self.body)[4] = n.atom('Column', True)
        raw = xml().replace(b'Document', b'Catalog')
        pair = raw, catalog(source()), catalog(self.body)
        record = dict(RECORD, kind='Catalog', path='Catalogs/Example.xml')
        result = delta.project_owner(record, {}, {OWNER}, {}, lambda *_:pair, Mock(),
                                     render=Mock(side_effect=AssertionError('unexpected conversion')))
        self.assertEqual(result[record['path']], raw.replace(b'Old', b'Catalog title').replace(
            b'Before</v8:content></v8:item></Synonym><Comment/>',
            b'Before</v8:content></v8:item></Synonym><Comment>Column</Comment>'))

    def test_header_field_and_mixed_stream_fallback(self):
        def header(body):
            row = body[3][2][2]
            row[0] = n.atom('45e46cbc-3e24-4165-8b7b-cc98a6f80211')
            row[2][0][0] = n.atom(5)
            return n.text_bytes([body[:3]+[body[3][:1]+[n.atom(0)], n.atom(0), row]])

        raw = xml()
        raw = (raw[:raw.index(b'<TabularSection')] + raw[raw.index(b'<Attribute '):]).replace(
            b'</ChildObjects></TabularSection>', b'')
        field(self.body)[3][2] = n.atom('Header', True)
        pair = raw, header(source()), header(self.body)
        self.assertEqual(historical_xml.declaration(pair[1], pair[2], raw, RECORD),
                         raw.replace(b'Before', b'Header'))
        key = OWNER+'.0'
        route = dict(owner_id=OWNER, codec='Module', path='module')
        def inputs(k, path):
            return pair if k == OWNER else (b'xml', b'old', b'new')
        self.assertIsNone(delta.project_owner(RECORD, dict(class_id='doc'), {OWNER,key}, {key:route},
                                              inputs, Mock(return_value=None)))

    def test_changed_registration_delegates_whole_body_to_rows(self):
        row = self.body[3][2][2]
        row.append(deepcopy(row[2]))
        row[1] = n.atom(2)
        self.body[1][4] = n.atom('Edited', True)
        for key in (FIELD, str(uuid4())):
            row[3][0][1][1][1][1][2] = n.atom(key)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.project()
        pair = xml(), n.text_bytes([source()]), n.text_bytes([self.body])
        render = Mock(return_value=b'complete')
        result = delta.project_owner(RECORD, {}, {OWNER}, {}, lambda *_:pair, Mock(), render=render)
        render.assert_called_once_with(pair[2])
        self.assertEqual(result, {RECORD['path']: b'complete'})
