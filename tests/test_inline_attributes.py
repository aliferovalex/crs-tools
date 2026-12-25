"""Synthetic Designer declarations, native records and hierarchical inventory."""
from copy import deepcopy
from unittest import TestCase
from uuid import uuid4
from xml.etree import ElementTree as ET

from crs_tools.formats import native_metadata as n
from crs_tools.formats.xml_qnames import MD, XSD, XSI
from crs_tools.metadata import native_tabular
from crs_tools.workspace import complete_delta as delta, historical_xml
from test_complete_history import dump
from test_historical_xml import OWNER, FIELD, SECTION, RECORD, document, declaration


def source():
    body, = n.Parser(document().decode('utf-8-sig')).documents()
    body[1], = n.Parser('{3,{1,0,'+OWNER+'},"Example",{2,"ru","Old","en","Title"},"",0,0,'+n.ZERO+',0}').documents()
    native_tabular.common(body[3][2])[2] = n.atom('Rows',True)
    return body


def xml():
    raw = declaration().decode('utf-8-sig')
    raw = raw.replace('<MetaDataObject ',f'<MetaDataObject xmlns:xsi="{XSI[1:-1]}" xmlns:xs="{XSD}" ')
    raw = raw.replace('Example</Name>', 'Example</Name><Synonym>'
        '<v8:item><v8:lang>ru</v8:lang><v8:content>Old</v8:content></v8:item>'
        '<v8:item><v8:lang>en</v8:lang><v8:content>Title</v8:content></v8:item></Synonym><Comment/>')
    raw = raw.replace('"><ChildObjects>', '"><Properties><Name>Rows</Name></Properties><ChildObjects>')
    return raw.replace('<Attribute ', '\r\n\t\t\t\t\t<Attribute ').replace(
        '</Attribute>', '</Attribute>\r\n').encode('utf-8-sig')


def inventory(extra=None, version='a'):
    rows = {SECTION:'TabularSection.Rows', FIELD:'TabularSection.Rows.Attribute.Flag', **(extra or {})}
    raw = dump((OWNER,version)).decode('utf-8-sig').replace('Document.'+OWNER,'Document.Example')
    return (raw[:raw.index('\t\t\t')] + ''.join(
        f'\t\t\t<Metadata name="Document.Example.{name}" id="{key}"/>\r\n' for key,name in sorted(rows.items())
    ) + raw[raw.index('\t\t</Metadata>'):]).encode('utf-8-sig')


def add(body, key, name, pattern='{"B"}'):
    row = body[3][2][2]
    field = deepcopy(row[2])
    props = field[0][1][1]
    props[1][1][2] = n.atom(key)
    props[1][2] = n.atom(name,True)
    props[1][4] = n.atom('A & B',True)
    props[2], = n.Parser('{"Pattern",'+pattern+'}').documents()
    row.append(field)
    row[1] = n.atom(len(row)-2)
    return field


class AddedFields(TestCase):
    def setUp(self):
        self.body = source()
        self.blocks = delta.blocks(inventory())
        self.registrations = {}

    def project(self, raw=None):
        return historical_xml.declaration(n.text_bytes([source()]), n.text_bytes([self.body]),
            raw or xml(), RECORD, inventory=self.blocks, registrations=self.registrations)

    def test_owner_and_attribute_text_in_one_record(self):
        self.body[1][3][4] = n.atom('New & more',True)
        self.body[1][4] = n.atom('Description',True)
        self.body[3][2][2][2][0][1][1][1][3][2] = n.atom('After',True)
        self.assertEqual(self.project(),xml().replace(b'Title',b'New &amp; more')
                         .replace(b'<Comment/>',b'<Comment>Description</Comment>',1)
                         .replace(b'Before',b'After'))
        self.assertEqual(self.registrations,{})

    def test_append_order_and_inventory_are_independent(self):
        ids = sorted([str(uuid4()) for _ in range(3)],reverse=True)
        for key,name,pattern in zip(ids,['Enabled','Amount','Moment'],['{"B"}','{"N",12,2,0}','{"D"}']):
            add(self.body,key,name,pattern)
        self.body[1][4] = n.atom('Changed',True)
        raw = self.project()
        self.assertEqual([a.get('uuid') for a in ET.fromstring(raw).iter(MD+'Attribute')],[FIELD,*ids])
        self.assertIn(b'<Comment>Changed</Comment>',raw)
        self.assertEqual(raw.count(b'<Comment>A &amp; B</Comment>'),3)
        self.assertIn(b'<v8:FractionDigits>2</v8:FractionDigits>',raw)
        self.assertEqual(self.project(),raw)
        target = (self.blocks[0],self.registrations,*self.blocks[2:])
        actual = delta.merge_dump(self.blocks,target,{OWNER:'b'*40})
        extra = {key:'TabularSection.Rows.Attribute.'+name for key,name in zip(ids,['Enabled','Amount','Moment'])}
        self.assertEqual(actual,inventory(extra,'b'))

    def test_ambiguous_or_unproven_records_leave_no_registrations(self):
        for key,name,pattern in [(FIELD,'Other','{"B"}'),(str(uuid4()),'flag','{"B"}'),
                                 (str(uuid4()),'Unknown','{"N",12,2,1}')]:
            self.body = source()
            add(self.body,key,name,pattern)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.project()
            self.assertFalse(self.registrations)

    def test_wrong_section_stale_translation_and_unexplained_byte_rejected(self):
        add(self.body,str(uuid4()),'Other')
        self.body[1][4] = n.atom('Edited',True)
        for old in (xml().replace(b'Rows',b'Table'),xml().replace(b'Title',b'Stale')):
            with self.assertRaises(ValueError):
                self.project(old)
        self.body[0] = n.atom(2)
        with self.assertRaises(ValueError):
            self.project()
        self.assertFalse(self.registrations)

    def test_header_field_and_mixed_stream_fallback(self):
        def header(body):
            row = body[3][2][2]
            row[0] = n.atom('45e46cbc-3e24-4165-8b7b-cc98a6f80211')
            for field in row[2:]:
                field[0][0] = n.atom(5)
            return n.text_bytes([body[:3]+[body[3][:1]+[n.atom(0)],n.atom(0),row]])
        before = header(source())
        key = str(uuid4())
        add(self.body,key,'More')
        after = header(self.body)
        raw = xml()
        raw = raw[:raw.index(b'<TabularSection')] + raw[raw.index(b'\r\n\t'):].replace(
            b'</ChildObjects></TabularSection>',b'')
        def inventory_for_header(extra=None):
            data = inventory(extra).replace(b'TabularSection.Rows.',b'')
            return b''.join(line for line in data.splitlines(True) if SECTION.encode() not in line)
        blocks = delta.blocks(inventory_for_header())
        groups = delta.DirectGroups()
        module = OWNER+'.0'
        route = dict(owner_id=OWNER,codec='Module',path='Ext/ObjectModule.bsl')
        def project(keys):
            return delta.project_owner(RECORD,{'class_id':'doc'},keys,{module:route},
                lambda k,p:(raw,before,after),lambda *args:None,inventory=blocks,groups=groups)
        self.assertIsNone(project([OWNER,module]))
        self.assertFalse(groups.registrations)
        self.assertIn(b'<FillValue xsi:nil="true"/>',project([OWNER])[RECORD['path']])
        self.assertEqual(groups.registrations,delta.blocks(inventory_for_header({key:'Attribute.More'}))[1])

    def test_catalog_tabular_field(self):
        layout = native_tabular.layout('Catalog')
        def catalog(body):
            row = body[3][2]
            row[2][0] = n.atom(layout['attribute_collection_id'])
            return n.text_bytes([body[:3]+[n.atom(0),n.atom(0),[n.atom(layout['collection_id']),n.atom(1),row]]])
        key = str(uuid4())
        add(self.body,key,'More')
        blocks = delta.blocks(inventory().replace(b'Document.',b'Catalog.'))
        raw = historical_xml.declaration(catalog(source()),catalog(self.body),xml().replace(b'Document',b'Catalog'),
            dict(RECORD,kind='Catalog'),inventory=blocks,registrations=self.registrations)
        self.assertIn(key.encode(),raw)
        self.assertIn(b'Catalog.Example.TabularSection.Rows.Attribute.More',self.registrations[OWNER][1])

    def test_existing_registration_must_match(self):
        key = str(uuid4())
        add(self.body,key,'Other')
        self.blocks = delta.blocks(inventory({key:'Attribute.Existing'}))
        with self.assertRaises(ValueError):
            self.project()
        self.assertFalse(self.registrations)
