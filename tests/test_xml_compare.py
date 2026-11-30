"""Known compiler default elision must not hide actual or ambiguous changes."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/Сериализация'))
import xml_compare as xml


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


if __name__=='__main__':unittest.main()
