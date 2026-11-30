"""Whole typed template resources, compiled only by the stock ibcmd backend."""
import os,unittest
from pathlib import Path
import test_object_resources as fixtures
import metadata_identifiers,native_metadata as native,object_resources,ibcmd_backend,partial_baseline,xml_namespaces
import test_partial_resources as partial_fixtures
from test_partial_structure_preparation import packet_objects


def schema_xml(*,parameter_type=None):
    # Keep the backend's fixture spelling independent of Git checkout newlines.
    raw=Path(__file__).with_name('fixtures').joinpath('typed_templates/schema.xml').read_text(encoding='utf-8-sig').replace('\n','\r\n').encode('utf-8')
    if parameter_type is None:return raw
    parameter=('\t<parameter>\r\n\t\t<name>Filter</name>\r\n\t\t<valueType>\r\n'
        '\t\t\t<v8:Type xmlns:d4p1="http://v8.1c.ru/8.1/data/enterprise/current-config">d4p1:'+parameter_type+
        '</v8:Type>\r\n\t\t</valueType>\r\n\t\t<value xsi:nil="true"/>\r\n\t\t<useRestriction>false</useRestriction>\r\n\t</parameter>\r\n')
    return raw.replace(b'\t<settingsVariant>',parameter.encode()+b'\t<settingsVariant>')


def spreadsheet_xml():
    return Path(__file__).with_name('fixtures').joinpath('typed_templates/spreadsheet.xml').read_bytes()


def appearance_xml():
    return ('<AppearanceTemplate xmlns="http://v8.1c.ru/8.1/data-composition-system/appearance-template" '
        'xmlns:dcscor="http://v8.1c.ru/8.1/data-composition-system/core" '
        'xmlns:v8ui="http://v8.1c.ru/8.1/data/ui" xmlns:style="http://v8.1c.ru/8.1/data/ui/style" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dcscor:item><dcscor:parameter>ЗаголовокГруппировки</dcscor:parameter><dcscor:value xsi:type="AppearanceTemplateArea">'
        '<item><level>0</level><appearance><dcscor:item><dcscor:parameter>ЦветТекста</dcscor:parameter>'
        '<dcscor:value xsi:type="v8ui:Color">#123456</dcscor:value></dcscor:item></appearance></item>'
        '</dcscor:value></dcscor:item></AppearanceTemplate>').encode('utf-8')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class TemplateResourceTests(unittest.TestCase):
    def setUp(self):
        self.resource=fixtures.ObjectResourceTests();self.resource.setUp();self.addCleanup(self.resource.doCleanups)
        self.life=self.resource.life

    def source(self,kind,raw):
        oid,definition=self.resource.add_object('CommonTemplate','TypedTemplate',[('TemplateType',kind)])
        primary=definition.with_suffix('')/'Ext/Template.xml';primary.parent.mkdir(parents=True);primary.write_bytes(raw)
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'CommonTemplates/TypedTemplate/Ext/Template.xml'

    def test_dcs_whole_query_change_uses_one_native_stream(self):
        oid,primary=self.source('DataCompositionSchema',schema_xml())
        primary.write_bytes(primary.read_bytes().replace('ВЫБРАТЬ 1 КАК Code'.encode(),'ВЫБРАТЬ 2 КАК Code'.encode()))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn(oid,dto['review']['preserved_body_ids'])
        self.assertEqual(packet_objects(dto)[oid][1],self.life.model.image[oid])

    def test_dcs_new_parameter_type_loads_the_catalog_declaration(self):
        oid,primary=self.source('DataCompositionSchema',schema_xml())
        catalog=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        catalog_name=native.val(self.life.case.objects[catalog][0][9])
        primary.write_bytes(schema_xml(parameter_type='CatalogRef.'+catalog_name))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(catalog,dto['review']['compilation_context']['object_ids'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        docs,_,_=packet_objects(dto)[oid]
        self.assertIn(catalog,native.metadata_relations(docs[0][14]))

    def test_dcs_removed_parameter_type_retires_its_native_relation(self):
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=self.source('DataCompositionSchema',schema_xml(parameter_type='CatalogRef.'+name))
        primary.write_bytes(schema_xml());dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid]);docs,_,_=packet_objects(dto)[oid]
        self.assertNotIn(catalog,native.metadata_relations(docs[0][14]))

    def test_dcs_source_inverse_preserves_every_native_document(self):
        self.assert_dcs_inverse(schema_xml())

    def test_dcs_typed_source_inverse_keeps_the_generated_catalog_identity(self):
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        self.assert_dcs_inverse(schema_xml(parameter_type='CatalogRef.'+name))
        self.assertEqual(self.resource.source_view.source_dependencies[self.life.oid],{catalog})

    def assert_dcs_inverse(self,source):
        oid,_=self.source('DataCompositionSchema',source);view=self.resource.source_view
        files={name:(view.frozen/name).read_bytes() for name in view.data['files']}
        proof=object_resources.verify_source(view,oid,files,[oid+'.0'])
        self.assertTrue(proof['compiled_cf'].is_file())
        route=object_resources.routes(object_resources.xml_records(files))[oid+'.0'];raw=view.image[oid+'.0']
        self.assertIn(b'Main',raw)
        self.assertFalse(object_resources.source_values_equal(route,raw,raw.replace(b'Main',b'Side',1)))
        with self.assertRaises(ValueError):object_resources.source_values_equal(route,raw,raw+b'unknown tail')

    def test_dcs_backend_lexical_gate_is_not_bypassed(self):
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'exports back differently'):
            self.source('DataCompositionSchema',schema_xml().replace(b'\r\n',b''))

    def test_dcs_without_a_settings_variant_keeps_the_backend_limit(self):
        raw=schema_xml();start=raw.index(b'\t<settingsVariant>');end=raw.index(b'</settingsVariant>')+len(b'</settingsVariant>')
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'without a settingsVariant'):
            self.source('DataCompositionSchema',raw[:start]+raw[end:])

    def deletion_with_schema(self,*,clear_reference):
        catalog,_=self.life.add_catalog();self.life.promote_locally(self.life.prepare())
        oid,primary=self.source('DataCompositionSchema',schema_xml(parameter_type='CatalogRef.AddressedCatalog'))
        name=primary.relative_to(self.life.working)
        files={path:(self.life.working/path).read_bytes() for path in partial_baseline.scan(self.life.working)}
        root=self.life.root_source();text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        children[:]=[node for node in children if not (node.tag==q+'Catalog' and node.text=='AddressedCatalog')]
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for path,raw in files.items():
            target=self.life.working/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        if clear_reference:(self.life.working/name).write_bytes(schema_xml())
        return catalog,oid

    def test_catalog_deletion_and_dcs_reference_removal_share_one_packet(self):
        catalog,oid=self.deletion_with_schema(clear_reference=True);dto=self.life.prepare()
        self.assertEqual(dto['removed_ids'],[catalog]);self.assertIn(oid,dto['changed_ids'])
        self.assertNotIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_retained_dcs_type_prevents_deleting_its_catalog(self):
        self.deletion_with_schema(clear_reference=False)
        with self.assertRaises(ValueError):self.life.prepare()

    def test_dcs_to_text_retires_the_old_resource_and_its_type_relation(self):
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=self.source('DataCompositionSchema',schema_xml(parameter_type='CatalogRef.'+name))
        definition=self.life.working/'CommonTemplates/TypedTemplate.xml';raw=definition.read_bytes()
        definition.write_bytes(raw.replace(b'<TemplateType>DataCompositionSchema</TemplateType>',b'<TemplateType>TextDocument</TemplateType>'))
        primary.with_suffix('.txt').write_bytes(b'Plain replacement for the whole schema')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertNotIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))
        self.assertIn(primary.relative_to(self.life.working).as_posix(),dto['review']['deleted_files'])

    def test_spreadsheet_whole_cell_change_uses_one_native_stream(self):
        oid,primary=self.source('SpreadsheetDocument',spreadsheet_xml())
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'Changed cell'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn(oid,dto['review']['preserved_body_ids'])

    def test_spreadsheet_source_inverse_preserves_the_complete_payload(self):
        oid,_=self.source('SpreadsheetDocument',spreadsheet_xml());view=self.resource.source_view
        files={name:(view.frozen/name).read_bytes() for name in view.data['files']}
        proof=object_resources.verify_source(view,oid,files,[oid+'.0'])
        self.assertTrue(proof['compiled_cf'].is_file())
        raw=view.image[oid+'.0'];self.assertTrue(raw.startswith(b'MOXCEL'))
        self.assertTrue(object_resources.source_values_equal(dict(codec='Template',path='Template.xml'),raw,raw))
        self.assertIn(b'Original cell',raw)
        with self.assertRaises(ValueError):
            object_resources.source_values_equal(dict(codec='Template',path='Template.xml'),raw,raw.replace(b'Original cell',b'Changed cell'))

    def test_appearance_whole_color_change_uses_one_native_stream(self):
        oid,primary=self.source('DataCompositionAppearanceTemplate',appearance_xml())
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'#ABCDEF'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn(oid,dto['review']['preserved_body_ids'])

    def test_appearance_source_inverse_preserves_every_xml_value(self):
        oid,_=self.source('DataCompositionAppearanceTemplate',appearance_xml());view=self.resource.source_view
        files={name:(view.frozen/name).read_bytes() for name in view.data['files']}
        proof=object_resources.verify_source(view,oid,files,[oid+'.0'])
        self.assertTrue(proof['compiled_cf'].is_file())
        route=object_resources.routes(object_resources.xml_records(files))[oid+'.0'];raw=view.image[oid+'.0']
        self.assertFalse(object_resources.source_values_equal(route,raw,raw.replace(b'#123456',b'#ABCDEF')))
        self.assertFalse(object_resources.source_values_equal(route,raw,raw.replace(b'http://v8.1c.ru/8.1/data/ui',b'urn:other')))

    def appearance_reference_source(self):
        color,definition=self.resource.add_object('StyleItem','TemplateColor',[('Type','Color')])
        raw=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        from xml.etree import ElementTree as E
        tree.set('xmlns:ui','http://v8.1c.ru/8.1/data/ui')
        value=E.SubElement(tree[0].find(self.life.model.inline.q+'Properties'),self.life.model.inline.q+'Value')
        value.set('{http://www.w3.org/2001/XMLSchema-instance}type','ui:Color');value.text='#FFFFFF'
        definition.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.life.promote_locally(self.life.prepare())
        oid,primary=self.source('DataCompositionAppearanceTemplate',appearance_xml())
        return oid,primary,color

    def test_appearance_custom_color_adds_its_style_item_relation(self):
        oid,primary,color=self.appearance_reference_source()
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'style:TemplateColor'))
        dto=self.life.prepare();self.assertIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_appearance_color_removal_retires_its_previous_style_relation(self):
        oid,primary,color=self.appearance_reference_source()
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'style:TemplateColor'))
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,{oid+'.0'})
        primary=self.life.working/'CommonTemplates/TypedTemplate/Ext/Template.xml'
        primary.write_bytes(appearance_xml());dto=self.life.prepare()
        self.assertNotIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_spreadsheet_rows_and_format_are_one_whole_resource_change(self):
        oid,primary=self.source('SpreadsheetDocument',spreadsheet_xml());raw=primary.read_text(encoding='utf-8-sig')
        raw=raw.replace('<width>72</width>','<width>84</width>')
        row='<rowsItem><index>1</index><row><c><c><f>0</f><tl><v8:item><v8:lang>ru</v8:lang><v8:content>Second row</v8:content></v8:item></tl></c></c></row></rowsItem>'
        primary.write_text(raw.replace('<defaultFormatIndex>',row+'<defaultFormatIndex>'),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def deletion_with_appearance_style(self,*,clear_reference):
        oid,primary,color=self.appearance_reference_source()
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'style:TemplateColor'))
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,{oid+'.0'})
        files={path:(self.life.working/path).read_bytes() for path in partial_baseline.scan(self.life.working)}
        root=self.life.root_source();text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        children[:]=[node for node in children if not (node.tag==q+'StyleItem' and node.text=='TemplateColor')]
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for path,raw in files.items():
            target=self.life.working/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        primary=self.life.working/'CommonTemplates/TypedTemplate/Ext/Template.xml'
        if clear_reference:primary.write_bytes(appearance_xml())
        else:
            path=self.life.working/'CommonTemplates/TypedTemplate.xml';raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
            tree[0].find(q+'Properties/'+q+'Comment').text='Metadata edit keeps the style reference'
            path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,color

    def test_style_deletion_and_appearance_reference_removal_share_one_packet(self):
        oid,color=self.deletion_with_appearance_style(clear_reference=True);dto=self.life.prepare()
        self.assertEqual(dto['removed_ids'],[color]);self.assertIn(oid,dto['changed_ids'])
        self.assertNotIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_edited_appearance_with_retained_reference_prevents_style_deletion(self):
        self.deletion_with_appearance_style(clear_reference=False)
        with self.assertRaises(ValueError):self.life.prepare()


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialTemplateResourceTests(unittest.TestCase):
    def setUp(self):
        self.case=partial_fixtures.PartialResourceFamilyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.template=TemplateResourceTests();self.template.resource=self.case.resource;self.template.life=self.case.life
        self.life=self.case.life

    def source(self,raw,*,kind='DataCompositionSchema'):
        oid,path=self.template.source(kind,raw);name=path.relative_to(self.life.working)
        self.case.initialize(oid);return oid,self.case.working/name

    def test_dcs_whole_query_change_preserves_unselected_records_and_promotes(self):
        oid,primary=self.source(schema_xml());primary.write_bytes(primary.read_bytes().replace('ВЫБРАТЬ 1 КАК Code'.encode(),'ВЫБРАТЬ 2 КАК Code'.encode()))
        dto,compiled=self.case.prepare();self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.assertEqual(compiled['compilation_context']['selected_ids'],[]);self.case.advance(dto,compiled)

    def test_dcs_parameter_reference_is_added_and_removed_in_one_partial_basis(self):
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=self.source(schema_xml());primary.write_bytes(schema_xml(parameter_type='CatalogRef.'+name))
        dto,compiled=self.case.prepare();docs,_,_=packet_objects(dto)[oid]
        self.assertIn(catalog,native.metadata_relations(docs[0][14]));self.case.advance(dto,compiled)
        primary.write_bytes(schema_xml());dto,compiled=self.case.prepare();docs,_,_=packet_objects(dto)[oid]
        self.assertNotIn(catalog,native.metadata_relations(docs[0][14]));self.case.advance(dto,compiled)

    def test_spreadsheet_change_preserves_other_records_and_promotes(self):
        oid,primary=self.source(spreadsheet_xml(),kind='SpreadsheetDocument')
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'Partial cell'))
        dto,compiled=self.case.prepare();self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.assertEqual(compiled['compilation_context']['selected_ids'],[]);self.case.advance(dto,compiled)

    def test_appearance_change_preserves_other_records_and_promotes(self):
        oid,primary=self.source(appearance_xml(),kind='DataCompositionAppearanceTemplate')
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'#ABCDEF'))
        dto,compiled=self.case.prepare();self.assertEqual(compiled['changed_records'],[oid+'.0']);self.case.advance(dto,compiled)

    def test_appearance_style_reference_is_added_and_removed_in_one_partial_basis(self):
        oid,path,color=self.template.appearance_reference_source();name=path.relative_to(self.life.working)
        self.case.initialize(oid);primary=self.case.working/name
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'style:TemplateColor'))
        dto,compiled=self.case.prepare();self.assertIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]));self.case.advance(dto,compiled)
        primary.write_bytes(appearance_xml());dto,compiled=self.case.prepare()
        self.assertNotIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]));self.case.advance(dto,compiled)


if __name__=='__main__':unittest.main()
