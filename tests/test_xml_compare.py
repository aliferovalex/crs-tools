"""Known compiler default elision must not hide actual or ambiguous changes."""
import sys,unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import xml_compare as xml
from crs_tools.formats import xml_namespaces


class OpaqueCompanionTests(unittest.TestCase):
    def test_resource_paths_preserve_bytes_and_real_xml_remains_structured(self):
        for name in ('CommonTemplates/Print/Ext/Template/_files/a.xml',
                     'Catalogs/Items/Ext/Help/legacy.xml',
                     'Ext/Logo/logo.xml',
                     'Ext/Help/_files/page.html',
                     'BusinessProcesses/P/Ext/Flowchart/Items/Node/a.txt',
                     r'CommonTemplates\Print\Ext\Template\_files\module.bsl'):
            with self.subTest(name=name):
                self.assertTrue(xml.opaque_companion(name))
                self.assertFalse(xml.xml_file(name))
                self.assertTrue(xml.file_equal(name,b'opaque',b'opaque'))
                self.assertFalse(xml.file_equal(name,b'<a/>\r\n',b'<a/>\n'))

        for name in ('Catalogs/Ext/Forms/Details.xml','Catalogs/Items/Ext/Help.xml',
                     'CommonTemplates/Print/Ext/Template.xml','Ext/Flowchart.xml'):
            with self.subTest(name=name):
                self.assertTrue(xml.xml_source_file(name))
                self.assertTrue(xml.file_equal(name,b'<a/>\r\n',b'<a/>\n'))
                with self.assertRaisesRegex(ValueError,'DOCTYPE'):
                    xml.file_equal(name,b'<!DOCTYPE a><a/>',b'<a/>')

        self.assertTrue(xml.file_equal('Ext/Help/en.html',b'<p>page</p>\r\n',b'<p>page</p>\n'))
        self.assertTrue(xml.file_equal('Catalogs/C/Forms/F/Ext/Form/Module.bsl',b'line\r\n',b'line\n'))


class ManagedDefaultTests(unittest.TestCase):
    document_path = 'Documents/Document/Forms/DocumentForm/Ext/Form.xml'

    def form(self,content,attributes='version="2.21"'):
        return ('<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" '+attributes+'>'+content+'<Attributes/></Form>').encode()

    def test_only_explicit_true_matches_default_elision(self):
        self.assertTrue(xml.file_equal('Form.xml',self.form('<AutoTitle>true</AutoTitle>'),self.form('')))
        self.assertFalse(xml.file_equal('Form.xml',self.form('<AutoTitle>false</AutoTitle>'),self.form('')))
        self.assertFalse(xml.file_equal('Form.xml',self.form('<AutoTitle>false</AutoTitle>'),self.form('<AutoTitle>true</AutoTitle>')))

    def test_unknown_schemas_properties_and_ambiguous_content_remain_strict(self):
        for content in ('<AutoURL>true</AutoURL>','<AutoTitle value="true">true</AutoTitle>',
                        '<AutoTitle>true</AutoTitle><AutoTitle>true</AutoTitle>',
                        '<AutoTitle>true<Extra/></AutoTitle>','<AutoTitle>true</AutoTitle>text'):
            with self.subTest(content=content):self.assertFalse(xml.file_equal('Form.xml',self.form(content),self.form('')))
        for attributes in ('version="2.20"','version="2.21" xml:space="preserve"'):
            self.assertFalse(xml.file_equal('Form.xml',self.form('<AutoTitle>true</AutoTitle>',attributes),self.form('',attributes)))
        self.assertFalse(xml.file_equal('other.xml',b'<Form><AutoTitle>true</AutoTitle></Form>',b'<Form/>'))

    def test_document_form_defaults_are_equivalent_to_omission(self):
        content = '<AutoTime>CurrentOrLast</AutoTime><UsePostingMode>Auto</UsePostingMode><RepostOnWrite>true</RepostOnWrite>'
        for path in (self.document_path, self.document_path.replace('/', '\\')):
            with self.subTest(path=path):
                self.assertTrue(xml.file_equal(path, self.form(content), self.form('')))
                self.assertFalse(xml.file_equal(path, self.form(content), self.form(''), document_form_defaults=False))
        for path in (self.document_path.replace('Documents/', 'Catalogs/'), 'Form.xml'):
            self.assertFalse(xml.file_equal(path, self.form(content), self.form('')))

    def test_common_form_window_mode_and_grouping_remain_strict(self):
        path='CommonForms/ReferenceForm/Ext/Form.xml'
        # Configurator 8.5.1.1529 preserves the omission and writes different native values.
        for content in ('<WindowOpeningMode>DontBlock</WindowOpeningMode>','<Group>Vertical</Group>'):
            with self.subTest(content=content):
                self.assertFalse(xml.file_equal(path,self.form(content),self.form('')))

    def test_document_form_alternate_values_and_ambiguous_defaults_remain_strict(self):
        alternate = ('<AutoTime>DontUse</AutoTime>', '<UsePostingMode>Regular</UsePostingMode>',
                     '<RepostOnWrite>false</RepostOnWrite>')
        ambiguous = ('<UsePostingMode value="Auto">Auto</UsePostingMode>',
                     '<RepostOnWrite>true</RepostOnWrite><RepostOnWrite>true</RepostOnWrite>',
                     '<AutoTime>CurrentOrLast<Extra/></AutoTime>', '<AutoTime>CurrentOrLast</AutoTime>text')
        for content in (*alternate, *ambiguous):
            with self.subTest(content=content):
                self.assertFalse(xml.file_equal(self.document_path, self.form(content), self.form('')))
        for attributes in ('version="2.20"', 'version="2.21" xml:space="preserve"'):
            self.assertFalse(xml.file_equal(self.document_path,
                self.form('<AutoTime>CurrentOrLast</AutoTime>', attributes), self.form('', attributes)))


class ManagedRootOrderTests(unittest.TestCase):
    path = 'Documents/Doc/Forms/DocumentForm/Ext/Form.xml'

    def form(self, body, attrs='version="2.21"'):
        return f'<Form xmlns="{xml.FORM[1:-1]}" {attrs}>{body}</Form>'

    def test_singleton_root_order_is_semantically_independent(self):
        title = '<AutoTitle>false</AutoTitle>'
        posting = '<UsePostingMode>Regular</UsePostingMode>'
        layout = '<ChildItems><InputField id="1"/><InputField id="2"/></ChildItems>'
        attributes = '<Attributes><Attribute id="1"/></Attributes>'
        normal = self.form(title + posting + layout + attributes)
        reordered = self.form(attributes + layout + posting + title)
        self.assertTrue(xml.file_equal(self.path, normal.encode(), reordered.encode()))
        self.assertFalse(xml.file_equal(self.path, normal.encode(),
            self.form(attributes + layout + posting.replace('Regular', 'Auto') + title).encode()))
        swapped_controls = layout.replace('<InputField id="1"/><InputField id="2"/>',
                                          '<InputField id="2"/><InputField id="1"/>')
        changed = self.form(attributes + swapped_controls + posting + title)
        self.assertFalse(xml.file_equal(self.path, normal.encode(), changed.encode()))
        self.assertEqual(xml.stage_form_order(changed), self.form(title + posting + swapped_controls + attributes))

    def test_staging_preserves_empty_sections_nested_elements_and_tag_bytes(self):
        title = '<AutoTitle>false</AutoTitle>'
        bar = '<AutoCommandBar name="a>b" id="-1"/>'
        fields = '<ChildItems><InputField id="1"/></ChildItems>'
        source = self.form(fields + '\n<!--separator-->' + title + '\r\n' + bar)
        expected = self.form(title + '\n<!--separator-->' + bar + '\r\n' + fields)
        self.assertEqual(xml.stage_form_order(source), expected)
        self.assertEqual(xml.stage_form_order(expected), expected)

    def test_compact_staging_only_adds_insignificant_line_breaks(self):
        markup='<Title><![CDATA[<Sample/><Other/>]]></Title><!--keep--><Attributes><Attribute id="1"/></Attributes>'
        source=self.form(markup).encode()
        staged=xml.stage_form_source(self.path,source)
        self.assertIn(b'<!--keep-->\n<Attributes>\n<Attribute id="1"/>\n</Attributes>',staged)
        self.assertEqual(staged.replace(b'\n',b''),source)
        self.assertTrue(xml.file_equal(self.path,source,staged,document_form_defaults=False))
        preserved=self.form('<Attributes xml:space="preserve"><Attribute id="1"/></Attributes>').encode()
        self.assertEqual(xml.stage_form_source(self.path,preserved),preserved)

    def test_form_layout_indents_structural_gaps_and_keeps_literal_xml(self):
        title=b'<Title>before<![CDATA[<Sample/>]]><Example/>after</Title>'
        attributes=b'<Attributes xml:space="preserve">  <Attribute id="1"/> <Attribute id="2"/></Attributes>'
        auto=b'<AutoTitle>false</AutoTitle>'
        bar=b'<AutoCommandBar name="a>b" id="-1"/>'
        source=self.form((title+auto+b' '+bar+attributes).decode()).encode()
        staged=xml.stage_form_layout(self.path,source)
        expected=self.form((b'\r\n\t'+b'\r\n\t'.join((title,auto,bar,attributes))+b'\r\n').decode()).encode()
        self.assertEqual(staged,expected)
        self.assertEqual(xml.stage_form_layout(self.path,staged),staged)
        self.assertTrue(xml.file_equal(self.path,source,staged,document_form_defaults=False))
        self.assertFalse(xml.file_equal(self.path,source,staged.replace(b'>false<',b'>true<')))

    def test_staged_form_removes_only_inherited_namespace_bindings(self):
        uri=xml.FORM[1:-1]
        source=(f'<Form xmlns="{uri}" xmlns:q="urn:one" version="2.21">'
                f'<ChildItems xmlns="{uri}" xmlns:q="urn:one">'
                '<Button name="keep xmlns:q=\'urn:one\'" xmlns:q = "urn:one" id="1"/>'
                '<Group xmlns:q="urn:two" xmlns:local="urn:local">'
                '<Title xmlns:q="urn:one"><![CDATA[ xmlns:q="urn:one" ]]></Title>'
                '<Item xmlns:q="urn:two" xmlns:local="urn:local"/>'
                '<Other xmlns=""><Inner xmlns=""/></Other></Group></ChildItems></Form>').encode('utf-8-sig')
        staged=xml.stage_form_layout(self.path,source)
        self.assertIn(b'<ChildItems>',staged)
        self.assertIn(b'<Button name="keep xmlns:q=\'urn:one\'" id="1"/>',staged)
        self.assertIn(b'<Group xmlns:q="urn:two" xmlns:local="urn:local">',staged)
        self.assertIn(b'<Title xmlns:q="urn:one"><![CDATA[ xmlns:q="urn:one" ]]></Title>',staged)
        self.assertIn(b'<Item/>',staged)
        self.assertIn(b'<Other xmlns="">',staged)
        self.assertIn(b'<Inner/>',staged)
        self.assertTrue(xml.file_equal(self.path,source,staged,document_form_defaults=False))
        self.assertEqual(staged,xml.stage_form_layout(self.path,staged))

    def test_prefixed_form_root_uses_equivalent_default_namespace(self):
        source=(f'<lf:Form xmlns:lf="{xml.FORM[1:-1]}" xmlns:v8="{xml_namespaces.CORE}" version="2.21">'
                '<lf:Attributes><lf:Attribute id="1"><lf:Type><v8:Type xmlns:cfg="urn:cfg">cfg:Item'
                '</v8:Type></lf:Type></lf:Attribute></lf:Attributes></lf:Form>').encode()
        for variant in (source,source.replace(b'version=',b'xmlns="" version=')):
            with self.subTest(source=variant):
                staged=xml.stage_form_source(self.path,variant)
                self.assertTrue(staged.startswith(b'<Form '))
                self.assertTrue(staged.endswith(b'</Form>'))
                self.assertIn(b'<lf:Attributes xmlns="">',staged)
                self.assertIn(b'<v8:Type xmlns:cfg="urn:cfg">cfg:Item',staged)
                self.assertTrue(xml.file_equal(self.path,variant,staged,document_form_defaults=False))

        foreign=source.replace(b'version=',b'xmlns="urn:other" version=').replace(
            b'<lf:Attributes>',b'<lf:Attributes><Other/>')
        staged=xml.stage_form_source(self.path,foreign)
        self.assertIn(b'<lf:Attributes xmlns="urn:other">',staged)
        self.assertTrue(xml.file_equal(self.path,foreign,staged,document_form_defaults=False))

        explicit=source.replace(b'<lf:Attributes>',b'<lf:WindowOpeningMode>DontBlock</lf:WindowOpeningMode>'
            b'<lf:Group>Vertical</lf:Group><lf:Attributes>')
        staged=xml.stage_form_source(self.path,explicit)
        self.assertTrue(staged.startswith(b'<lf:Form '))
        self.assertTrue(xml.file_equal(self.path,explicit,staged,document_form_defaults=False))

    def test_unknown_duplicate_and_mixed_root_layouts_remain_strict(self):
        title = '<AutoTitle>false</AutoTitle>'
        attributes = '<Attributes/>'
        for middle, options in (('<Unknown/>', 'version="2.21"'), ('<BaseForm/>', 'version="2.21"'),
                                (title, 'version="2.21"'), ('mixed', 'version="2.21"'),
                                ('', 'version="2.20"'), ('', 'version="2.21" xml:space="preserve"')):
            with self.subTest(middle=middle, options=options):
                source = self.form(attributes + middle + title, options)
                other = self.form(title + middle + attributes, options)
                self.assertEqual(xml.stage_form_order(source), source)
                self.assertFalse(xml.file_equal(self.path, source.encode(), other.encode()))


class ManagedGroupOrderTests(unittest.TestCase):
    def test_only_the_witnessed_adjacent_properties_can_exchange_order(self):
        prefix = (f'<Form xmlns="{xml.FORM[1:-1]}" version="2.21"><ChildItems>'
                  '<UsualGroup name="Options" id="1">').encode()
        suffix = b'</UsualGroup></ChildItems></Form>'
        margin = b'<ShowLeftMargin>false</ShowLeftMargin>'
        formatting = b'<Format>Configured</Format>'
        before = prefix+margin+formatting+suffix
        after = prefix+formatting+margin+suffix
        path = 'CommonForms/Options/Ext/Form.xml'
        self.assertTrue(xml.file_equal(path,before,after))
        for changed in (
            after.replace(b'false',b'true'),
            after.replace(b'Configured',b'Changed'),
            after.replace(margin,b'<Other/>'+margin),
            after.replace(margin,margin+margin),
            after.replace(b'id="1"',b'id="1" xml:space="preserve"'),
        ):
            self.assertFalse(xml.file_equal(path,before,changed))
        self.assertFalse(xml.file_equal(path,before.replace(b'UsualGroup',b'Page'),after.replace(b'UsualGroup',b'Page')))


class ManagedTypeOrderTests(unittest.TestCase):
    string='<v8:Type>xs:string</v8:Type>'
    builder='<v8:Type>cfg:ReportBuilder</v8:Type>'
    catalog='<v8:TypeSet>cfg:CatalogRef</v8:TypeSet>'
    document='<v8:TypeSet>cfg:DocumentRef</v8:TypeSet>'
    direct=string+builder
    sets=catalog+document
    qualifier='<v8:StringQualifiers><v8:Length>30</v8:Length></v8:StringQualifiers>'

    def form(self,body,attributes='version="2.21"',type_attributes=''):
        return (f'<Form xmlns="{xml.FORM[1:-1]}" xmlns:v8="{xml.xml_type_text.Q[1:-1]}" '
                'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                f'xmlns:cfg="{xml.xml_type_text.CONFIG_NAMESPACE}" {attributes}>'
                f'<Attributes><Attribute><Type{type_attributes}>{body}</Type></Attribute></Attributes></Form>').encode()

    def test_mixed_tags_are_grouped_within_the_same_description(self):
        mixed=self.catalog+self.string+self.document+self.builder
        for qualifier in ('',self.qualifier):
            self.assertTrue(xml.file_equal('Form.xml',self.form(mixed+qualifier),self.form(self.direct+self.sets+qualifier)))

    def test_staging_combines_root_and_nested_type_order(self):
        layout = '<ChildItems><InputField id="1"/></ChildItems>'
        source = self.form(self.sets+self.direct).decode().replace('</Attributes>', '</Attributes>'+layout)
        expected = self.form(self.direct+self.sets).decode().replace('<Attributes>', layout+'<Attributes>')
        self.assertEqual(xml.stage_form_order(source), expected)

    def test_values_counts_relative_order_and_qualifiers_are_compared(self):
        base=self.form(self.direct+self.sets+self.qualifier)
        for changed in (
            self.sets+self.direct.replace('ReportBuilder','ReportObject')+self.qualifier,
            self.direct+self.qualifier,
            self.direct+self.sets+self.sets+self.qualifier,
            self.direct+self.document+self.catalog+self.qualifier,
            self.builder+self.string+self.sets+self.qualifier,
            self.sets+self.direct+self.qualifier.replace('30','50'),
            self.direct+self.qualifier+self.sets,
        ):
            with self.subTest(changed=changed):
                self.assertFalse(xml.file_equal('Form.xml',base,self.form(changed)))

    def test_special_order_is_scoped_to_plain_declarations_in_known_forms(self):
        for form_attrs,type_attrs in (
            ('version="9.99"',''),
            ('version="2.21" xml:space="preserve"',''),
            ('version="2.21"',' future="true"'),
        ):
            with self.subTest(form_attrs=form_attrs,type_attrs=type_attrs):
                self.assertFalse(xml.file_equal('Form.xml',self.form(self.direct+self.sets,form_attrs,type_attrs),
                                                self.form(self.sets+self.direct,form_attrs,type_attrs)))
        for suffix in ('<Other/>','text'):
            self.assertFalse(xml.file_equal('Form.xml',self.form(self.direct+self.sets+suffix),
                                            self.form(self.sets+self.direct+suffix)))
        left=self.form(self.direct+self.sets).replace(b'<Form ',b'<Other ').replace(b'</Form>',b'</Other>')
        right=self.form(self.sets+self.direct).replace(b'<Form ',b'<Other ').replace(b'</Form>',b'</Other>')
        self.assertFalse(xml.file_equal('Other.xml',left,right))

    def test_compiler_copy_moves_only_declaration_bytes(self):
        declaration='<?xml version="1.0" encoding="UTF-8"?>\r\n'
        gap='\r\n<!-- Между декларациями -->\r\n'
        builder=('<local:Type xmlns:local="'+xml.xml_type_text.Q[1:-1]+'" '
                 'xmlns:alias="'+xml.xml_type_text.CONFIG_NAMESPACE+'">alias:Report&#x42;uilder</local:Type>')
        source=declaration+self.form(self.catalog+gap+builder+self.qualifier).decode()
        expected=declaration+self.form(builder+gap+self.catalog+self.qualifier).decode()
        self.assertEqual(xml.stage_form_order(source),expected)
        self.assertTrue(xml.file_equal('Form.xml',source.encode(),expected.encode()))
        self.assertEqual(xml.stage_form_order(expected),expected)

    def test_compiler_copy_preserves_unconfirmed_order(self):
        mixed=self.catalog+self.builder
        for source in (
            self.form(mixed,'version="9.99"'),
            self.form(mixed.replace('<v8:Type>', '<v8:Type xml:space="preserve">')),
            self.form('<Wrapper xml:space="preserve"><Type>'+mixed+'</Type></Wrapper>'),
            self.form(self.catalog+self.qualifier+self.builder),
        ):
            with self.subTest(source=source):
                text=source.decode()
                self.assertEqual(xml.stage_form_order(text),text)


class MetadataLayoutStagingTests(unittest.TestCase):
    def test_internal_property_states_compare_by_unique_name(self):
        prefix=(f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}">'
                '<Catalog><InternalInfo>').encode()
        suffix=b'</InternalInfo></Catalog></MetaDataObject>'
        form=(b'<xr:PropertyState><xr:Property>DefaultObjectForm</xr:Property>'
              b'<xr:State>Extended</xr:State></xr:PropertyState>')
        module=form.replace(b'DefaultObjectForm',b'ManagerModule')
        changed=form.replace(b'Extended',b'Checked')
        path='Catalogs/Items.xml'
        self.assertTrue(xml.file_equal(path,prefix+form+module+suffix,prefix+module+form+suffix))
        self.assertFalse(xml.file_equal(path,prefix+form+module+suffix,prefix+module+changed+suffix))
        self.assertFalse(xml.file_equal(path,prefix+form+changed+suffix,prefix+changed+form+suffix))

    def test_metadata_staging_preserves_values_namespaces_and_significant_spaces(self):
        prefix = f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'.encode()
        mixed = b'<Mixed>before <b/> after</Mixed>'
        space = b'<Keep xml:space="preserve"><a/> <b><c/></b></Keep>'
        value = b'<Type xmlns:cfg="urn:cfg" note=">"> cfg:Item </Type>'
        marked = b'<Marked><a/><!-- preserved --><b/></Marked>'
        source = prefix+b'<Item><Properties>'+mixed+space+value+marked+b'</Properties></Item></MetaDataObject>'
        staged = xml.stage_metadata_layout('Item.xml', source)
        expected = (prefix+b'\r\n\t<Item>\r\n\t\t<Properties>\r\n\t\t\t'+mixed
                    +b'\r\n\t\t\t'+space+b'\r\n\t\t\t'+value+b'\r\n\t\t\t'+marked
                    +b'\r\n\t\t</Properties>\r\n\t</Item>\r\n</MetaDataObject>')
        self.assertEqual(staged, expected)
        self.assertTrue(xml.file_equal('Item.xml', source, staged))
        self.assertEqual(xml.stage_metadata_layout('Item.xml', staged), staged)

    def test_metadata_staging_preserves_other_xml_roots(self):
        other = b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21"><Items><A/></Items></Form>'
        self.assertEqual(xml.stage_metadata_layout('Form.xml', other), other)


class EmptyPredefinedTests(unittest.TestCase):
    def data(self,text='',attributes='version="2.21"'):
        return ('<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:type="CatalogPredefinedItems" '+attributes+'>'+text+'</PredefinedData>').encode()

    def test_known_empty_container_ignores_indentation_and_preserves_other_semantics(self):
        self.assertTrue(xml.file_equal('Predefined.xml',self.data('\n\t'),self.data()))
        for attrs in ('version="99"','version="2.21" future="true"','version="2.21" xml:space="preserve"'):
            self.assertFalse(xml.file_equal('Predefined.xml',self.data('\n\t',attrs),self.data('',attrs)))
        self.assertFalse(xml.file_equal('Predefined.xml',self.data('text'),self.data()))
        self.assertFalse(xml.file_equal('Predefined.xml',self.data().replace(b'CatalogPredefinedItems',b'UnknownItems'),self.data()))

    def account(self, contents, *, identity='11111111-1111-4111-8111-111111111111', attributes=''):
        return f'<Item id="{identity}" {attributes}><Name>Account</Name>{contents}</Item>'

    def accounts(self, *items, attributes='version="2.21"'):
        return self.data(''.join(items), attributes).replace(b'CatalogPredefinedItems', b'ChartOfAccountsPredefinedItems')

    def test_account_empty_sections_match_omission_in_each_item(self):
        child = '22222222-2222-4222-8222-222222222222'
        designer_child = self.account('<AccountingFlags/>', identity=child)
        compiled_child = self.account('<ExtDimensionTypes/>', identity=child)
        designer = self.accounts(self.account(f'<AccountingFlags/><ChildItems>{designer_child}</ChildItems>'))
        compiled = self.accounts(self.account(f'<ExtDimensionTypes/><ChildItems>{compiled_child}</ChildItems>'))
        self.assertTrue(xml.file_equal('Predefined.xml', designer, compiled))

    def test_account_populated_sections_and_unverified_empty_xml_are_strict(self):
        filename = 'Predefined.xml'
        empty = self.accounts(self.account(''))
        flags = '<AccountingFlags><Flag ref="ChartOfAccounts.Account.AccountingFlag.Flag">true</Flag></AccountingFlags>'
        dimensions = ('<ExtDimensionTypes><ExtDimensionType name="ChartOfCharacteristicTypes.Types.First">'
                      '<Turnover>true</Turnover></ExtDimensionType></ExtDimensionTypes>')
        for contents in (flags, dimensions, '<ExtDimensionTypes future="true"/>',
                         '<AccountingFlags>unexpected</AccountingFlags>', '<AccountingFlags/><AccountingFlags/>',
                         '<AccountingFlags xml:space="preserve"/>', '<Unknown><AccountingFlags/></Unknown>'):
            with self.subTest(contents=contents):
                self.assertFalse(xml.file_equal(filename, empty, self.accounts(self.account(contents))))
        full = self.accounts(self.account(flags+dimensions))
        nested_flags = full.replace(b'</ExtDimensionType>', b'<AccountingFlags/></ExtDimensionType>')
        self.assertTrue(xml.file_equal(filename, full, nested_flags))
        self.assertFalse(xml.file_equal(filename, nested_flags, nested_flags.replace(b'<AccountingFlags/>', flags.encode())))
        for old, new in ((b'First', b'Second'), (b'true</Turnover>', b'false</Turnover>'),
                         (b'true</Flag>', b'false</Flag>')):
            with self.subTest(old=old):
                self.assertFalse(xml.file_equal(filename, full, full.replace(old,new)))
        for attributes in ('version="99"', 'version="2.21" xml:space="preserve"'):
            self.assertFalse(xml.file_equal(filename, self.accounts(self.account(''), attributes=attributes),
                self.accounts(self.account('<AccountingFlags/>'), attributes=attributes)))


class HelpPageTests(unittest.TestCase):
    def help(self,pages,attributes='version="2.21"'):
        return ('<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '+attributes+'>'+pages+'</Help>').encode()

    def test_unique_language_keys_can_follow_designer_order(self):
        a='<Page>ru</Page>';b='<Page>en</Page>'
        self.assertTrue(xml.file_equal('Help.xml',self.help(a+b),self.help(b+a)))
        self.assertFalse(xml.file_equal('Help.xml',self.help(a+b),self.help(a)))
        self.assertFalse(xml.file_equal('Help.xml',self.help(a+b),self.help(a+b.replace('en','de'))))

    def test_html_template_page_index_can_follow_designer_key_order(self):
        one=self.help('<Page>index</Page><Page>details</Page>')
        two=self.help('<Page>details</Page><Page>index</Page>')
        self.assertTrue(xml.file_equal('CommonTemplates/Page/Ext/Template.xml',one,two))
        self.assertTrue(xml.file_equal('Catalogs/Items/Ext/Help.xml',one,two))
        self.assertFalse(xml.file_equal('CommonTemplates/Page/Ext/Template.xml',one,two.replace(b'details',b'other')))

    def test_duplicate_languages_unknown_children_and_preserved_order_stay_strict(self):
        a='<Page>ru</Page>';b='<Page>en</Page>'
        for one,two in [(a+a+b,b+a+a),(a+'<Other/>','<Other/>'+a),
                        ('<Page value="1">ru</Page>'+b,b+'<Page value="1">ru</Page>')]:
            self.assertFalse(xml.file_equal('Help.xml',self.help(one),self.help(two)))
        for attrs in ('version="99"','version="2.21" xml:space="preserve"'):
            self.assertFalse(xml.file_equal('Help.xml',self.help(a+b,attrs),self.help(b+a,attrs)))
        self.assertFalse(xml.file_equal('page.html',b'<p>one</p>',b'<p>two</p>'))

    def test_designer_fixed_help_doctype_does_not_hide_html_content_or_other_declarations(self):
        name='CommonForms/Main/Ext/Help/en.html';page=b'<html><body>New page</body></html>'
        self.assertTrue(xml.file_equal(name,page,xml.HELP_DOCTYPE+page))
        self.assertTrue(xml.file_equal(name,page,b'\xef\xbb\xbf'+xml.HELP_DOCTYPE+page))
        self.assertFalse(xml.file_equal(name,page,xml.HELP_DOCTYPE+page.replace(b'New',b'Changed')))
        self.assertFalse(xml.file_equal(name,page,b'<!DOCTYPE html>'+page))
        self.assertFalse(xml.file_equal(name,page,xml.HELP_DOCTYPE+xml.HELP_DOCTYPE+page))
        for other in ('page.html','CommonForms/Main/Ext/Help/_files/a.html'):
            self.assertFalse(xml.file_equal(other,page,xml.HELP_DOCTYPE+page))

    def test_designer_template_doctype_preserves_page_and_attachment_contents(self):
        name='CommonTemplates/Page/Ext/Template/index.html';page=b'<html><body>Page</body></html>'
        self.assertTrue(xml.file_equal(name,page,b'\xef\xbb\xbf'+xml.HELP_DOCTYPE+page))
        self.assertFalse(xml.file_equal(name,page,xml.HELP_DOCTYPE+page.replace(b'Page',b'Other')))
        self.assertFalse(xml.file_equal(name,page,b'<!DOCTYPE html>'+page))
        self.assertFalse(xml.file_equal('CommonTemplates/Page/Ext/Template/_files/a.html',page,xml.HELP_DOCTYPE+page))

    def test_template_attachment_url_spelling_is_scoped_to_real_href_and_src_values(self):
        name='CommonTemplates/Page/Ext/Template/index.html'
        page=b'<html><a href="_files/a.bin">Link</a><img src=\'_files/a.png\'/><img src=_files/b.png></html>'
        stored=page.replace(b'_files/',xml.TEMPLATE_FILES.encode())
        self.assertTrue(xml.file_equal(name,page,stored))
        for changed in (stored.replace(b'a.bin',b'other.bin'),stored.replace(b'Link',b'Other'),stored.replace(b'a.png',b'b.png')):
            self.assertFalse(xml.file_equal(name,page,changed))
        for prefix,suffix in ((b'<script>const s=\'<a href="',b'">\';</script>'),
                (b'<!-- <a href="',b'"> -->'),(b'<p>',b'</p>'),(b'<a data-src="',b'">Link</a>'),
                (b'<a href="_files/first" href="',b'">Link</a>')):
            readable=prefix+b'_files/a.bin'+suffix;native=prefix+xml.TEMPLATE_FILES.encode()+b'a.bin'+suffix
            self.assertFalse(xml.file_equal(name,readable,native))
        for path in ('page.html','CommonTemplates/Page/Ext/Template/_files/a.html','Catalogs/A/Ext/Help/en.html'):
            self.assertFalse(xml.file_equal(path,page,stored))


class StyleAssignmentTests(unittest.TestCase):
    def style(self,items,attributes='version="2.21"'):
        return ('<Style xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '+attributes+'>'+items+'</Style>').encode()

    def test_unique_style_assignments_can_follow_native_key_order(self):
        a='<Item name="TextFont"><Font ref="TextFont"/></Item>'
        b='<Item name="FormBackColor"><Color>#FFFFFF</Color></Item>'
        self.assertTrue(xml.file_equal('Style.xml',self.style(a+b),self.style(b+a)))
        self.assertFalse(xml.file_equal('Style.xml',self.style(a+b),self.style(b.replace('#FFFFFF','#000000')+a)))
        self.assertFalse(xml.file_equal('Style.xml',self.style(a+b),self.style(a)))

    def test_duplicates_unknown_items_attributes_and_data_row_order_remain_strict(self):
        a='<Item name="A"><Color>#FFFFFF</Color></Item>';b=a.replace('#FFFFFF','#000000')
        self.assertFalse(xml.file_equal('Style.xml',self.style(a+b),self.style(b+a)))
        for suffix in ('<Unknown/>','text'):
            self.assertFalse(xml.file_equal('Style.xml',self.style(a+suffix),self.style(suffix+a)))
        b=b.replace('name="A"','name="B" future="true"')
        self.assertFalse(xml.file_equal('Style.xml',self.style(a+b),self.style(b+a)))
        b=a.replace('name="A"','name="B"')
        self.assertFalse(xml.file_equal('Style.xml',self.style(a+'text'+b),self.style(b+a+'text')))
        for attributes in ('version="9.99"','version="2.21" xml:space="preserve"','version="2.21" future="ordered"'):
            b=a.replace('name="A"','name="B"')
            self.assertFalse(xml.file_equal('Style.xml',self.style(a+b,attributes),self.style(b+a,attributes)))
        self.assertFalse(xml.file_equal('data.xml',b'<Rows><Row name="A"/><Row name="B"/></Rows>',b'<Rows><Row name="B"/><Row name="A"/></Rows>'))


class EmptyContainerTests(unittest.TestCase):
    def test_empty_command_sections_are_defaults_but_order_and_visibility_values_remain_strict(self):
        prefix='<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
        suffix='</CommandInterface>';empty=(prefix+suffix).encode()
        self.assertTrue(xml.file_equal('CommandInterface.xml',(prefix+'\n<CommandsVisibility/>\n<GroupsOrder/>\n'+suffix).encode(),empty))
        for body in ('<CommandsVisibility future="true"/>','<Unknown/>','<CommandsVisibility>value</CommandsVisibility>',
                '<CommandsVisibility/><CommandsVisibility/>',
                '<CommandsVisibility><Command name="CommonCommand.Run"/></CommandsVisibility>'):
            self.assertFalse(xml.file_equal('CommandInterface.xml',(prefix+body+suffix).encode(),empty))
        body='<CommandsOrder><Command name="CommonCommand.A"/><Command name="CommonCommand.B"/></CommandsOrder>'
        self.assertFalse(xml.file_equal('CommandInterface.xml',(prefix+body+suffix).encode(),(prefix+body.replace('A','X').replace('B','A').replace('X','B')+suffix).encode()))

    def test_textual_standalone_binary_uses_xml_comparison_without_decoding_other_binary_files(self):
        left=b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><UsedItem><Metadata>Catalog.Items</Metadata></UsedItem></StandaloneContent>'
        right=left.replace(b'<StandaloneContent ',b'<s:StandaloneContent xmlns:s="http://v8.1c.ru/8.3/xcf/extrnprops" ').replace(b'</StandaloneContent>',b'</s:StandaloneContent>')
        path='Ext/StandaloneConfigurationContent.bin'
        self.assertTrue(xml.file_equal(path,left,b'\xef\xbb\xbf'+right))
        self.assertTrue(xml.file_equal(path,left,right.replace(b'2.21',b'2.20')))
        self.assertFalse(xml.file_equal(path,left,right.replace(b'Catalog.Items',b'Catalog.Other')))
        self.assertFalse(xml.file_equal('Ext/Package.bin',left,right))
        self.assertFalse(xml.file_equal('data.bin',b'\xff',b'\xfe'))

    def test_standalone_compares_all_references_independently_of_native_list_sorting(self):
        head=b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
        first=b'<UsedItem><Metadata>Catalog.A</Metadata></UsedItem>'
        second=b'<UsedItem><Metadata>Catalog.B</Metadata></UsedItem>'
        tail=b'</StandaloneContent>'
        path='Ext/StandaloneConfigurationContent.bin'
        self.assertTrue(xml.file_equal(path,head+first+second+tail,head+second+first+tail))
        self.assertFalse(xml.file_equal(path,head+first+second+tail,head+second+second+tail))
        self.assertTrue(xml.file_equal(path,head+tail,head+b'\r\n'+tail))
        self.assertFalse(xml.file_equal(path,head+tail,head+b'text'+tail))

    def test_empty_interface_collections_ignore_indent_but_preserve_values_and_space_policy(self):
        ns='http://v8.1c.ru/8.3/xcf/extrnprops'
        for root,body in (('ExchangePlanContent',''),('HomePageWorkArea','<Column>\n </Column>')):
            left=('<'+root+' xmlns="'+ns+'" version="2.21">\n '+body+'</'+root+'>').encode()
            right=left.replace(b'>\n <',b'><')
            self.assertTrue(xml.file_equal('resource.xml',left,right))
            for altered in (left.replace(b'version="2.21"',b'version="9.99"'),
                    left.replace(b'version="2.21"',b'version="2.21" xml:space="preserve"'),left.replace(b'>\n ',b'>value')):
                self.assertFalse(xml.file_equal('resource.xml',altered,right))
        self.assertFalse(xml.file_equal('x.xml',b'<ExchangePlanContent> </ExchangePlanContent>',b'<ExchangePlanContent/>'))

    def metadata(self,content,kind='Document',version='2.21',attributes=''):
        return ('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" version="'+version+'"><'+kind+' uuid="11111111-1111-4111-8111-111111111111" '+attributes+'><Properties><Name>X</Name></Properties>'+content+'</'+kind+'></MetaDataObject>').encode()

    def test_schema_owned_empty_child_collections_can_be_omitted(self):
        self.assertTrue(xml.file_equal('Document.xml',self.metadata('<ChildObjects>\n </ChildObjects>'),self.metadata('')))
        for content in ('<ChildObjects future="true"/>','<ChildObjects>value</ChildObjects>',
                '<ChildObjects><Attribute uuid="x"/></ChildObjects>','<ChildObjects/>text'):
            self.assertFalse(xml.file_equal('Document.xml',self.metadata(content),self.metadata('')))
        for kind in ('Language','UnknownClass'):
            self.assertFalse(xml.file_equal('x.xml',self.metadata('<ChildObjects/>',kind),self.metadata('',kind)))
        self.assertFalse(xml.file_equal('x.xml',self.metadata('<ChildObjects/>',version='9.99'),self.metadata('',version='9.99')))
        self.assertFalse(xml.file_equal('x.xml',self.metadata('<ChildObjects/>',attributes='xml:space="preserve"'),self.metadata('',attributes='xml:space="preserve"')))

    def test_metadata_collection_groups_have_independent_positions(self):
        a='<Catalog>A</Catalog><Catalog>B</Catalog>';b='<PaletteColor>Accent</PaletteColor>'
        left='<ChildObjects>'+a+b+'</ChildObjects>';right='<ChildObjects>'+b+a+'</ChildObjects>'
        self.assertTrue(xml.file_equal('Configuration.xml',self.metadata(left,'Configuration'),self.metadata(right,'Configuration')))
        changed='<ChildObjects>'+b+'<Catalog>B</Catalog><Catalog>A</Catalog></ChildObjects>'
        self.assertFalse(xml.file_equal('Configuration.xml',self.metadata(left,'Configuration'),self.metadata(changed,'Configuration')))
        for attributes in ('xml:space="preserve"','future="ordered"'):
            self.assertFalse(xml.file_equal('Configuration.xml',self.metadata(left,'Configuration',attributes=attributes),self.metadata(right,'Configuration',attributes=attributes)))
        for kind,version in (('Configuration','9.99'),('UnknownClass','2.21')):
            self.assertFalse(xml.file_equal('x.xml',self.metadata(left,kind,version),self.metadata(right,kind,version)))
        bad=left.replace('PaletteColor','UnknownCollection');moved=right.replace('PaletteColor','UnknownCollection')
        self.assertFalse(xml.file_equal('Configuration.xml',self.metadata(bad,'Configuration'),self.metadata(moved,'Configuration')))
        bad=left.replace('<PaletteColor>','<PaletteColor future="ordered">');moved=right.replace('<PaletteColor>','<PaletteColor future="ordered">')
        self.assertFalse(xml.file_equal('Configuration.xml',self.metadata(bad,'Configuration'),self.metadata(moved,'Configuration')))

    def test_pure_stored_reorders_keep_every_other_part_of_the_declaration(self):
        forms=xml.Q+'Form';templates=xml.Q+'Template'
        inline='<Attribute uuid="22222222-2222-4222-8222-222222222222"/>'
        a='<Form>A</Form>';b='<Form>B</Form>';x='<Template>X</Template>';y='<Template>Y</Template>'
        def owner(children):return self.metadata('<ChildObjects>'+children+'</ChildObjects>','Catalog')
        source=owner(a+b+x+y+inline);target=owner(y+b+x+a+inline)
        expected={forms:(['A','B'],['B','A']),templates:(['X','Y'],['Y','X'])}
        self.assertEqual(xml.stored_reorders('Catalog.xml',source,target,{forms,templates}),expected)
        for changed in (owner(y+b+x+a),owner(y+a+x+a+inline),owner(y+b+x+a.replace('>A<','>C<')+inline),
                        target.replace(b'<Name>X</Name>',b'<Name>Y</Name>')):
            self.assertEqual(xml.stored_reorders('Catalog.xml',source,changed,{forms,templates}),{})

    def test_index_container_whitespace_is_not_field_name_or_row_order(self):
        start='<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
        end='</AdditionalIndexes>'
        self.assertTrue(xml.file_equal('AdditionalIndexes.xml',(start+'\n '+end).encode(),(start+end).encode()))
        item='<AdditionalIndex id="x"><IndexedFields>\n </IndexedFields><Name> name </Name></AdditionalIndex>'
        left=(start+item+end).encode();right=(start+item.replace('>\n <','><')+end).encode()
        self.assertTrue(xml.file_equal('AdditionalIndexes.xml',left,right))
        self.assertFalse(xml.file_equal('AdditionalIndexes.xml',left,right.replace(b' name ',b'name')))


class ExchangeContentTests(unittest.TestCase):
    def content(self,items,attributes='version="2.21"'):
        return ('<ExchangePlanContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '+attributes+'>'+items+'</ExchangePlanContent>').encode()

    def test_membership_order_does_not_hide_flags_or_removed_objects(self):
        a='<Item><Metadata>Catalog.A</Metadata><AutoRecord>Allow</AutoRecord></Item>'
        b=a.replace('Catalog.A','Catalog.B')
        self.assertTrue(xml.file_equal('Content.xml',self.content(a+b),self.content(b+a)))
        self.assertFalse(xml.file_equal('Content.xml',self.content(a+b),self.content(b.replace('Allow','Deny')+a)))
        self.assertFalse(xml.file_equal('Content.xml',self.content(a+b),self.content(a)))

    def test_duplicate_members_unknown_fields_and_preserved_space_remain_strict(self):
        a='<Item><Metadata>Catalog.A</Metadata><AutoRecord>Allow</AutoRecord></Item>'
        for b in (a.replace('Allow','Deny'),a.replace('Catalog.A','Catalog.B').replace('<Item>','<Item future="true">'),
                a.replace('Catalog.A','Catalog.B').replace('</Item>','<Future/></Item>'),'<Unknown/>'):
            self.assertFalse(xml.file_equal('Content.xml',self.content(a+b),self.content(b+a)))
        b=a.replace('Catalog.A','Catalog.B')
        for attributes in ('version="9.99"','version="2.21" xml:space="preserve"','version="2.21" future="true"'):
            self.assertFalse(xml.file_equal('Content.xml',self.content(a+b,attributes),self.content(b+a,attributes)))


class RoleRightsOrderTests(unittest.TestCase):
    path='Roles/Test/Ext/Rights.xml'

    def rights(self,objects,*,attributes='',templates=''):
        return ('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            f' xsi:type="Rights" version="2.21"{attributes}>'
            '<setForNewObjects>false</setForNewObjects><setForAttributesByDefault>true</setForAttributesByDefault>'
            '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
            +objects+templates+'</Rights>').encode()

    def test_only_complete_distinct_object_blocks_are_reordered(self):
        a='<object><name>Catalog.A</name><right><name>Read</name><value>true</value></right></object>'
        b='<object><name>Catalog.B</name><right><name>Read</name><value>true</value>'
        b+='<restrictionByCondition><condition>TRUE</condition></restrictionByCondition></right></object>'
        self.assertTrue(xml.file_equal(self.path,self.rights(a+b),self.rights(b+a)))
        self.assertFalse(xml.file_equal('CommonTemplates/Test/Ext/Rights.xml',self.rights(a+b),self.rights(b+a)))
        self.assertFalse(xml.file_equal(self.path,self.rights(a+b),self.rights(b.replace('TRUE','FALSE')+a)))
        self.assertFalse(xml.file_equal(self.path,self.rights(a+b),self.rights(b.replace('<value>true','<value>false')+a)))
        self.assertFalse(xml.file_equal(self.path,self.rights(a+b),self.rights(a)))

    def test_unknown_and_duplicate_object_shapes_stay_strict(self):
        a='<object><name>Catalog.A</name><right><name>Read</name><value>true</value></right></object>'
        b=a.replace('Catalog.A','Catalog.B')
        for ambiguous in (b.replace('Catalog.B','Catalog.A').replace('Read','View'),
                          b.replace('Catalog.B','Catalog.a').replace('Read','View'),
                          b.replace('</object>','<future/></object>'),b.replace('<object>','<object future="1">')):
            with self.subTest(ambiguous=ambiguous):
                self.assertFalse(xml.file_equal(self.path,self.rights(a+ambiguous),self.rights(ambiguous+a)))
        template='<restrictionTemplate><name>One</name><condition>TRUE</condition></restrictionTemplate>'
        self.assertFalse(xml.file_equal(self.path,self.rights(a+b,templates=template),
                                        self.rights(b+a,templates=template.replace('TRUE','FALSE'))))
        preserve=' xml:space="preserve"'
        self.assertFalse(xml.file_equal(self.path,self.rights(a+b,attributes=preserve),self.rights(b+a,attributes=preserve)))


if __name__=='__main__':unittest.main()
