"""Historical projections with local-only synthetic platform records."""
from base64 import b64encode
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.changes import form_conditional_appearance as rules
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.formats.xml_qnames import XSI
from crs_tools.metadata import native_tabular
from crs_tools.workspace import complete_history as history, historical_xml as project


OWNER, SECTION, FIELD = (str(uuid4()) for _ in range(3))
RECORD = dict(id=OWNER, kind='Document', name='Example', path='Documents/Example.xml')


def document(label='Before', comment=''):
    layout = native_tabular.layout('Document')
    row = native.Parser(layout['template']).documents()[0]
    native_tabular.common(row)[1][2] = native.atom(SECTION)
    attribute = native.Parser(layout['attribute_template']).documents()[0]
    common = attribute[0][1][1][1]
    common[1][2] = native.atom(FIELD)
    common[2] = native.atom('Flag',True)
    common[3] = [native.atom(1),native.atom('ru',True),native.atom(label,True)]
    common[4] = native.atom(comment,True)
    row[2][1:] = [native.atom(1),attribute]
    body = native.Parser('{1,{3,{1,0,'+OWNER+'},"Example"},1}').documents()[0]
    body.append([native.atom(layout['collection_id']),native.atom(1),row])
    return native.text_bytes([body])


def declaration():
    return (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:v8="{xml_namespaces.CORE}">'
            '<Document uuid="'+OWNER+'"><Properties><Name>Example</Name></Properties>\r\n'
            '<ChildObjects><TabularSection uuid="'+SECTION+'"><ChildObjects>'
            '<Attribute uuid="'+FIELD+'"><Properties><Name>Flag</Name>'
            '<Synonym><v8:item><v8:lang>ru</v8:lang><v8:content>Before</v8:content></v8:item></Synonym>'
            '<Comment/></Properties></Attribute></ChildObjects></TabularSection>'
            '</ChildObjects></Document></MetaDataObject>').encode('utf-8-sig')


def rule(operation, value):
    return ('<item><filter><item xsi:type="FilterItemComparison">'
            '<left xsi:type="c:Field">Field</left><comparisonType>'+operation+'</comparisonType>'
            '<right xsi:type="xs:string">'+value+'</right></item></filter></item>')


def form(operation='Contains', value='A', *, module='Module', opaque='X', field='Field'):
    ns = (f' xmlns:xsi="{XSI[1:-1]}" xmlns:xs="{rules.TEXT[0]}"'
          f' xmlns:c="{rules.CORE}" xmlns="{rules.SETTINGS[1:-1]}"')
    items = '<item><unknown>'+opaque+'</unknown></item>'+rule(operation,value)
    settings = '<Settings'+ns+'><conditionalAppearance>'+items+'</conditionalAppearance></Settings>'
    payload = b64encode(settings.encode('utf-8-sig')).decode()
    table = '{4,0,0,1,"'+field+'","Field",{1,{1}},{0},{#base64:'+payload+'}}'
    return ('{4,{},"'+module+'",'+table+',0,0,0}').encode('utf-8-sig')


def form_xml():
    return (f'<Form xmlns="{rules.forms.NS}"><Attributes><ConditionalAppearance>'
            f'<item xmlns="{rules.SETTINGS[1:-1]}"><unknown>X</unknown></item>'
            +rule('Contains','A').replace('<item>',f'<item xmlns="{rules.SETTINGS[1:-1]}" '
                  f'xmlns:xsi="{XSI[1:-1]}" xmlns:c="{rules.CORE}" xmlns:xs="{rules.TEXT[0]}">',1)
            +'</ConditionalAppearance></Attributes></Form>').encode('utf-8-sig')


class NativeProjection(TestCase):
    def test_tabular_field_preserves_xml_outside_text(self):
        old = declaration()
        expected = old.replace(b'Before',b'A &amp; B').replace(b'<Comment/>',b'<Comment>ok</Comment>')
        self.assertEqual(project.declaration(document(),document('A & B','ok'),old,RECORD),expected)
        self.assertEqual(project.declaration(document('A & B','ok'),document(),expected,RECORD),old)
        self.assertEqual(project.declaration(document(),document(),old,RECORD),old)

    def test_wrong_owner_section_field_or_original_text_rejected(self):
        for value in (OWNER,SECTION,FIELD,'Before'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                project.declaration(document(),document('After'),declaration().replace(value.encode(),b'unknown'),RECORD)

    def test_other_body_change_rejected(self):
        with self.assertRaises(ValueError):
            project.declaration(document(),document('After').replace(b'"Flag"',b'"Other"'),declaration(),RECORD)

    def test_one_known_filter_with_an_opaque_neighbour(self):
        xml = form_xml()
        new = project.form(form(),form('Equal','B'),xml)
        self.assertEqual(new,xml.replace(b'Contains',b'Equal').replace(b'>A<',b'>B<'))

    def test_changed_module_binding_unknown_rule_or_wrong_filter_rejected(self):
        for candidate in (form('Equal',module='Changed'),form('Equal',field='Other'),
                          form('Equal',opaque='Y'),form('Unknown')):
            with self.assertRaises(ValueError):
                project.form(form(),candidate,form_xml())
        with self.assertRaises(ValueError):
            project.form(form(),form('Equal'),form_xml().replace(b'>A<',b'>X<'))

    def test_predecessor_bound_to_inventory_and_read_window(self):
        row = dict(preceding=dict(number=15),prior=dict(number=3),head_version='head')
        source = Mock()
        source.descriptions_at.return_value = {}
        previous = (None,None,None,None,{OWNER:'token'})
        def read(saved):
            return history._previous_bodies(None,source,row,None,lambda *args:(),{OWNER:{}},
                                            {OWNER:b'body'},previous,dict(bodies=saved))
        self.assertEqual(read({OWNER:('token',b'old')}),{OWNER:b'old'})
        source.descriptions_at.assert_not_called()
        self.assertEqual(read({OWNER:('other',b'old')}),{})
        source.descriptions_at.assert_called_once_with({OWNER},15,[15,3],include_deleted=True)

    def test_unsupported_form_returns_to_platform_without_masking_integrity_errors(self):
        route = dict(owner_id=OWNER,codec='ManagedForm',path='Ext/Form.xml')
        def attempt():
            return history._direct({}, {}, {OWNER: RECORD}, set(), {'key'}, {}, None,
                {'key':native.compress(form('Equal',opaque='Y'))}, {'key':route},{OWNER:dict(externals={'key':'v'})},None,{},set())
        with patch.object(history.delta,'verified_outputs',return_value=({'Ext/Form.xml':form_xml()},{'key':form()})):
            self.assertEqual(attempt(), ({}, {}))
        with patch.object(history.delta,'verified_outputs',side_effect=ValueError('bad checksum')):
            with self.assertRaisesRegex(ValueError,'checksum'):
                attempt()

    def test_predecessor_cannot_substitute_another_record_version(self):
        row = dict(preceding=dict(number=15),prior=dict(number=3),head_version='head')
        source = Mock()
        item = dict(id=OWNER,version=3,local='0'*40,deleted=False,class_id='cf',parent_id='root')
        source.descriptions_at.return_value = {OWNER:item}
        previous = (None,None,None,None,{OWNER:item['local']})
        header = [native.atom(5)]*17
        header[8] = native.atom(str(uuid4()))
        def read(*args):
            yield OWNER, [header], b'old', {}
        with self.assertRaisesRegex(ValueError,'predecessor'):
            history._previous_bodies(None,source,row,None,read,{OWNER:item},
                                     {OWNER:b'body'},previous,{})

    def test_preserve_old_child_block_until_final_deletion(self):
        from test_complete_history import dump
        from hashlib import sha256
        from pathlib import Path
        def inventory(v):
            raw = dump(('Example',v)).replace(b'id="Example"', ('id="'+OWNER+'"').encode())
            return history.blocks(raw)
        previous, end = inventory('1'), inventory('3')
        record = RECORD
        original = declaration()
        current = document()
        records = {OWNER:dict(local=str(uuid4()),externals={})}
        files = {record['path']:dict(bytes=len(original),sha256=sha256(original).hexdigest())}
        tree = Mock()
        tree.blob.return_value = original
        with patch.object(history.delta,'_declarations',return_value=({OWNER:record},set(files))), \
                patch.object(history.delta,'verified_outputs',return_value=({record['path']:b'final'},{})), \
                patch.object(history.cf_records,'replace_records',side_effect=AssertionError('unexpected CF')):
            out, merged = history._project(tree,files,{},None,previous,records,{OWNER:native.compress(current)},
                    {},Path('.'),dict(dump=end,files=files),before=tree,bodies={OWNER:native.compress(current)})
        self.assertEqual(merged, history.blocks(out[history.delta.DUMP]))
        self.assertEqual(out[record['path']],original)
        self.assertIn(b'Attribute.F1',out[history.delta.DUMP])
        self.assertNotIn(b'Attribute.F3',out[history.delta.DUMP])
        self.assertEqual(history.blocks(out[history.delta.DUMP])[4],
                         history.cf_versions.expected_versions(dict(objects=records)))
