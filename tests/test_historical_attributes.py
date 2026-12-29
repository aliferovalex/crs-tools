"""Synthetic document additions. No repository connection or platform process."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

from crs_tools.exports import historical_attributes as fields, object_rows
from crs_tools.formats import native_metadata as n, xml_namespaces
from crs_tools.metadata import native_inline, native_object_profiles, native_tabular
from crs_tools.workspace import complete_history as history


def uid():
    return str(uuid4())


def parse(text):
    return n.Parser(text).documents()[0]


class DocumentAdditions(TestCase):
    def setUp(self):
        self.layout = native_object_profiles.layout('Document', '8.3.27.1936')
        self.oid, self.old, self.added, self.section, self.type_id = (uid() for _ in range(5))
        self.alias = 'cfg:EnumRef.Options'

    def field(self, column, key):
        template = (native_tabular.layout('Document')['attribute_template'] if column else
                    self.layout['inline_collections']['Attribute']['template'])
        field = parse(template)
        props = field[0][1]
        name = 'Old' if key == self.old else 'New'
        props[1][1][1][2], props[1][1][2] = n.atom(key), n.atom(name,True)
        props[1][1][3] = parse('{1,"ru","A & B"}')
        if column:
            props[1][2] = parse('{"Pattern",{"#",'+self.type_id+'}}')
        else:
            props[1][2] = parse('{"Pattern",{"B"}}')
            props[19] = parse('{"B",0}')
            props[4] = parse('{1,"ru","Tip"}')
        return field

    def pair(self, column):
        body = parse(self.layout['template'])
        owner = native_inline.at(body,native_object_profiles.common_path(self.layout))
        owner[1][2], owner[2] = n.atom(self.oid), n.atom('Example',True)
        if column:
            profile = native_tabular.layout('Document')
            row = parse(profile['template'])
            common = native_tabular.common(row)
            common[1][2], common[2] = n.atom(self.section), n.atom('Lines',True)
            body[profile['slot']][1:] = [n.atom(1),row]
            group = row[2]
        else:
            group = body[self.layout['inline_collections']['Attribute']['slot']]
        group[1:] = [n.atom(1),self.field(column,self.old)]
        previous = deepcopy(body)
        group[1] = n.atom(2)
        group.append(self.field(column,self.added))
        return previous,body

    def xml(self, column, added):
        spaces = ('xmlns="'+xml_namespaces.MD+'" xmlns:v8="'+xml_namespaces.CORE+'" '
                  'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                  'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config"')
        start = (f'<MetaDataObject {spaces} version="2.20"><Document uuid="{self.oid}">'
                 '<Properties><Name>Example</Name></Properties><ChildObjects>')
        end = '</ChildObjects></Document></MetaDataObject>'
        if column:
            start += (f'<TabularSection uuid="{self.section}"><Properties><Name>Lines</Name></Properties>'
                      '<ChildObjects>')
            end = '</ChildObjects></TabularSection>'+end
        indent = '\r\n'+'\t'*(5 if column else 3)
        if not added:
            return (start+indent+f'<Attribute uuid="{self.old}"><Properties><Name>Old</Name>'
                    '</Properties></Attribute>'+end).encode()
        def local(value):
            return '<v8:item><v8:lang>ru</v8:lang><v8:content>'+value+'</v8:content></v8:item>'
        tip = '' if column else local('Tip')
        alias = self.alias if column else 'xs:boolean'
        fill = '' if column else ('<FillFromFillingValue>false</FillFromFillingValue>'
                                  '<FillValue xsi:type="xs:boolean">false</FillValue>')
        return (start+indent+f'<Attribute uuid="{self.added}"><Properties><Name>New</Name>'
                f'<Synonym>{local("A &amp; B")}</Synonym><Comment/><Type><v8:Type>{alias}</v8:Type></Type>'
                f'<PasswordMode>false</PasswordMode><Format/><EditFormat/><ToolTip>{tip}</ToolTip>'
                '<MarkNegatives>false</MarkNegatives><Mask/><MultiLine>false</MultiLine><ExtendedEdit>false</ExtendedEdit>'
                f'<MinValue xsi:nil="true"/><MaxValue xsi:nil="true"/>{fill}<FillChecking>DontCheck</FillChecking>'
                '<ChoiceFoldersAndItems>Items</ChoiceFoldersAndItems><ChoiceParameterLinks/><ChoiceParameters/>'
                '<QuickChoice>Auto</QuickChoice><CreateOnInput>Auto</CreateOnInput><ChoiceForm/><LinkByType/>'
                '<ChoiceHistoryOnInput>Auto</ChoiceHistoryOnInput><Indexing>DontIndex</Indexing>'
                '<FullTextSearch>Use</FullTextSearch><DataHistory>Use</DataHistory></Properties></Attribute>'+end).encode()

    def test_only_new_field_is_imported_with_verified_inventory(self):
        for column in (False,True):
            before, after = self.pair(column)
            plan = fields.compact(before,after,self.layout)
            self.assertEqual(fields.profile(plan[2][0],column,self.layout),self.type_id if column else None)
            self.assertNotIn(self.old.encode(),plan[3])
            self.assertIn(self.added.encode(),plan[3])
            xml, extra = self.xml(column,False),self.xml(column,True)
            alias = self.alias if column else 'xs:boolean'
            out = fields.insert(xml,extra,plan,[alias])
            self.assertEqual(out[:out.index(b'<Attribute uuid="'+self.added.encode())].rstrip(),
                             xml[:xml.index(b'</ChildObjects>')])
            owner = dict(id=self.oid,kind='Document',name='Example')
            old,new = (object_rows.export_xml.declaration(raw.decode())[1] for raw in (xml,out))
            label = 'Document.Example'
            suffix = object_rows.native_suffix(before,'Document',label,'8.3.27.1936')
            for sections in (None,{self.oid:(b'prefix',suffix)}):
                proof = object_rows._block(owner,old,new,{self.oid:label},sections,after,
                                           '8.3.27.1936',n.text_bytes([before]))
                if sections:
                    self.assertIn(self.added.encode(),proof[1])
                else:
                    self.assertIsNone(proof)

    def test_incomplete_or_forged_nodes_and_types_fail(self):
        for column in (False,True):
            plan = fields.compact(*self.pair(column),self.layout)
            xml, extra = self.xml(column,False),self.xml(column,True)
            alias = self.alias if column else 'xs:boolean'
            for original,substitute in [(self.added,uid()),('A &amp; B','B'),(alias,'xs:string'),
                    ('<DataHistory>Use</DataHistory>',''),('DontIndex','Index'),
                    ('xsi:nil="true"','xsi:nil="false"'),('http://v8.1c.ru/8.1/data/core','urn:foreign'),
                    ('<Name>New</Name>','<Name>Other</Name>'),('Tip</v8:content>','Other</v8:content>')
                    if not column else (self.section,uid())]:
                with self.subTest(column=column,field=original), self.assertRaises(ValueError):
                    fields.insert(xml,extra.replace(original.encode(),substitute.encode()),plan,[alias])
            with self.assertRaises(ValueError):
                fields.insert(xml.replace(self.old.encode(),uid().encode()),extra,plan,[alias])

    def test_only_append_and_default_properties(self):
        for column in (False,True):
            before,after = self.pair(column)
            self.assertIsNone(fields.compact(after,before,self.layout))
            bad = deepcopy(after)
            bad[1][1] = n.atom(uid())
            self.assertIsNone(fields.compact(before,bad,self.layout))
            plan = fields.compact(before,after,self.layout)
            item = plan[2][0]
            item[0][1][-1] = n.atom(1)
            with self.assertRaises(ValueError):
                fields.profile(item,column,self.layout)

    def test_adjacent_receipt_and_tampered_output(self):
        from crs_tools.repository.cf_versions import digest
        from crs_tools.workspace.native_revision import View

        root = uid()
        prior, body = self.pair(False)
        path = 'Documents/Example.xml'
        definition = dict(name='Example',kind='Document',path=path)
        xml = self.xml(False,False)
        seed = dict(root_id=root,repository_id=uid(),platform='8.3.27.1936',generation='fixed',
                    entries={},packed_entries={})
        source = SimpleNamespace(tree='tree',blob=lambda name:xml)
        def view(number,document):
            objects = {root:dict(local=uid(),externals={},parent_id=n.ZERO,class_id='root'),
                       self.oid:dict(parent_id=root,class_id=object_rows._classes()['Document'],
                                     local=uid(),externals={})}
            records = {root:n.compress(b'root'),self.oid:n.compress(n.text_bytes([document]))}
            return View(seed,None,objects,records,set(records),number,uid())
        left,right = view(334,prior),view(335,body)
        right.fragment_record = lambda k:(None,k.encode())
        index = dict(objects={self.oid:dict(definition=definition)},type_owners={},
                     entries={self.oid:dict(owner_id=self.oid,outputs=[path],version=left.state['objects'][self.oid]['local'])},
                     files={path:dict(bytes=len(xml),sha256=digest(xml),owner_ids=[self.oid])},
                     type_binding=('tree','fixed',334,left.version,seed['repository_id'],root,seed['platform']))
        def project():
            return object_rows.document_additions(dict(ibcmd='test'),source,index,left,right,
                                                   {self.oid},{root,self.oid})
        def registered(_,ids):
            return {k:('Document','Example',path) for k in ids}
        with patch.object(object_rows.historical_types,'registered',registered), \
                patch.object(object_rows.partial_delta_inventory,'registered'), \
                patch.object(object_rows,'convert_rows') as convert:
            fragment = self.xml(False,True)
            convert.return_value = {path:fragment}
            result = project()
            self.assertIn(self.added.encode(), result[path])
            image = convert.call_args.args[2]
            self.assertEqual(set(image), {root,self.oid,'root','version','versions'})
            self.assertNotIn(self.old.encode(),image[self.oid])
            self.assertEqual(right(self.oid)[1],n.text_bytes([body]))
            convert.return_value = {path:fragment.replace(b'Tip<',b'Other<')}
            with self.assertRaisesRegex(ValueError,'translation'):
                project()
            convert.return_value = None
            with self.assertRaisesRegex(ValueError,'Incomplete'):
                project()
            convert.reset_mock()
            with patch.dict(index['files'][path],sha256='0'*64), self.assertRaisesRegex(ValueError,'Frozen'):
                project()
            with patch.object(left,'version',uid()), self.assertRaisesRegex(ValueError,'context'):
                project()
            with patch.dict(index['entries'][self.oid],owner_id=root), self.assertRaisesRegex(ValueError,'coverage'):
                project()
            convert.assert_not_called()

    def test_mixed_receipt_selection(self):
        root, key = uid(), uid()+'.4'
        obj = dict(class_id=object_rows._classes()['Document'])
        step = SimpleNamespace(objects={root:{},self.oid:obj},packed={key:b'packed'})
        for kind in ('bindings','vendor_support'):
            seed = {kind:{history.vendor.LIST_PATH:key}}
            self.assertTrue(history._support_documents(step,dict(root_id=root),seed))
            with patch.dict(obj,class_id=uid()):
                self.assertFalse(history._support_documents(step,dict(root_id=root),seed))
            with patch.dict(step.packed,clear=True):
                self.assertFalse(history._support_documents(step,dict(root_id=root),seed))
