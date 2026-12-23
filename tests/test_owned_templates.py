"""Owned templates use one lifecycle across schema-declared parent classes."""
import json,os,subprocess,unittest,uuid
from pathlib import Path
from xml.etree import ElementTree as E
from unittest.mock import patch
import test_template_resources as fixtures
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.metadata import metadata_identifiers, metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.exports import object_xml_changes
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects
from crs_tools.workspace import partial_workspace


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class OwnedTemplateTests(unittest.TestCase):
    def setUp(self):
        self.template=fixtures.TemplateResourceTests();self.template.setUp();self.addCleanup(self.template.doCleanups)
        self.resource=self.template.resource;self.life=self.template.life

    def create(self,parent_kind='Catalog',template_type='TextDocument',payload=b'Original owned text',*,name='OwnedTemplate'):
        parent=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id(parent_kind))
        self.resource.source_resource(parent,set());view=self.resource.source_view;definition=view.data['objects'][parent]['definition']
        owner=self.life.working/definition['path'];oid,primary=self.write_template(owner,parent_kind,template_type,payload,name=name)
        dto=self.life.prepare();self.assertEqual(dto['new_ids'],[oid]);self.assertEqual(dto['changed_ids'],[parent])
        self.assertEqual(native.val(packet_objects(dto)[oid][0][0][3]),parent)
        relative=primary.relative_to(self.life.working)
        self.life.promote_locally(dto);self.resource.source_resource(oid,{oid+'.0'})
        return parent,oid,self.life.working/relative

    def write_template(self,owner,parent_kind,template_type,payload,*,name='OwnedTemplate'):
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        if children is None:children=E.SubElement(tree[0],q+'ChildObjects')
        E.SubElement(children,q+'Template').text=name
        order=[row['xml_name'] for row in metadata_structure.profile(parent_kind)['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        oid=str(uuid.uuid4());wrapper=E.Element(q+'MetaDataObject',dict(version='2.21'))
        node=E.SubElement(wrapper,q+'Template',dict(uuid=oid));props=E.SubElement(node,q+'Properties')
        for prop,value in [('Name',name),('Synonym',None),('Comment',None),('TemplateType',template_type)]:E.SubElement(props,q+prop).text=value
        path=owner.with_suffix('')/('Templates/'+name+'.xml');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(E.tostring(wrapper,encoding='utf-8'))
        suffix={'TextDocument':'.txt','BinaryData':'.bin'}.get(template_type,'.xml')
        primary=path.with_suffix('')/('Ext/Template'+suffix);primary.parent.mkdir(parents=True);primary.write_bytes(payload)
        return oid,primary

    def add_owner(self,kind):
        oid,_=self.write_owner(kind);self.life.promote_locally(self.life.prepare())
        return oid

    def write_owner(self,kind):
        properties=[('UseStandardCommands','true'),('DefaultForm',None),('AuxiliaryForm',None)]
        if kind=='Report':properties.extend((name,None) for name in ('MainDataCompositionSchema','DefaultSettingsForm','AuxiliarySettingsForm','DefaultVariantForm','AuxiliaryVariantForm','VariantsStorage','SettingsStorage'))
        properties.extend([('IncludeHelpInContents','false'),('ExtendedPresentation',None),('Explanation',None)])
        name='TemplateOwner'+kind;oid,path=self.resource.add_object(kind,name,properties)
        tree=E.fromstring(path.read_bytes());q=self.life.model.inline.q;xr='{http://v8.1c.ru/8.3/xcf/readable}'
        info=E.Element(q+'InternalInfo');tree[0].insert(0,info)
        for category in ('Object','Manager'):
            generated=E.SubElement(info,xr+'GeneratedType',name=kind+category+'.'+name,category=category)
            for key in ('TypeId','ValueId'):E.SubElement(generated,xr+key).text=str(uuid.uuid4())
        path.write_bytes(E.tostring(tree,encoding='utf-8'))
        return oid,path

    def test_report_spreadsheet_template_uses_the_general_owner_path(self):
        self.add_owner('Report');_,oid,primary=self.create('Report','SpreadsheetDocument',fixtures.spreadsheet_xml())
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'Report cell'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def test_data_processor_binary_template_uses_the_general_owner_path(self):
        self.add_owner('DataProcessor');_,oid,primary=self.create('DataProcessor','BinaryData',b'\x00\xffbinary content')
        primary.write_bytes(b'\x00\xffchanged content');dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid]);self.assertEqual(set(packet_objects(dto)[oid][2]),{oid+'.0'})
        self.life.promote_locally(dto);self.resource.source_resource(oid,{oid+'.0'})
        self.assertEqual(next(self.life.working.rglob('Template.bin')).read_bytes(),b'\x00\xffchanged content')

    def test_unselected_sibling_template_stream_is_not_read_or_rewritten(self):
        _,first,_=self.create();_,second,other=self.create(name='OtherTemplate')
        self.native_preserved={other.relative_to(self.life.working).as_posix():other.read_bytes()}
        self.resource.source_resource(first,{first+'.0'})
        self.assertIn(second,self.resource.source_view.image)
        self.assertNotIn(second+'.0',self.resource.source_view.image)
        next(self.life.working.rglob('Template.txt')).write_bytes(b'Changed first template')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[first]);self.assertNotIn(second,packet_objects(dto))

    def test_owned_appearance_adds_and_retires_a_style_item_relation(self):
        _,_,color=self.template.appearance_reference_source()
        _,oid,primary=self.create('Catalog','DataCompositionAppearanceTemplate',fixtures.appearance_xml())
        primary.write_bytes(primary.read_bytes().replace(b'#123456',b'style:TemplateColor'))
        dto=self.life.prepare();self.assertIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))
        self.life.promote_locally(dto);self.resource.source_resource(oid,{oid+'.0'})
        next(self.life.working.rglob('Template.xml')).write_bytes(fixtures.appearance_xml())
        dto=self.life.prepare();self.assertNotIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_catalog_text_template_creation_and_whole_file_change(self):
        parent,oid,_=self.create();primary=next(self.life.working.rglob('Template.txt'))
        primary.write_bytes(b'Changed whole owned text');dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid]);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertEqual(native.val(packet_objects(dto)[oid][0][0][3]),parent)

    @patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete CF read is forbidden'))
    def test_document_spreadsheet_template_changes_without_the_parent_streams(self,_read_cf):
        parent,oid,_=self.create('Document','SpreadsheetDocument',fixtures.spreadsheet_xml())
        self.assertFalse(any(name.startswith(parent+'.') for name in self.resource.source_view.image))
        primary=next(self.life.working.rglob('Template.xml'));primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'Owned cell'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def test_exchange_plan_dcs_template_changes_as_a_whole_resource(self):
        _,oid,_=self.create('ExchangePlan','DataCompositionSchema',fixtures.schema_xml())
        primary=next(self.life.working.rglob('Template.xml'));primary.write_bytes(primary.read_bytes().replace('ВЫБРАТЬ 1 КАК Code'.encode(),'ВЫБРАТЬ 2 КАК Code'.encode()))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    @patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete CF read is forbidden'))
    def test_owned_dcs_adds_and_retires_a_proven_reference(self,_read_cf):
        _,oid,primary=self.create('Document','DataCompositionSchema',fixtures.schema_xml())
        catalog=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        name=native.val(self.life.case.objects[catalog][0][9])
        primary.write_bytes(fixtures.schema_xml(parameter_type='CatalogRef.'+name))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(catalog,dto['review']['compilation_context']['object_ids'])
        self.assertIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))
        self.life.promote_locally(dto);self.resource.source_resource(oid,{oid+'.0'})
        primary=next(self.life.working.rglob('Template.xml'))
        primary.write_bytes(fixtures.schema_xml());dto=self.life.prepare()
        self.assertNotIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def test_parent_collection_removal_deletes_only_the_owned_template(self):
        parent,oid,_=self.create();self.resource.source_resource(parent,set())
        path=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        children.remove(next(node for node in children if node.tag==q+'Template' and node.text=='OwnedTemplate'))
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['removed_ids'],[oid]);self.assertEqual(set(packet_objects(dto)),{parent})
        self.assertEqual(dto['new_ids'],[])

    def test_rename_preserves_template_uuid_and_native_stream_version(self):
        parent,oid,primary=self.create();old_work=self.life.working
        child=next(old_work.rglob('OwnedTemplate.xml'));child_raw=child.read_bytes();payload=primary.read_bytes()
        self.resource.source_resource(parent,set());owner=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        owner.write_text(owner.read_text(encoding='utf-8-sig').replace('>OwnedTemplate<','>RenamedTemplate<'),encoding='utf-8')
        target=self.life.working/child.relative_to(old_work).as_posix().replace('/OwnedTemplate.xml','/RenamedTemplate.xml')
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(child_raw.replace(b'>OwnedTemplate<',b'>RenamedTemplate<'))
        resource=target.with_suffix('')/'Ext/Template.txt';resource.parent.mkdir(parents=True);resource.write_bytes(payload)
        dto=self.life.prepare();self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(native.val(packet_objects(dto)[oid][0][0][9]),'RenamedTemplate')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==oid))

    def test_source_export_does_not_return_parent_or_sibling_resources(self):
        parent,oid,_=self.create('Document','SpreadsheetDocument',fixtures.spreadsheet_xml())
        view=self.resource.source_view
        self.assertNotIn(parent,{owner for row in view.data['files'].values() for owner in row['owner_ids']})
        self.assertTrue(all('/Templates/OwnedTemplate' in name for name in view.data['files']))

    def test_unknown_compiler_discovery_error_is_not_admitted(self):
        _,oid,_=self.create();run=object_xml_changes.subprocess.run
        family='source_asset.discovery.metadata_decode_miss.family'
        def compiler(args,**kwargs):
            result=run(args,**kwargs)
            if args[1]=='mssql-dump-config' and result.returncode==0:
                report=json.loads(result.stdout.decode('utf-8-sig'));coverage=report['tables'][0]['source_assets']
                rows=coverage['affected_assets']
                owner,=[row for row in rows if row['source_row_id']==oid]
                self.assertEqual(owner['code'],family)
                mutate(coverage,owner)
                return subprocess.CompletedProcess(args,0,json.dumps(report).encode(),result.stderr)
            return result
        cases={
            'unknown':lambda report,row:row.update(code='unknown.error'),
            'duplicate':lambda report,row:report['affected_assets'].append(dict(row)),
            'extra':lambda report,row:report['affected_assets'].append(dict(row,code='unknown.error')),
            'classification':lambda report,row:row.update(classification='unexpected'),
            'count':lambda report,row:report['reasons'].update({family:2}),
        }
        for case,mutate in cases.items():
            with self.subTest(case=case), patch.object(object_xml_changes.subprocess,'run',side_effect=compiler):
                with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'declaration'):
                    self.resource.source_resource(oid,{oid+'.0'})

    def test_exporter_must_emit_the_proven_template_declaration(self):
        _,oid,_=self.create();run=object_xml_changes.subprocess.run
        export=Driver.export_configuration;omitted=[]
        def compiler(args,**kwargs):
            result=run(args,**kwargs)
            if args[1:3]==['objects','export'] and result.returncode==0:
                report=json.loads(result.stdout.decode('utf-8-sig'))
                before=report['objects'][0]['written']
                after=[name for name in before if not name.replace('\\','/').endswith('/Templates/OwnedTemplate.xml')]
                if after!=before:
                    omitted.append(True);report['objects'][0]['written']=after
                    return subprocess.CompletedProcess(args,0,json.dumps(report).encode(),result.stderr)
            return result
        def fragment(driver,source,target,platform,**kwargs):
            report=export(driver,source,target,platform,**kwargs)
            if source.name!='fragment.cf':return report
            for row in report['export']['storage']['entries']:
                if row['logical_key']!=oid or not row['outputs']:continue
                name,=row['outputs'];(target/name).unlink()
                row.update(disposition='opaque',outputs=[]);report['export']['files_written']-=1
                omitted.append(True)
            return report
        with patch.object(object_xml_changes.subprocess,'run',side_effect=compiler), \
             patch.object(Driver,'export_configuration',fragment):
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,
                'omitted a proven owned template declaration|did not support every selected record'):
                self.resource.source_resource(oid,{oid+'.0'})
        self.assertTrue(omitted)

    def test_parent_selector_requires_native_collection_membership(self):
        _,oid,_=self.create();view=self.resource.source_view
        frames={key:docs[0] for key,docs in view.objects.items()}
        with patch.object(object_xml_changes.object_view_context,'plan',return_value=dict(collections=[])):
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'absent from its native parent collection'):
                object_xml_changes.owned_template_parent(view.image,frames,oid,self.life.request['platform'])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialOwnedTemplateTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.partial_fixtures.PartialResourceFamilyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.owned=OwnedTemplateTests();self.owned.resource=self.case.resource;self.owned.life=self.case.life
        self.life=self.case.life

    def source(self,kind,raw,parent='Catalog'):
        _,oid,path=self.owned.create(parent,kind,raw);name=path.relative_to(self.life.working)
        self.case.initialize(oid);return oid,self.case.working/name

    def test_owned_spreadsheet_resource_preserves_unselected_records_and_promotes(self):
        oid,primary=self.source('SpreadsheetDocument',fixtures.spreadsheet_xml(),parent='Document')
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'Partial owned cell'))
        dto,compiled=self.case.prepare();self.assertEqual(compiled['changed_records'],[oid+'.0']);self.case.advance(dto,compiled)

    def test_owned_dcs_reference_is_added_and_removed_in_the_partial_basis(self):
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=self.source('DataCompositionSchema',fixtures.schema_xml(),parent='Document')
        primary.write_bytes(fixtures.schema_xml(parameter_type='CatalogRef.'+name))
        dto,compiled=self.case.prepare();self.assertIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))
        self.case.advance(dto,compiled);primary.write_bytes(fixtures.schema_xml())
        dto,compiled=self.case.prepare();self.assertNotIn(catalog,native.metadata_relations(packet_objects(dto)[oid][0][0][14]));self.case.advance(dto,compiled)

    def test_owned_template_deletion_promotes_parent_collection_and_removes_stream(self):
        oid,_=self.source('TextDocument',b'Owned text');parent=self.case.state['objects'][oid]['parent_id']
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[parent]))
        definition=self.case.coverage['objects'][parent]['definition'];path=self.case.working/definition['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects');children.remove(next(node for node in children if node.tag==q+'Template' and node.text=='OwnedTemplate'))
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        for file in self.case.working.rglob('*'):
            if file.is_file() and 'Templates' in file.parts:file.unlink()
        self.case.oid=parent;dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(dto['removed_ids'],[oid]);self.assertIn(oid+'.0',compiled['removed_records'])
        self.case.advance(dto,compiled);self.assertNotIn(oid,self.case.coverage['objects'])

    def test_owned_template_rename_promotes_paths_without_resending_its_stream(self):
        oid,primary=self.source('TextDocument',b'Owned text');parent=self.case.state['objects'][oid]['parent_id']
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[parent]))
        owner=self.case.working/self.case.coverage['objects'][parent]['definition']['path']
        owner.write_text(owner.read_text(encoding='utf-8-sig').replace('>OwnedTemplate<','>RenamedTemplate<'),encoding='utf-8')
        definition=self.case.working/self.case.coverage['objects'][oid]['definition']['path']
        target=definition.with_name('RenamedTemplate.xml');target.write_bytes(definition.read_bytes().replace(b'>OwnedTemplate<',b'>RenamedTemplate<'))
        new_primary=target.with_suffix('')/'Ext/Template.txt';new_primary.parent.mkdir(parents=True);new_primary.write_bytes(primary.read_bytes())
        old_paths=[path.relative_to(self.case.working).as_posix() for path in (primary,definition)]
        primary.unlink();definition.unlink();dto,compiled=self.case.prepare(stored=True)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertNotIn(oid+'.0',compiled['changed_records'])
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==oid))
        self.case.advance(dto,compiled)
        self.assertTrue(all(name not in self.case.coverage['files'] for name in old_paths))
        self.assertIn(new_primary.relative_to(self.case.working).as_posix(),self.case.coverage['files'])


if __name__=='__main__':unittest.main()
