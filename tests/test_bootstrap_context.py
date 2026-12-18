"""Compilation contexts retain selected files and only required declarations."""
import copy,sys,tempfile,unittest,uuid
from unittest.mock import patch
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import bootstrap_context as context
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits

MD='http://v8.1c.ru/8.3/MDClasses';XR='http://v8.1c.ru/8.3/xcf/readable';Q='{'+MD+'}'


class BootstrapContextTests(unittest.TestCase):
    def test_changed_collection_does_not_require_an_unavailable_child_of_another_class(self):
        cls=ids.class_id('CommonForm');virtual=copy.deepcopy(self.data)
        del virtual['objects'][self.catalog];virtual['objects'][self.unused]['definition']=None
        raw=(self.frozen/'Configuration.xml').read_bytes().replace(b'<Catalog>Items</Catalog>',b'')
        files,proof=context.build(virtual,self.frozen,{self.root_id},{'Configuration.xml':raw},preserve_classes={self.root_id:[cls]})
        self.assertNotIn(self.unused,proof['object_ids']);self.assertNotIn(b'Unused',files['Configuration.xml'])
        self.assertEqual(proof['preserved_classes'],{self.root_id:[cls]})
        with self.assertRaisesRegex(ValueError,'collections differ'):
            context.build(virtual,self.frozen,{self.root_id},{'Configuration.xml':raw.replace(b'<CommonForm>Unused</CommonForm>',b'')},preserve_classes={self.root_id:[cls]})

    def test_same_name_with_a_new_uuid_cannot_preserve_the_class(self):
        virtual=copy.deepcopy(self.data);new=str(uuid.uuid4());virtual['objects'][new]=virtual['objects'].pop(self.unused)
        structure=dict(data=virtual,files={'Configuration.xml':(self.frozen/'Configuration.xml').read_bytes()},plan=dict(new_ids=[new]))
        classes=context.unchanged_classes(self.data,self.frozen,structure,{self.root_id})[self.root_id]
        self.assertNotIn(ids.class_id('CommonForm'),classes);self.assertIn(ids.class_id('Catalog'),classes)

    def test_contextual_common_attribute_preserves_active_exclusion_and_its_condition(self):
        opaque=self.define('Catalog','Opaque','Catalogs/Opaque.xml',self.root_id)
        self.data['objects'][opaque]['definition']=None
        later=self.define('Catalog','Later','Catalogs/Later.xml',self.root_id)
        selected='Catalogs/Items.xml'
        self.put(selected,(self.frozen/selected).read_bytes().replace(b'</Properties>',
            b'<Owners><r:Item>Catalog.Later</r:Item></Owners></Properties>'),self.catalog)
        condition=self.define('CommonAttribute','Separation','CommonAttributes/Separation.xml',self.root_id)
        path='CommonAttributes/Shared.xml'
        shared=self.define('CommonAttribute','Shared',path,self.root_id,
            '<Content><r:Item><r:Metadata>Catalog.Items</r:Metadata><r:Use>DontUse</r:Use><r:ConditionalSeparation/></r:Item>'
            '<r:Item><r:Metadata>Catalog.Later</r:Metadata><r:Use>Use</r:Use>'
            '<r:ConditionalSeparation>CommonAttribute.Separation</r:ConditionalSeparation></r:Item>'
            '<r:Item><r:Metadata>Catalog.Opaque</r:Metadata><r:Use>Use</r:Use><r:ConditionalSeparation/></r:Item></Content>')
        source=(self.frozen/path).read_bytes()
        files,proof=context.build(self.data,self.frozen,{self.catalog},{},owners={shared})
        rows=E.fromstring(files[path]).findall('.//'+Q+'Content/{'+XR+'}Item')
        self.assertEqual([(row.findtext('{'+XR+'}Metadata'),row.findtext('{'+XR+'}Use')) for row in rows],
                         [('Catalog.Items','DontUse'),('Catalog.Later','Use')])
        self.assertTrue({condition,later}<=set(proof['object_ids']))
        self.assertNotIn(opaque,proof['object_ids'])
        self.assertEqual((self.frozen/path).read_bytes(),source)
        with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference: Catalog.Opaque'):
            context.build(self.data,self.frozen,{shared},{path:source})

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.frozen=self.root/'frozen';self.frozen.mkdir();self.data=dict(objects={},files={})
        self.root_id=self.define('Configuration','Config','Configuration.xml','00000000-0000-0000-0000-000000000000',
            '<DefaultLanguage>Language.Ru</DefaultLanguage>','<Catalog>Items</Catalog><Language>Ru</Language><CommonForm>Unused</CommonForm>')
        self.catalog=self.define('Catalog','Items','Catalogs/Items.xml',self.root_id)
        self.language=self.define('Language','Ru','Languages/Ru.xml',self.root_id)
        self.unused=self.define('CommonForm','Unused','CommonForms/Unused.xml',self.root_id)

    def define(self,kind,name,path,parent,props='',children='',runtime=None,internal=''):
        oid=str(uuid.uuid4());raw=('<MetaDataObject xmlns="'+MD+'" xmlns:r="'+XR+'" xmlns:v="http://v8.1c.ru/8.1/data/core" xmlns:c="http://v8.1c.ru/8.1/data/enterprise/current-config" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><'+kind+' uuid="'+oid+'">'+internal+'<Properties><Name>'+name+'</Name>'+props+'</Properties><ChildObjects>'+children+'</ChildObjects></'+kind+'></MetaDataObject>').encode()
        self.put(path,raw,oid);self.data['objects'][oid]=dict(parent_id=parent,class_id=ids.class_id(runtime or kind),definition=dict(kind=kind,name=name,path=path))
        if parent in self.data['objects']:
            name_path=self.data['objects'][parent]['definition']['path'];text=(self.frozen/name_path).read_bytes()
            item=('<'+kind+'>'+name+'</'+kind+'>').encode()
            if item not in text:self.put(name_path,text.replace(b'</ChildObjects>',item+b'</ChildObjects>'),parent)
        return oid

    def put(self,path,raw,oid):
        file=self.frozen/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(raw)
        self.data['files'][path]=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[oid])

    def build(self):
        return context.build(self.data,self.frozen,{self.catalog},{'Catalogs/Items.xml':(self.frozen/'Catalogs/Items.xml').read_bytes()})

    def test_native_color_reference_requires_the_exact_style_item_declaration(self):
        color=self.define('StyleItem','Accent','StyleItems/Accent.xml',self.root_id,'<Type>Color</Type>')
        primary='CommonTemplates/Appearance/Ext/Template.xml'
        raw=('<AppearanceTemplate xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:ui="http://v8.1c.ru/8.1/data/ui">'
            '<value xsi:type="ui:Color">0:'+color+'</value></AppearanceTemplate>').encode()
        submitted={'Catalogs/Items.xml':(self.frozen/'Catalogs/Items.xml').read_bytes(),primary:raw}
        _,proof=context.build(self.data,self.frozen,{self.catalog},submitted)
        self.assertIn(color,proof['object_ids'])
        submitted[primary]=raw.replace(color.encode(),self.catalog.encode())
        with self.assertRaisesRegex(ValueError,'Unresolved native StyleItem'):context.build(self.data,self.frozen,{self.catalog},submitted)

    def test_unavailable_unrelated_declaration_is_pruned_without_reading_it(self):
        self.data['objects'][self.unused]['definition']=None
        files,proof=self.build();self.assertEqual(set(proof['object_ids']),{self.root_id,self.catalog,self.language})
        children=E.fromstring(files['Configuration.xml'])[0].find(Q+'ChildObjects')
        self.assertEqual([(child.tag,child.text) for child in children],[(Q+'Catalog','Items'),(Q+'Language','Ru')])
        self.assertIn(b'<CommonForm>Unused</CommonForm>',(self.frozen/'Configuration.xml').read_bytes())
        self.assertEqual(files['Catalogs/Items.xml'],(self.frozen/'Catalogs/Items.xml').read_bytes())

    def test_qualified_external_type_ignores_a_stale_same_named_declaration_in_another_source(self):
        expected=self.define('ExternalDataSource','SourceA','ExternalDataSources/SourceA.xml',self.root_id)
        unrelated=self.define('ExternalDataSource','SourceB','ExternalDataSources/SourceB.xml',self.root_id)
        prefix='ExternalDataSourceTableRef.'
        path='ExternalDataSources/SourceA/Tables/Shared.xml'
        alias=prefix+'SourceA.Shared'
        internal='<InternalInfo><r:GeneratedType name="'+alias+'"/></InternalInfo>'
        target=self.define('Table','Shared',path,expected,internal=internal)
        other='ExternalDataSources/SourceB/Tables/Shared.xml'
        self.define('Table','Shared',other,unrelated,internal=internal.replace('SourceA','SourceB'))
        # The unrelated declaration has changed since the coherent export.
        (self.frozen/other).write_bytes(b'<changed/>')
        main='Catalogs/Items.xml'
        raw=(self.frozen/main).read_bytes().replace(
            b'</Properties>',('<v:Type>c:'+alias+'</v:Type></Properties>').encode())
        files,proof=context.build(self.data,self.frozen,{self.catalog},{main:raw})
        self.assertIn(target,proof['object_ids'])
        self.assertIn(path,files)
        self.assertNotIn(unrelated,proof['object_ids'])
        self.assertNotIn(other,files)

    def test_resource_owner_is_context_and_submitted_unchanged_declaration_does_not_restore_children(self):
        self.data['objects'][self.unused]['definition']=None
        submitted={'Configuration.xml':(self.frozen/'Configuration.xml').read_bytes()}
        files,proof=context.build(self.data,self.frozen,set(),submitted,owners={self.root_id})
        self.assertEqual(set(proof['object_ids']),{self.root_id,self.language})
        self.assertEqual(proof['selected_ids'],[]);self.assertEqual(proof['owner_ids'],[self.root_id])
        children=E.fromstring(files['Configuration.xml'])[0].find(Q+'ChildObjects')
        self.assertEqual([(child.tag,child.text) for child in children],[(Q+'Language','Ru')])
        self.assertIn(b'<CommonForm>Unused</CommonForm>',submitted['Configuration.xml'])

    def test_root_resource_requires_a_native_registration_for_its_context_child(self):
        self.data['root_id']=self.root_id
        self.data['objects'][self.root_id]['definition']=None
        primary='Ext/HomePageWorkArea.xml'
        submitted={primary:b'<HomePageWorkArea xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><Column><Item><Form>CommonForm.Unused</Form></Item></Column></HomePageWorkArea>'}
        feature=ids.group_id('General')
        class_id=ids.class_id('CommonForm')
        collections={ids.class_id('Catalog'):[self.catalog]}
        with patch('crs_tools.metadata.native_configuration_reader.contained_objects',return_value={feature:str(uuid.uuid4())}), \
             patch('crs_tools.metadata.native_configuration_reader.stored_collections',return_value=collections):
            refused=self.root/'refused'
            with self.assertRaisesRegex(ValueError,'Required context child is not registered'):
                context.write_root_resource_context(refused,self.data,self.frozen,b'{0}','8.5.1.1529',submitted,with_dependencies=True)
            self.assertFalse(refused.exists())
            collections[class_id]=[self.unused]
            output=self.root/'context'
            context.write_root_resource_context(output,self.data,self.frozen,b'{0}','8.5.1.1529',submitted,with_dependencies=True)
        root=E.parse(output/'Configuration.xml').getroot()[0]
        self.assertEqual([(child.tag,child.text) for child in root.find(Q+'ChildObjects')],[(Q+'CommonForm','Unused')])
        self.assertTrue((output/'CommonForms/Unused.xml').is_file())
        self.assertFalse((output/'Catalogs/Items.xml').exists())
        self.assertIsNone(self.data['objects'][self.root_id]['definition'])

    def test_command_context_prunes_subsystem_content_only_for_context_owners(self):
        hidden=self.define('FilterCriterion','Hidden','FilterCriteria/Hidden.xml',self.root_id)
        self.data['objects'][hidden]['definition']=None
        path='Subsystems/Main.xml'
        subsystem=self.define('Subsystem','Main',path,self.root_id,
            '<Content><r:Item xsi:type="r:MDObjectRef">FilterCriterion.Hidden</r:Item></Content>')
        self.define('Subsystem','Child','Subsystems/Main/Subsystems/Child.xml',subsystem)
        source=(self.frozen/path).read_bytes()
        primary='Ext/CommandInterface.xml'
        submitted={primary:b'<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><SubsystemsOrder><Subsystem>Subsystem.Main</Subsystem></SubsystemsOrder></CommandInterface>'}
        with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference'):
            context.build(self.data,self.frozen,set(),submitted)
        files,_=context.build(self.data,self.frozen,set(),submitted,project_subsystems=True)
        self.assertEqual((self.frozen/path).read_bytes(),source)
        self.assertEqual(E.fromstring(files[path])[0].get('uuid'),subsystem)
        self.assertFalse(len(E.fromstring(files[path])[0].find(Q+'Properties/'+Q+'Content')))
        self.assertEqual(files[primary],submitted[primary])
        with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference'):
            context.build(self.data,self.frozen,{subsystem},submitted,project_subsystems=True)

    def test_selected_body_is_preserved_whole_when_resource_owners_are_supplied(self):
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Name>',b'</Name><Comment>Changed</Comment>')
        files,proof=context.build(self.data,self.frozen,{self.catalog},{path:raw},owners={self.catalog})
        self.assertEqual(files[path],raw);self.assertEqual(proof['selected_ids'],[self.catalog])

    def test_selected_owner_keeps_every_stored_child_and_runtime_form_alias(self):
        text=(self.frozen/'Catalogs/Items.xml').read_bytes().replace(b'<ChildObjects>',b'<ChildObjects><Form>Main</Form>')
        self.put('Catalogs/Items.xml',text,self.catalog)
        form=self.define('Form','Main','Catalogs/Items/Forms/Main.xml',self.catalog,runtime='CatalogForm')
        files,proof=self.build();self.assertIn(form,proof['object_ids']);self.assertIn('Catalogs/Items/Forms/Main.xml',files)

    def test_selected_owner_can_prune_unchanged_unavailable_children_for_native_preservation(self):
        self.data['objects'][self.unused]['definition']=None
        raw=(self.frozen/'Configuration.xml').read_bytes().replace(b'</Name>',b'</Name><Comment>Changed</Comment>')
        files,proof=context.build(self.data,self.frozen,{self.root_id},{'Configuration.xml':raw},preserve_children={self.root_id})
        self.assertEqual(proof['preserved_children'],[self.root_id])
        self.assertEqual(set(proof['object_ids']),{self.root_id,self.language})
        self.assertNotIn(b'<CommonForm>Unused</CommonForm>',files['Configuration.xml'])
        self.assertEqual(E.fromstring(files['Configuration.xml']).findtext('.//'+Q+'Comment'),'Changed')
        self.assertIn(b'<CommonForm>Unused</CommonForm>',raw)

    def test_preservation_rejects_addition_removal_rename_and_order_change(self):
        self.define('Catalog','Other','Catalogs/Other.xml',self.root_id)
        raw=(self.frozen/'Configuration.xml').read_bytes()
        targets=[raw.replace(b'<Catalog>Items</Catalog>',b''),raw.replace(b'Items</Catalog>',b'Renamed</Catalog>'),
            raw.replace(b'</ChildObjects>',b'<Catalog>New</Catalog></ChildObjects>'),
            raw.replace(b'<Catalog>Items</Catalog>',b'').replace(b'<Catalog>Other</Catalog>',b'<Catalog>Other</Catalog><Catalog>Items</Catalog>')]
        for target in targets:
            with self.subTest(target=target),self.assertRaisesRegex(ValueError,'collections differ'):
                context.build(self.data,self.frozen,{self.root_id},{'Configuration.xml':target},preserve_children={self.root_id})

    def test_preserved_owner_still_requires_referenced_child_declaration(self):
        self.data['objects'][self.language]['definition']=None
        raw=(self.frozen/'Configuration.xml').read_bytes()
        with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference'):
            context.build(self.data,self.frozen,{self.root_id},{'Configuration.xml':raw},preserve_children={self.root_id})

    def test_preservation_cannot_be_enabled_for_unselected_context_owner(self):
        with self.assertRaisesRegex(ValueError,'selected owner'):
            context.build(self.data,self.frozen,{self.catalog},{},preserve_children={self.root_id})

    def test_context_ancestor_keeps_selected_child_and_discards_an_unneeded_sibling(self):
        text=(self.frozen/'Catalogs/Items.xml').read_bytes().replace(b'<ChildObjects>',b'<ChildObjects><Form>Main</Form><Form>Other</Form>')
        self.put('Catalogs/Items.xml',text,self.catalog)
        form=self.define('Form','Main','Catalogs/Items/Forms/Main.xml',self.catalog,runtime='CatalogForm')
        other=self.define('Form','Other','Catalogs/Items/Forms/Other.xml',self.catalog,runtime='CatalogForm')
        files,proof=context.build(self.data,self.frozen,{form},{'Catalogs/Items/Forms/Main.xml':(self.frozen/'Catalogs/Items/Forms/Main.xml').read_bytes()})
        self.assertNotIn(other,proof['object_ids']);self.assertIn(b'Main',files['Catalogs/Items.xml']);self.assertNotIn(b'Other',files['Catalogs/Items.xml'])

    def test_required_unavailable_declaration_fails_without_publishing_context(self):
        self.data['objects'][self.language]['definition']=None
        with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference'):
            context.prepare(self.data,self.frozen,{self.catalog},{},self.root/'output')
        self.assertFalse((self.root/'output').exists())

    def test_metadata_reference_in_comment_does_not_include_an_unrelated_form(self):
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Name>',b'</Name><Comment>CommonForm.Unused</Comment>')
        self.put(path,raw,self.catalog);_,proof=self.build();self.assertNotIn(self.unused,proof['object_ids'])

    def test_type_alias_closure_loads_actual_generated_declaration(self):
        enum=self.define('Enum','Mode','Enums/Mode.xml',self.root_id,internal='<InternalInfo><r:GeneratedType name="EnumRef.Mode" category="Ref"><r:TypeId>'+str(uuid.uuid4())+'</r:TypeId><r:ValueId>'+str(uuid.uuid4())+'</r:ValueId></r:GeneratedType></InternalInfo>')
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Properties>',b'<Type><v:Type>c:EnumRef.Mode</v:Type></Type></Properties>')
        self.put(path,raw,self.catalog);_,proof=self.build();self.assertIn(enum,proof['object_ids'])

    def test_changed_frozen_declaration_does_not_publish_an_empty_context(self):
        (self.frozen/'Languages/Ru.xml').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Changed or unsafe'):context.prepare(self.data,self.frozen,{self.catalog},{},self.root/'output')
        self.assertFalse((self.root/'output').exists())

    def test_required_predefined_resource_and_its_type_dependency_are_included(self):
        other=self.define('Catalog','Other','Catalogs/Other.xml',self.root_id)
        enum=self.define('Enum','Mode','Enums/Mode.xml',self.root_id)
        resource='Catalogs/Other/Ext/Predefined.xml';raw=('<Items xmlns:r="'+XR+'" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><Value xsi:type="r:DesignTimeRef">Enum.Mode.EnumValue.One</Value></Items>').encode()
        self.put(resource,raw,other);self.data['entries']={other+'.1c':dict(outputs=[resource])}
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Properties>',b'<FillValue xsi:type="r:DesignTimeRef">Catalog.Other.SomeValue</FillValue></Properties>')
        self.put(path,raw,self.catalog);files,proof=self.build()
        self.assertEqual(files[resource],(self.frozen/resource).read_bytes());self.assertIn(enum,proof['object_ids'])

    def test_missing_predefined_resource_is_not_replaced_with_an_empty_value(self):
        self.define('Catalog','Other','Catalogs/Other.xml',self.root_id)
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Properties>',b'<FillValue xsi:type="r:DesignTimeRef">Catalog.Other.SomeValue</FillValue></Properties>')
        self.put(path,raw,self.catalog)
        with self.assertRaisesRegex(ValueError,'resource is unavailable'):self.build()

    def predefined_reference(self):
        resource='Catalogs/Items/Ext/Predefined.xml';self.put(resource,b'<Items/>',self.catalog)
        self.data['entries']={self.catalog+'.1c':dict(outputs=[resource])}
        path='Catalogs/Items.xml';raw=(self.frozen/path).read_bytes().replace(b'</Properties>',b'<FillValue xsi:type="r:DesignTimeRef">Catalog.Items.SomeValue</FillValue></Properties>')
        self.put(path,raw,self.catalog);return resource

    def test_selected_owner_reads_unsubmitted_predefined_resource_as_context(self):
        resource=self.predefined_reference();files,_=self.build();self.assertEqual(files[resource],b'<Items/>')

    def test_submitted_whole_predefined_resource_replaces_old_context_without_loading_it(self):
        resource=self.predefined_reference();(self.frozen/resource).unlink()
        submitted={'Catalogs/Items.xml':(self.frozen/'Catalogs/Items.xml').read_bytes(),resource:b'<Items></Items>'}
        files,_=context.build(self.data,self.frozen,{self.catalog},submitted)
        self.assertEqual(files[resource],submitted[resource])

    def test_known_xml_binary_resource_includes_dependencies_but_other_binary_files_are_opaque(self):
        other=self.define('Catalog','Other','Catalogs/Other.xml',self.root_id)
        raw=b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><UsedItem><Metadata>Catalog.Other</Metadata></UsedItem></StandaloneContent>'
        submitted={'Catalogs/Items.xml':(self.frozen/'Catalogs/Items.xml').read_bytes(),'Ext/StandaloneConfigurationContent.bin':raw}
        _,proof=context.build(self.data,self.frozen,{self.catalog},submitted);self.assertIn(other,proof['object_ids'])
        submitted['data.bin']=submitted.pop('Ext/StandaloneConfigurationContent.bin')
        _,proof=context.build(self.data,self.frozen,{self.catalog},submitted);self.assertNotIn(other,proof['object_ids'])

    def test_standalone_priority_selects_its_only_referenced_declaration(self):
        other=self.define('Catalog','Other','Catalogs/Other.xml',self.root_id)
        raw=(b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
             b'<PriorityItem><Metadata>Catalog.Other</Metadata><Priority>LocalServer</Priority></PriorityItem></StandaloneContent>')
        _,proof=context.build(self.data,self.frozen,set(),{'Ext/StandaloneConfigurationContent.bin':raw})
        self.assertIn(other,proof['object_ids'])

    def test_known_xml_binary_file_cannot_hide_another_format(self):
        with self.assertRaisesRegex(ValueError,'Unexpected XML format'):
            context.build(self.data,self.frozen,{self.catalog},{'Ext/StandaloneConfigurationContent.bin':b'<Unknown/>'})

    def test_oversized_context_is_rejected_before_reading_or_publishing_files(self):
        path='Configuration.xml';self.data['files'][path]['bytes']=1024*1024
        read_bytes=Path.read_bytes
        def bounded_read(file):
            if file==self.frozen/path:raise AssertionError('Oversized file was read')
            return read_bytes(file)
        with resource_limits.scope(dict(export_file_bytes=1024)),patch.object(Path,'read_bytes',bounded_read):
            with self.assertRaisesRegex(ValueError,'exceeds export limits'):
                context.prepare(self.data,self.frozen,{self.catalog},{},self.root/'output')
        self.assertFalse((self.root/'output').exists())


if __name__=='__main__':unittest.main()
