"""Schema-derived dependency discovery excludes free text and respects namespaces."""
import sys,unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import xml_metadata_references as refs
from crs_tools.metadata import metadata_structure

MD='http://v8.1c.ru/8.3/MDClasses';XR='http://v8.1c.ru/8.3/xcf/readable'
CORE='http://v8.1c.ru/8.1/data/core';CFG='http://v8.1c.ru/8.1/data/enterprise/current-config'
XSI='http://www.w3.org/2001/XMLSchema-instance'


class ReferenceXMLTests(unittest.TestCase):
    def test_graphical_scheme_reads_only_the_subprocess_of_a_route_point(self):
        text=(
            '<GraphicalSchema xmlns="http://v8.1c.ru/8.3/xcf/scheme">'
            '<Items><SubBusinessProcess><Properties><Subprocess>BusinessProcess.Target</Subprocess>'
            '<Title>BusinessProcess.TextOnly</Title></Properties></SubBusinessProcess>'
            '<Decoration><Properties><Subprocess>BusinessProcess.WrongItem</Subprocess></Properties></Decoration>'
            '</Items></GraphicalSchema>'
        )
        self.assertEqual(refs.read(text)[0],{('BusinessProcess.Target','MDObjectRef')})

    def test_graphical_scheme_reads_typed_colors_and_ignores_titles(self):
        text=(
            '<GraphicalSchema xmlns="http://v8.1c.ru/8.3/xcf/scheme" '
            'xmlns:s="http://v8.1c.ru/8.1/data/ui/style">'
            '<BackColor>s:Canvas</BackColor><Items><Switch><Properties>'
            '<Title>s:Literal</Title><TextColor>s:Label</TextColor><Font ref="s:CaptionFont"/>'
            '<Case><backColor>s:Branch</backColor></Case>'
            '</Properties></Switch></Items></GraphicalSchema>'
        )
        references,_=refs.read(text)
        self.assertEqual(references,{('StyleItem.'+name,'OptionalStyleItemReference') for name in
                                    ('Canvas','Label','CaptionFont','Branch')})

    def test_only_a_typed_native_color_uuid_becomes_a_style_reference(self):
        oid='AABBCCDD-1111-4111-8111-111111111111'
        text='<value xmlns:xsi="'+XSI+'" xmlns:ui="http://v8.1c.ru/8.1/data/ui" xsi:type="ui:Color">0:'+oid+'</value>'
        self.assertEqual(refs.read(text),({(oid.lower(),'NativeStyleItemReference')},set()))
        for family in ('Font','Border'):
            self.assertEqual(refs.read(text.replace('ui:Color','ui:'+family)),({(oid.lower(),'NativeStyleItemReference')},set()))
            self.assertEqual(refs.read(text.replace('ui:Color','ui:'+family).replace('>0:'+oid+'</value>',' ref="0:'+oid+'"/>')),({(oid.lower(),'NativeStyleItemReference')},set()))
        for changed in (text.replace('ui:Color','ui:Text'),text.replace('http://v8.1c.ru/8.1/data/ui','urn:other'),text.replace(' xsi:type="ui:Color"','')):
            self.assertEqual(refs.read(changed),(set(),set()))
        with self.assertRaises(ValueError):refs.read(text.replace(oid,'not-a-uuid'))

    def test_command_interface_attributes_groups_subsystems_and_role_visibility_are_dependencies(self):
        ns='http://v8.1c.ru/8.3/xcf/extrnprops'
        text=('<CommandInterface xmlns="'+ns+'" xmlns:r="'+XR+'">'
            '<CommandsVisibility><Command name="Catalog.Items.Command.Run"><Visibility><r:Common>true</r:Common>'
            '<r:Value name="Role.Reader">false</r:Value></Visibility></Command></CommandsVisibility>'
            '<CommandsPlacement><Command name="CommonCommand.Help"><CommandGroup>CommandGroup.Actions</CommandGroup><Placement>Manual</Placement></Command></CommandsPlacement>'
            '<CommandsOrder><Command name="Catalog.Items.StandardCommand.OpenList"><CommandGroup>NavigationPanelOrdinary</CommandGroup></Command></CommandsOrder>'
            '<SubsystemsVisibility><Subsystem name="Subsystem.Main.Tools"><Visibility><r:Value name="Role.Admin">true</r:Value></Visibility></Subsystem></SubsystemsVisibility>'
            '<SubsystemsOrder><Subsystem>Subsystem.Main.Tools</Subsystem></SubsystemsOrder><GroupsOrder><Group>CommandGroup.Actions</Group></GroupsOrder>'
            '<Unknown><Command name="Catalog.Fake"/><r:Value name="Role.Fake">true</r:Value></Unknown></CommandInterface>')
        expected={'Catalog.Items.Command.Run','Role.Reader','CommonCommand.Help','CommandGroup.Actions',
            'Catalog.Items.StandardCommand.OpenList','NavigationPanelOrdinary','Subsystem.Main.Tools','Role.Admin'}
        self.assertEqual(refs.read(text),({(name,'MDObjectRef') for name in expected},set()))
        self.assertEqual(refs.read(text.replace(ns,'urn:other')),(set(),set()))

    def test_form_interface_reads_common_commands_from_both_panels(self):
        text=(f'<Form xmlns="{refs.FORM}" xmlns:r="{XR}"><CommandInterface>'
              '<NavigationPanel><Item><Command>CommonCommand.Открыть</Command></Item></NavigationPanel>'
              '<CommandBar><Item><Command>CommonCommand.Refresh</Command></Item>'
              '<Item><Command>Document.Order.Command.Print</Command><CommandGroup>CommandGroup.Print</CommandGroup>'
              '<Visible><r:Value name="Role.Sales">true</r:Value></Visible></Item>'
              '<Item><Command>Form.Command.Local</Command></Item>'
              '<Item><Command>CommonCommand.Invalid.Tail</Command></Item></CommandBar>'
              '<Unknown><Item><Command>CommonCommand.Ignored</Command></Item></Unknown>'
              '</CommandInterface><ChildItems>'
              '<Button><CommandName>Report.Stock.Command.Open</CommandName></Button>'
              '<Button><CommandName>Catalog.Item.StandardCommand.OpenList</CommandName></Button>'
              '<Button><CommandName>Form.StandardCommand.Open</CommandName></Button>'
              '</ChildItems><Title>CommonCommand.Literal</Title></Form>')
        expected={'CommonCommand.Открыть','CommonCommand.Refresh','Document.Order.Command.Print',
                  'CommandGroup.Print','Report.Stock.Command.Open','Catalog.Item.StandardCommand.OpenList','Role.Sales'}
        self.assertEqual(refs.read(text),({(value,'MDObjectRef') for value in expected},set()))

    def test_external_resource_paths_include_only_declared_membership_and_form_fields(self):
        ns='http://v8.1c.ru/8.3/xcf/extrnprops'
        for root,body,expected in (
                ('ExchangePlanContent','<Item><Metadata>Catalog.Items</Metadata><AutoRecord>Deny</AutoRecord></Item>',{'Catalog.Items'}),
                ('StandaloneContent','<UsedItem><Metadata>Catalog.Items</Metadata></UsedItem><UnusedItem><Metadata>Document.Order</Metadata></UnusedItem>',{'Catalog.Items','Document.Order'}),
                ('HomePageWorkArea','<Column><Item><Form>CommonForm.Home</Form><Height>20</Height></Item></Column>',{'CommonForm.Home'})):
            text='<'+root+' xmlns="'+ns+'">'+body+'<Comment>Catalog.FreeText</Comment><Unknown>'+body+'</Unknown></'+root+'>'
            with self.subTest(root=root):
                self.assertEqual(refs.read(text),({(value,'MDObjectRef') for value in expected},set()))
                self.assertEqual(refs.read(text.replace(ns,'urn:other')),(set(),set()))

    def test_two_column_home_page_reads_forms_and_roles_from_both_columns(self):
        text=('<HomePageWorkArea xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:r="'+XR+'">'
              '<LeftColumn><Item><Form>CommonForm.Left</Form><Visibility><r:Value name="Role.Reader">true</r:Value></Visibility></Item></LeftColumn>'
              '<RightColumn><Item><Form>CommonForm.Right</Form><Visibility><r:Value name="Role.Editor">false</r:Value></Visibility></Item></RightColumn>'
              '</HomePageWorkArea>')
        expected={'CommonForm.Left','CommonForm.Right','Role.Reader','Role.Editor'}
        self.assertEqual(refs.read(text),({(name,'MDObjectRef') for name in expected},set()))

    def test_additional_index_tables_are_paths_but_names_and_field_text_are_not(self):
        text=('<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><AdditionalIndex id="local">'
            '<Name>Catalog.NotAReference</Name><Table>Document.Order.Rows</Table>'
            '<IndexedFields><Field>Catalog.NotAReference</Field></IndexedFields></AdditionalIndex></AdditionalIndexes>')
        self.assertEqual(refs.read(text),({('Document.Order.Rows','MDObjectRef')},set()))
        self.assertEqual(refs.read(text.replace('http://v8.1c.ru/8.3/xcf/extrnprops','urn:other')),(set(),set()))
    def test_reference_fields_and_lists_are_not_comment_or_title_dependencies(self):
        text='<MetaDataObject xmlns="'+MD+'" xmlns:r="'+XR+'"><Configuration><Properties><Name>Config</Name><DefaultLanguage>Language.Ru</DefaultLanguage><DefaultRoles><r:Item>Role.Reader</r:Item></DefaultRoles><Comment>Catalog.DoesNotExist</Comment><Vendor>CommonModule.NotACall</Vendor></Properties></Configuration></MetaDataObject>'
        values,types=refs.read(text)
        self.assertEqual({value for value,_ in values},{'Language.Ru','Role.Reader'});self.assertFalse(types)

    def test_types_and_design_time_values_follow_the_namespace_binding(self):
        text='<Root xmlns:v="'+CORE+'" xmlns:c="'+CFG+'" xmlns:r="'+XR+'" xmlns:xsi="'+XSI+'"><v:Type>c:CatalogRef.Items</v:Type><v:Type xmlns:c="http://www.w3.org/2001/XMLSchema">c:string</v:Type><Value xsi:type="r:DesignTimeRef">Enum.Mode.EnumValue.One</Value></Root>'
        values,types=refs.read(text)
        self.assertEqual(types,{'cfg:CatalogRef.Items'});self.assertEqual(values,{('Enum.Mode.EnumValue.One','DesignTimeRef')})

    def test_owned_form_reference_is_read_from_the_declared_property(self):
        text='<Catalog xmlns="'+MD+'"><Properties><Name>Items</Name><DefaultObjectForm>Catalog.Items.Form.Main</DefaultObjectForm></Properties></Catalog>'
        self.assertEqual(refs.read(text)[0],{('Catalog.Items.Form.Main','MDObjectRef')})

    def test_ui_picture_and_style_references_exclude_literal_text_and_platform_images(self):
        text='<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" xmlns:r="'+XR+'" xmlns:style="http://v8.1c.ru/8.1/data/ui/style"><Title>style:LiteralTitle</Title><Comment>CommonPicture.Literal</Comment><Picture><r:Ref>CommonPicture.Logo</r:Ref></Picture><Picture><r:Ref>StdPicture.Open</r:Ref></Picture><TitleTextColor>style:CorporateColor</TitleTextColor><TitleFont ref="style:CorporateFont"/></Form>'
        values,_=refs.read(text)
        self.assertEqual(values,{('CommonPicture.Logo','PictureReference'),('StyleItem.CorporateColor','OptionalStyleItemReference'),('StyleItem.CorporateFont','OptionalStyleItemReference')})

    def test_commit_matrix_matches_metadata_collections_and_local_sources(self):
        import re
        matrix=Path(__file__).resolve().parents[1]/'docs'/'commit-coverage.md'
        text=matrix.read_text(encoding='utf-8')
        classes=metadata_structure.classes()
        root={'Configuration',*(item['xml_name'] for item in classes['Configuration']['collections'])}
        def rows(title,expected,columns):
            section=text.split('## '+title+'\n',1)[1].split('\n## ',1)[0]
            table=[line.split('|')[1:-1] for line in section.splitlines() if line.startswith('| `')]
            self.assertCountEqual([row[0].strip(' `') for row in table],expected)
            for row in table:
                self.assertEqual(len(row),columns,row[0])
                self.assertTrue(row[-1].strip(),row[0])
            return table
        for row in rows('Корень и верхний уровень',root,7):
            self.assertLessEqual({v.strip() for v in row[1:-1]},{'С','П','Н','—','н/п'},row[0])
        rows('Дочерние и внешние классы',classes.keys()-root,3)
        sources={path for path in re.findall(r'\]\(([^ )#]+)',text) if '://' not in path}
        self.assertEqual(sorted(path for path in sources if not (matrix.parent/path).is_file()),[])

    def test_schema_has_all_mapped_classes_and_pinned_source(self):
        schema=refs.schema();self.assertEqual(set(schema['classes']),set(metadata_structure.classes()))
        md=next(row for row in schema['schemas'] if row['namespace']==MD)
        import json
        source=json.loads(Path(metadata_structure.__file__).with_name('metadata_structure_221.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(md['sha256'],source['source']['sha256'])

    def test_entities_and_unbound_qnames_fail(self):
        for value in ('<!DOCTYPE Root><Root/>','<Root xmlns:v="'+CORE+'"><v:Type>missing:Type</v:Type></Root>'):
            with self.assertRaises(ValueError):refs.read(value)

    def test_role_object_paths_exclude_right_names_and_restriction_text(self):
        text=('<Rights xmlns="http://v8.1c.ru/8.2/roles"><object>'
            '<name>Catalog.Items.StandardAttribute.Description</name>'
            '<right><name>Catalog.NotARightReference</name><restrictionByCondition>'
            '<condition>CommonForm.NotAReference</condition></restrictionByCondition></right></object>'
            '<object><name>Catalog.Items.Form.Main</name></object>'
            '<template><name>Document.NotAReference</name></template></Rights>')
        expected={('Catalog.Items.StandardAttribute.Description','MDObjectRef'),('Catalog.Items.Form.Main','MDObjectRef')}
        self.assertEqual(refs.read(text),(expected,set()))
        self.assertEqual(refs.read(text.replace('http://v8.1c.ru/8.2/roles','urn:other')),(set(),set()))

    def test_style_item_names_and_values_follow_only_the_style_resource_structure(self):
        text=('<Style xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:s="http://v8.1c.ru/8.1/data/ui/style">'
            '<Item name="StyleItem.Accent"><Color>s:OtherColor</Color><Font ref="s:CorporateFont"/></Item>'
            '<Comment>StyleItem.FreeText</Comment><Unknown><Item name="StyleItem.NotAReference"/></Unknown></Style>')
        expected={('StyleItem.Accent','MDObjectRef'),('StyleItem.OtherColor','OptionalStyleItemReference'),
            ('StyleItem.CorporateFont','OptionalStyleItemReference')}
        self.assertEqual(refs.read(text),(expected,set()))
        self.assertEqual(refs.read(text.replace('http://v8.1c.ru/8.3/xcf/extrnprops','urn:other')),(set(),set()))
        self.assertEqual(refs.read(text.replace('s:OtherColor','s:StyleItem.OtherColor')),(expected,set()))


if __name__=='__main__':unittest.main()
