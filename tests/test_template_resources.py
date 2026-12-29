"""Whole typed template resources, compiled only by the stock ibcmd backend."""
import base64,os,unittest
from pathlib import Path
from uuid import UUID,uuid4
from xml.etree import ElementTree as ET
import test_object_resources as fixtures
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.changes import object_resources
from crs_tools.build import ibcmd_backend
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.formats import xml_namespaces
from crs_tools.build import configuration_commit
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.formats import schema_content
from crs_tools.changes import serialization_context
from crs_tools.exports import spreadsheet_template_export as empty_formats
from crs_tools.changes import xml_compare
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


def schema_style_xml():
    raw=schema_xml()
    start=raw.index(b'<dcsset:settings ')
    end=raw.index(b'/>',start)
    rule=(
        '\r\n\t\t\t<dcsset:conditionalAppearance>\r\n'
        '\t\t\t\t<dcsset:item>\r\n'
        '\t\t\t\t\t<dcsset:selection/>\r\n'
        '\t\t\t\t\t<dcsset:filter/>\r\n'
        '\t\t\t\t\t<dcsset:appearance>\r\n'
        '\t\t\t\t\t\t<dcscor:item xsi:type="dcsset:SettingsParameterValue">\r\n'
        '\t\t\t\t\t\t\t<dcscor:parameter>ЦветТекста</dcscor:parameter>\r\n'
        '\t\t\t\t\t\t\t<dcscor:value xsi:type="v8ui:Color">style:TemplateColor</dcscor:value>\r\n'
        '\t\t\t\t\t\t</dcscor:item>\r\n'
        '\t\t\t\t\t</dcsset:appearance>\r\n'
        '\t\t\t\t</dcsset:item>\r\n'
        '\t\t\t</dcsset:conditionalAppearance>\r\n\t\t</dcsset:settings>'
    ).encode()
    return raw[:end]+b'>'+rule+raw[end+2:]


def spreadsheet_xml():
    return Path(__file__).with_name('fixtures').joinpath('typed_templates/spreadsheet.xml').read_bytes()


def empty_format_spreadsheet():
    text = spreadsheet_xml().decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    for tag in ('defaultFormatIndex','format'):
        root.remove(root.find(empty_formats.Q+tag))
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


class EmptySpreadsheetProjectionTests(unittest.TestCase):
    def test_temporary_format_must_be_unreferenced(self):
        source = b'<document xmlns="http://v8.1c.ru/8.2/data/spreadsheet"><format><width>72</width></format>'
        for tag in (b'f', b'formatIndex', b'defaultFormatIndex'):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, 'refers to a temporary format'):
                empty_formats.restore(source+b'<'+tag+b'>1</'+tag+b'></document>')
        restored = ET.fromstring(empty_formats.restore(source+b'<f>0</f></document>'))
        self.assertIsNone(restored.find(empty_formats.Q+'format'))
        with self.assertRaisesRegex(ValueError, 'different temporary format'):
            empty_formats.restore(source.replace(b'72',b'73')+b'</document>')

    def test_only_the_default_unformatted_row_matches_omission(self):
        path = 'CommonTemplates/Table/Ext/Template.xml'
        root = '<document xmlns="'+empty_formats.Q[1:-1]+'">'
        blank = '<rowsItem><index>0</index><row><empty>true</empty></row></rowsItem>'
        tail = '<height>82</height><vgRows>82</vgRows></document>'
        omitted, materialized = (root+tail).encode(), (root+blank+tail).encode()
        self.assertTrue(xml_compare.file_equal(path, omitted, materialized))
        for variant in (blank.replace('>0<','>1<'), blank.replace('true','false'),
                        blank.replace('</row>', '<f>0</f></row>'), blank*2):
            self.assertFalse(xml_compare.file_equal(path, omitted, (root+variant+tail).encode()))
        self.assertFalse(xml_compare.file_equal(path, omitted, materialized.replace(b'82',b'81',1)))
        self.assertFalse(xml_compare.file_equal('Other.xml', omitted, materialized))
        self.assertFalse(xml_compare.file_equal(path, omitted.replace(b'</document>',b'<format/></document>'),
            materialized.replace(b'</document>',b'<format/></document>')))


def replace_html_with_spreadsheet(definition,primary):
    raw=definition.read_bytes()
    before=b'<TemplateType>HTMLDocument</TemplateType>'
    if before not in raw:raise AssertionError('Expected source HTML template')
    definition.write_bytes(raw.replace(before,b'<TemplateType>SpreadsheetDocument</TemplateType>'))
    primary.write_bytes(spreadsheet_xml())


def appearance_xml():
    return ('<AppearanceTemplate xmlns="http://v8.1c.ru/8.1/data-composition-system/appearance-template" '
        'xmlns:dcscor="http://v8.1c.ru/8.1/data-composition-system/core" '
        'xmlns:v8ui="http://v8.1c.ru/8.1/data/ui" xmlns:style="http://v8.1c.ru/8.1/data/ui/style" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dcscor:item><dcscor:parameter>ЗаголовокГруппировки</dcscor:parameter><dcscor:value xsi:type="AppearanceTemplateArea">'
        '<item><level>0</level><appearance><dcscor:item><dcscor:parameter>ЦветТекста</dcscor:parameter>'
        '<dcscor:value xsi:type="v8ui:Color">#123456</dcscor:value></dcscor:item></appearance></item>'
        '</dcscor:value></dcscor:item></AppearanceTemplate>').encode('utf-8')


def assert_template_style_retarget(test,dto,image,prior,oid,old,new,*,changed=False,appearance=True):
    docs,body,streams=packet_objects(dto)[oid]
    key=oid+'.0'
    test.assertEqual(body,image[oid])
    expected=native.metadata_relations(prior[14])
    test.assertEqual(expected.pop(old),0)
    expected[new]=0
    test.assertEqual(native.metadata_relations(docs[0][14]),expected)
    old_version=serialization_context.external_versions(prior[11])[key]
    packed,=(base64.b64decode(native.val(value),validate=True) for name,value in zip(docs[0][11][1::2],docs[0][11][2::2])
             if native.val(name)==key)
    test.assertEqual(len(packed),20)
    version=str(UUID(bytes_le=packed[:16]))
    if changed:
        test.assertNotEqual(version,old_version)
        test.assertEqual(set(streams),{key})
        styles={'TemplateColor':new} if appearance else None
        test.assertEqual(schema_content.references(streams[key],appearance=appearance,styles=styles),{new})
    else:
        test.assertEqual(version,old_version)
        test.assertFalse(streams)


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

    def test_historical_schema_rows_reject_rewritten_query(self):
        from crs_tools import ibcmd
        from crs_tools.build import row_audit
        from crs_tools.workspace import historical_schema

        initial = self.life.working
        oid, _ = self.source('DataCompositionSchema', schema_xml())
        view = self.resource.source_view
        files = {name:(view.frozen/name).read_bytes() for name in view.data['files']}
        key = oid+'.0'
        route = object_resources.routes(object_resources.xml_records(files))[key]
        record = dict(path='CommonTemplates/TypedTemplate.xml', kind='CommonTemplate', name='TypedTemplate')
        config = (initial/'Configuration.xml').read_bytes()
        root = ET.fromstring(config)[0].get('uuid')
        inputs = {'Configuration.xml':row_audit.restricted_root(config,root,[record])}
        options = dict(compiler=dict(backend='ibcmd',executable=os.environ['CRS_IBCMD_TEST_EXE']))
        with ibcmd.Driver(options,base_free=True) as driver:
            def verify():
                return historical_schema.verify(driver,'8.5.1.1529',inputs,record,route,key,view.image[key],files)
            self.assertTrue(verify())
            path = route['path']
            files[path] = files[path].replace('ВЫБРАТЬ 1 КАК Code'.encode(),'ВЫБРАТЬ 2 КАК Code'.encode())
            with self.assertRaisesRegex(ValueError,'Native DCS differs in schema'):
                verify()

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
        self.assert_dcs_inverse(schema_xml().replace(b'\r\n',b''))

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

    def test_addressed_spreadsheet_edit_preserves_the_empty_format_table(self):
        oid, primary = self.source('SpreadsheetDocument', empty_format_spreadsheet())
        key = oid+'.0'
        original = self.life.model.image[key]
        self.assertIsNotNone(empty_formats.format_slot(original))
        projected = empty_formats.project(original)[0]
        self.assertIsNone(empty_formats.project(projected))
        altered_palette = original.replace(b'{-3}', b'{-4}')
        self.assertNotEqual(altered_palette, original)
        self.assertIsNone(empty_formats.project(altered_palette))
        current_palette = original.replace(b'{3,3,\r\n{-1}\r\n}', b'{4,3,{-1},3}').replace(
            b'{3,3,\r\n{-3}\r\n}', b'{4,3,{-3},3}')
        self.assertIn(b'{4,3,{-1},3}', current_palette)
        self.assertIsNotNone(empty_formats.format_slot(current_palette))
        self.assertIsNone(empty_formats.format_slot(current_palette.replace(b'{4,3,{-3},3}', b'{3,3,{-3}}')))
        self.assertIsNone(empty_formats.format_slot(current_palette.replace(b'{-3},3}', b'{-3},4}')))
        primary.write_bytes(primary.read_bytes().replace(b'Original cell', b'Changed unformatted cell'))
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [oid])
        _, body, streams = packet_objects(result)[oid]
        self.assertEqual(body, self.life.model.image[oid])
        self.assertEqual(set(streams), {key})
        self.assertIn(b'Changed unformatted cell', streams[key])
        self.assertIsNotNone(empty_formats.format_slot(streams[key]))

    def test_addressed_unformatted_spreadsheet_can_clear_its_last_row(self):
        oid, primary = self.source('SpreadsheetDocument', empty_format_spreadsheet())
        text = primary.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        row, = root.findall(empty_formats.Q+'rowsItem')
        root.remove(row)
        primary.write_text(xml_namespaces.render(root, text, scopes), encoding='utf-8')
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [oid])
        _, body, streams = packet_objects(result)[oid]
        self.assertEqual(body, self.life.model.image[oid])
        self.assertEqual(set(streams), {oid+'.0'})
        self.assertIsNotNone(empty_formats.format_slot(streams[oid+'.0']))
        self.assertNotIn(b'Original cell', streams[oid+'.0'])

    def test_addressed_template_change_with_the_same_xml_path_checks_obsolete_files(self):
        oid,primary=self.resource.html_template_source(with_attachment=True)
        definition=self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']
        replace_html_with_spreadsheet(definition,primary)
        folder=primary.with_suffix('')
        attachment=folder/'_files/a.bin'
        original=attachment.read_bytes()
        attachment.write_bytes(b'changed obsolete attachment')
        with self.assertRaisesRegex(ValueError,'Obsolete resource representation has competing local edits.*a.bin'):
            self.life.prepare()
        attachment.write_bytes(original)
        dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(set(dto['review']['deleted_files']),
                         {path.relative_to(self.life.working).as_posix() for path in (folder/'index.html',attachment)})
        _,_,streams=packet_objects(dto)[oid]
        self.assertEqual(set(streams),{oid+'.0'})
        self.assertTrue(streams[oid+'.0'].startswith(b'MOXCEL'))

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

    def style_item_source(self):
        color,definition=self.resource.add_object('StyleItem','TemplateColor',[('Type','Color')])
        raw=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        from xml.etree import ElementTree as E
        tree.set('xmlns:ui','http://v8.1c.ru/8.1/data/ui')
        value=E.SubElement(tree[0].find(self.life.model.inline.q+'Properties'),self.life.model.inline.q+'Value')
        value.set('{http://www.w3.org/2001/XMLSchema-instance}type','ui:Color');value.text='#FFFFFF'
        definition.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.life.promote_locally(self.life.prepare())
        return color

    def schema_with_custom_color(self):
        color=self.style_item_source()
        oid,_=self.source('DataCompositionSchema',schema_style_xml())
        self.assertIn(color,schema_content.references(self.life.model.image[oid+'.0']))
        return oid,color

    def appearance_reference_source(self,owner=None):
        color=self.style_item_source()
        if owner is not None:
            view=self.resource.source_resource(owner,set())
            parent=self.life.working/view.data['objects'][owner]['definition']['path']
            raw=parent.read_text(encoding='utf-8-sig')
            root,scopes=xml_namespaces.parse(raw)
            q=self.life.model.inline.q
            ET.SubElement(root[0].find(q+'ChildObjects'),q+'Template').text='TypedTemplate'
            parent.write_text(xml_namespaces.render(root,raw,scopes),encoding='utf-8')
            oid=str(uuid4())
            declaration=ET.Element(q+'MetaDataObject',version='2.21')
            template=ET.SubElement(declaration,q+'Template',uuid=oid)
            properties=ET.SubElement(template,q+'Properties')
            for name,value in (('Name','TypedTemplate'),('Synonym',None),('Comment',None),
                               ('TemplateType','DataCompositionAppearanceTemplate')):
                ET.SubElement(properties,q+name).text=value
            path=parent.with_suffix('')/'Templates'/'TypedTemplate.xml'
            primary=path.with_suffix('')/'Ext'/'Template.xml'
            primary.parent.mkdir(parents=True)
            path.write_bytes(ET.tostring(declaration,encoding='utf-8'))
            primary.write_bytes(appearance_xml())
            self.life.promote_locally(self.life.prepare())
            view=self.resource.source_resource(oid,{oid+'.0'})
            return oid,self.life.working/view.data['entries'][oid+'.0']['outputs'][0],color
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

    def appearance_with_custom_color(self,*,direct=False,owner=None):
        oid,primary,color=self.appearance_reference_source(owner)
        reference='0:'+color if direct else 'style:TemplateColor'
        primary.write_bytes(primary.read_bytes().replace(b'#123456',reference.encode()))
        self.life.promote_locally(self.life.prepare())
        return oid,color

    def style_item_replacement(self,color):
        view=self.resource.source_resource(color,set())
        path=view.data['objects'][color]['definition']['path']
        original=(view.frozen/path).read_bytes()
        self.life.root_source()
        replacement=str(uuid4())
        declaration=self.life.working/path
        declaration.parent.mkdir(parents=True,exist_ok=True)
        declaration.write_bytes(original.replace(color.encode(),replacement.encode(),1))
        return replacement

    def test_addressed_appearance_rebinds_without_writing_the_stream(self):
        oid,color=self.appearance_with_custom_color()
        replacement=self.style_item_replacement(color)
        image=self.life.model.image
        prior=self.life.case.objects[oid][0]
        root=native.val(prior[3])
        dto=self.life.prepare()
        self.assertEqual(set(dto['changed_ids']),{root,oid})
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[color])
        assert_template_style_retarget(self,dto,image,prior,oid,color,replacement)

    def test_addressed_owned_appearance_rebinds_without_rewriting_its_owner(self):
        owner=self.life.oid
        oid,color=self.appearance_with_custom_color(owner=owner)
        replacement=self.style_item_replacement(color)
        prior=self.life.case.objects[oid][0]
        dto=self.life.prepare()
        self.assertNotIn(owner,dto['changed_ids'])
        assert_template_style_retarget(self,dto,self.life.model.image,prior,oid,color,replacement)

    def test_addressed_appearance_with_edited_xml_writes_the_compiled_stream(self):
        oid,color=self.appearance_with_custom_color()
        key=oid+'.0'
        view=self.resource.source_resource(oid,{key})
        files={name:(view.frozen/name).read_bytes() for name,row in view.data['files'].items() if row['owner_ids']==[oid]}
        replacement=self.style_item_replacement(color)
        for name,raw in files.items():
            path=self.life.working/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw.replace(b'<level>0</level>',b'<level>1</level>') if name.endswith('/Ext/Template.xml') else raw)
        dto=self.life.prepare()
        assert_template_style_retarget(self,dto,self.life.model.image,self.life.case.objects[oid][0],oid,color,replacement,changed=True)
        self.assertIn(b'<level>1</level>',packet_objects(dto)[oid][2][key])

    def test_retained_appearance_direct_style_id_still_blocks_deletion(self):
        oid,color=self.appearance_with_custom_color(direct=True)
        self.assertIn(color,schema_content.references(self.life.model.image[oid+'.0'],appearance=True))
        self.style_item_replacement(color)
        with self.assertRaisesRegex(ValueError,'Final partial graph references deleted metadata: '+oid):
            self.life.prepare()

    def test_addressed_schema_recompiles_an_unsubmitted_named_style(self):
        oid,color=self.schema_with_custom_color()
        replacement=self.style_item_replacement(color)
        dto=self.life.prepare()
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[color])
        assert_template_style_retarget(self,dto,self.life.model.image,self.life.case.objects[oid][0],
                                       oid,color,replacement,changed=True,appearance=False)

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

    def test_empty_format_spreadsheet_prepares_from_partial_and_complete_baselines(self):
        oid, primary = self.source(empty_format_spreadsheet(), kind='SpreadsheetDocument')
        relative = primary.relative_to(self.case.working)
        primary.write_bytes(primary.read_bytes().replace(b'Original cell', b'Partial unformatted cell'))
        result, compiled = self.case.prepare()
        key = oid+'.0'
        self.assertEqual(compiled['changed_records'], [key])
        self.case.advance(result, compiled)
        state, source = self.case.cache.load_state()
        basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(self.case.cache.directory),
            generation=state['generation'], executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-empty-formats')))
        working = Path(basis['working_directory'])
        target = working/relative
        edited = target.read_bytes().replace(b'Partial unformatted cell', b'Complete unformatted cell')
        self.assertNotEqual(target.read_bytes(), edited)
        target.write_bytes(edited)
        request = dict(context=self.case.ctx, repository_id=state['repository_id'], repository='fixture',
            platform=state['platform'], repository_version=state['repository_version'],
            repository_version_after=state['repository_version'], directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd', executable=self.life.request['executable'], base_cf=str(source)))
        plan, _ = configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            complete = configuration_commit.compile_configuration(request, compiler,
                cache_source=(self.case.cache, state['generation']))
            self.assertEqual({name for name in compiler.after if name not in {key,'versions'}
                              and compiler.after[name] != compiler.before[name]}, set())
            self.assertNotEqual(repository_cache.versions(compiler.before['versions'])[key],
                                repository_cache.versions(compiler.after['versions'])[key])
        for packet, expected in ((result, b'Partial unformatted cell'), (complete, b'Complete unformatted cell')):
            self.assertEqual(packet['changed_ids'], [oid])
            _, body, streams = packet_objects(packet)[oid]
            self.assertEqual(body, self.life.model.image[oid])
            self.assertEqual(set(streams), {key})
            self.assertIn(expected, streams[key])
            self.assertIsNotNone(empty_formats.format_slot(streams[key]))

    def test_template_rename_and_kind_change_do_not_relocate_obsolete_attachments(self):
        from types import SimpleNamespace
        from unittest import mock
        from crs_tools.changes import partial_refresh
        import test_partial_rename

        oid,source=self.case.resource.html_template_source(with_attachment=True,attachment_name='a.xml')
        name=source.relative_to(self.life.working)
        self.case.initialize(oid)
        work=self.case.working
        old_primary=work/name
        obsolete={path.relative_to(work).as_posix() for path in old_primary.with_suffix('').rglob('*') if path.is_file()}
        helper=test_partial_rename.PartialRenameTests()
        helper.case=SimpleNamespace(cache=self.case.cache,basis=self.case.basis,coverage=self.case.coverage,working=work)
        old_definition,definition=helper.rename(oid,'RenamedSpreadsheet',keep_old=True)
        primary=definition.with_suffix('')/'Ext/Template.xml'
        replace_html_with_spreadsheet(definition,primary)

        dto,compiled=self.case.prepare(stored=True)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(compiled['added_records'],[])
        self.assertEqual(compiled['removed_records'],[])
        self.assertTrue(obsolete <= set(compiled['deleted_files']))
        self.assertEqual(set(packet_objects(dto)[oid][2]),{oid+'.0'})
        copied=primary.with_suffix('')/'_files/a.xml'
        original=copied.read_bytes()
        plan=partial_refresh.plan

        def verify_cleanup(*args,**kwargs):
            copied.write_bytes(b'local edit after preparation')
            try:
                with self.assertRaisesRegex(partial_refresh.WorkspaceConflict,'RenamedSpreadsheet.*a.xml'):
                    plan(*args,**kwargs)
            finally:
                copied.write_bytes(original)
            return plan(*args,**kwargs)

        with mock.patch.object(partial_refresh,'plan',side_effect=verify_cleanup) as cleanup:
            self.case.advance(dto,compiled)
        cleanup.assert_called_once()
        self.assertFalse(old_definition.exists() or old_primary.exists())
        self.assertFalse(any(path.is_file() for path in primary.with_suffix('').rglob('*')))
        self.assertEqual(self.case.coverage['entries'][oid+'.0']['outputs'],[primary.relative_to(work).as_posix()])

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

    def test_partial_appearance_rebinds_without_a_working_template_file(self):
        oid,color=self.template.appearance_with_custom_color()
        self.check_partial_style_replacement(oid,color,appearance=True)

    def test_partial_schema_recompiles_without_a_working_template_file(self):
        oid,color=self.template.schema_with_custom_color()
        self.check_partial_style_replacement(oid,color,appearance=False)

    def check_partial_style_replacement(self,oid,color,*,appearance):
        root=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][3])==native.ZERO)
        self.case.initialize(root)
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id'],object_ids=[color]))
        replacement=str(uuid4())
        definition=self.case.working/self.case.coverage['objects'][color]['definition']['path']
        definition.write_bytes(definition.read_bytes().replace(color.encode(),replacement.encode(),1))
        path,=self.case.coverage['entries'][oid+'.0']['outputs']
        self.assertFalse((self.case.working/path).exists())
        dto,compiled=self.case.prepare(stored=True)
        assert_template_style_retarget(self,dto,self.life.model.image,self.life.case.objects[oid][0],
                                       oid,color,replacement,changed=not appearance,appearance=appearance)
        self.assertEqual(oid+'.0' in compiled['changed_records'],not appearance)
        self.case.advance(dto,compiled)
        self.assertIn(replacement,self.case.coverage['objects'])
        self.assertNotIn(color,self.case.coverage['objects'])

    def test_complete_appearance_rebinds_without_changing_the_cf_record(self):
        oid,color=self.template.appearance_with_custom_color()
        self.check_complete_style_replacement(oid,color,appearance=True)

    def test_complete_schema_recompiles_the_named_style(self):
        oid,color=self.template.schema_with_custom_color()
        self.check_complete_style_replacement(oid,color,appearance=False)

    def check_complete_style_replacement(self,oid,color,*,appearance):
        self.case.initialize(oid)
        state,source=self.case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.case.cache.directory),
            generation=state['generation'],executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-appearance-style')))
        working=Path(basis['working_directory'])
        definition=working/'StyleItems/TemplateColor.xml'
        replacement=str(uuid4())
        definition.write_bytes(definition.read_bytes().replace(color.encode(),replacement.encode(),1))
        request=dict(context=self.case.ctx,repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],
            repository_version_after=state['repository_version'],directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd',executable=self.life.request['executable'],base_cf=str(source)))
        plan,_=configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            dto=configuration_commit.compile_configuration(request,compiler,cache_source=(self.case.cache,state['generation']))
            self.assertEqual(compiler.before[oid+'.0']==compiler.after[oid+'.0'],appearance)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[color])
        assert_template_style_retarget(self,dto,self.life.model.image,self.life.case.objects[oid][0],
                                       oid,color,replacement,changed=not appearance,appearance=appearance)


if __name__=='__main__':unittest.main()
