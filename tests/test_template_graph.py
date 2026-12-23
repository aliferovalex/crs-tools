"""Whole owner/template subtrees and their design-time links use one packet."""
import json,os,subprocess,unittest,uuid
from unittest.mock import patch
from xml.etree import ElementTree as E
import test_owned_templates as fixtures
import test_template_resources as templates
import test_partial_resources as partial_fixtures
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers, metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.exports import object_view_context
from crs_tools.exports import object_xml_changes
from crs_tools.changes import packet_builder
from crs_tools.exports import partial_baseline
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class TemplateGraphTests(unittest.TestCase):
    def setUp(self):
        self.owned=fixtures.OwnedTemplateTests();self.owned.setUp();self.addCleanup(self.owned.doCleanups)
        self.life=self.owned.life;self.resource=self.owned.resource

    def create_report(self):
        parent,owner=self.owned.write_owner('Report');schemas={}
        for name in ('FirstSchema','SecondSchema'):
            schemas[name],_=self.owned.write_template(owner,'Report','DataCompositionSchema',templates.schema_xml(),name=name)
        self.set_main_schema(owner,'FirstSchema')
        return parent,schemas,self.life.prepare()

    def set_main_schema(self,owner,name):
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        node=tree[0].find(q+'Properties/'+q+'MainDataCompositionSchema')
        node.text='Report.TemplateOwnerReport.Template.'+name if name else None
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    @patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete CF read is forbidden'))
    def test_new_report_and_two_schemas_with_main_schema_use_one_package(self,_read_cf):
        with patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:parent,schemas,dto=self.create_report()
        self.assertEqual(assemble.call_count,1);self.assertEqual(dto['new_ids'],sorted([parent,*schemas.values()]))
        self.assertEqual(dto['changed_ids'],[self.life.oid]);sent=packet_objects(dto)
        self.assertTrue(all(native.metadata_relations(sent[parent][0][0][14])[oid]==1 for oid in schemas.values()))
        references=object_view_context.plan(sent[parent][1],parent,'Report',self.life.request['platform'])['references']
        self.assertIn(schemas['FirstSchema'],references);self.assertNotIn(schemas['SecondSchema'],references)
        for child in schemas.values():self.assertEqual(native.val(sent[child][0][0][3]),parent)
        self.assertFalse(dto['removed_ids'])

    def test_main_schema_switch_preserves_both_template_streams(self):
        parent,schemas,dto=self.create_report();self.life.promote_locally(dto)
        self.resource.source_resource(parent,set())
        self.assertTrue(all(oid+'.0' not in self.resource.source_view.image for oid in schemas.values()))
        owner=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        self.set_main_schema(owner,'SecondSchema');dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[parent]);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        sent=packet_objects(dto);relations=native.metadata_relations(sent[parent][0][0][14])
        self.assertTrue(all(relations[oid]==1 for oid in schemas.values()))
        references=object_view_context.plan(sent[parent][1],parent,'Report',self.life.request['platform'])['references']
        self.assertIn(schemas['SecondSchema'],references);self.assertNotIn(schemas['FirstSchema'],references)
        self.assertFalse(any(row['action']==1 for row in dto['externals']))

    def remove_schema(self,owner,name):
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects');children.remove(next(node for node in children if node.tag==q+'Template' and node.text==name))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_main_schema_deletion_and_reference_switch_share_one_packet(self):
        parent,schemas,dto=self.create_report();self.life.promote_locally(dto);self.resource.source_resource(parent,set())
        owner=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        self.remove_schema(owner,'FirstSchema');self.set_main_schema(owner,'SecondSchema');dto=self.life.prepare()
        self.assertEqual(dto['removed_ids'],[schemas['FirstSchema']]);self.assertEqual(set(dto['changed_ids']),{parent,schemas['SecondSchema']})
        sent=packet_objects(dto);relations=native.metadata_relations(sent[parent][0][0][14])
        self.assertIn(schemas['SecondSchema'],relations);self.assertNotIn(schemas['FirstSchema'],relations)
        self.assertEqual(native.val(sent[schemas['SecondSchema']][0][0][10]),'0')
        self.assertFalse(any(row['action']==1 for row in dto['externals']))

    def test_referenced_main_schema_cannot_be_deleted_without_clearing_the_link(self):
        parent,_,dto=self.create_report();self.life.promote_locally(dto);self.resource.source_resource(parent,set())
        owner=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        self.remove_schema(owner,'FirstSchema')
        with self.assertRaisesRegex(ValueError,'[Dd]eleted|[Uu]nresolved|[Mm]issing|names no file'):
            self.life.prepare()

    def test_report_rename_updates_child_descriptors_and_the_main_schema_name(self):
        parent,schemas,created=self.create_report();self.life.promote_locally(created);root=self.life.root_source()
        root.write_bytes(root.read_bytes().replace(b'>TemplateOwnerReport<',b'>RenamedReport<'))
        for name,raw in created['target_files'].items():
            if name=='Configuration.xml':continue
            target=self.life.working/name.replace('/TemplateOwnerReport','/RenamedReport')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(raw.replace(b'TemplateOwnerReport',b'RenamedReport') if name.endswith('.xml') else raw)
        dto=self.life.prepare();self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        sent=packet_objects(dto);self.assertEqual(set(dto['changed_ids']),{parent,*schemas.values()})
        for oid in schemas.values():
            self.assertIn('RenamedReport',native.val(sent[oid][0][0][15]))
            self.assertEqual(native.val(sent[oid][0][0][3]),parent)
        self.assertFalse(any(row['action']==1 for row in dto['externals']))

    def test_schema_rename_changes_its_descriptor_but_preserves_the_main_schema_uuid(self):
        parent,schemas,created=self.create_report();self.life.promote_locally(created);self.resource.source_resource(parent,set())
        owner=self.life.working/self.resource.source_view.data['objects'][parent]['definition']['path']
        owner.write_bytes(owner.read_bytes().replace(b'FirstSchema',b'RenamedSchema'))
        prefix='Reports/TemplateOwnerReport/Templates/FirstSchema'
        for name,raw in created['target_files'].items():
            if name==prefix+'.xml' or name.startswith(prefix+'/'):
                target=self.life.working/name.replace('/FirstSchema','/RenamedSchema');target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(raw.replace(b'FirstSchema',b'RenamedSchema') if name.endswith('.xml') else raw)
        dto=self.life.prepare();self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(dto['changed_ids'],[schemas['FirstSchema']]);self.assertFalse(any(row['action']==1 for row in dto['externals']))

    def test_removing_the_report_deletes_the_complete_owned_subtree(self):
        parent,schemas,created=self.create_report();self.life.promote_locally(created);root=self.life.root_source()
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        children.remove(next(node for node in children if node.tag==q+'Report' and node.text=='TemplateOwnerReport'))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['removed_ids'],sorted([parent,*schemas.values()]))
        self.assertEqual(set(packet_objects(dto)),{self.life.oid})

    def test_new_report_schemas_and_typed_default_form_share_one_package(self):
        parent,schema,form=self.write_report_with_form()
        self.report_form_id=form
        dto=self.life.prepare();self.assertEqual(set(dto['new_ids']),{parent,schema,form})
        sent=packet_objects(dto);self.assertEqual(native.val(sent[form][0][0][3]),parent)
        self.assertEqual(native.val(sent[form][0][0][2]),metadata_identifiers.class_id('ReportForm'))
        self.assertEqual(native.metadata_relations(sent[parent][0][0][14])[form],1)
        self.assertIn(parent,native.metadata_relations(sent[form][0][0][14]))

    def test_report_form_uses_standard_period_and_settings_composer_members(self):
        from crs_tools.changes import compiled_metadata
        from crs_tools.metadata.forms.native_form_reader import Q,STANDARD_PERIOD_TYPE,VALUE_LIST_TYPE
        from test_partial_inline import PartialInlineTests
        from crs_tools.formats import xml_qnames

        owner_id,_,form_id=self.write_report_with_form()
        owner=self.life.working/'Reports/TemplateOwnerReport.xml'
        raw=owner.read_text(encoding='utf-8-sig')
        metadata,scopes=xml_namespaces.parse(raw)
        q=self.life.model.inline.q
        children=metadata[0].find(q+'ChildObjects')
        fixture=PartialInlineTests()
        fixture.q=q
        fixture.insert=lambda node: children.insert(0,node)
        excluded={'FillFromFillingValue','FillValue','Use','Indexing','FullTextSearch','DataHistory'}
        for field_name,type_name in (('TimeRange','StandardPeriod'),('Choices','ValueListType')):
            fixture.feature=str(uuid.uuid4())
            fixture.add_attribute()
            properties=children[0].find(q+'Properties')
            properties.find(q+'Name').text=field_name
            properties[:]=[node for node in properties if node.tag.removeprefix(q) not in excluded]
            value_type=properties.find(q+'Type');value_type[:]=[]
            E.SubElement(value_type,'{'+xml_namespaces.CORE+'}Type').text='v8:'+type_name
        metadata.set('xmlns:v8',xml_namespaces.CORE)
        metadata.set('xmlns:xs',xml_qnames.XSD)
        owner.write_text(xml_namespaces.render(metadata,raw,scopes),encoding='utf-8')

        path=owner.with_suffix('')/'Forms/ReportForm/Ext/Form.xml'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        attributes=tree.find(Q+'Attributes')
        E.SubElement(attributes.find(Q+'Attribute'),Q+'MainAttribute').text='true'
        items=E.Element(Q+'ChildItems')
        for ident,name,value in ((101,'FilterField','SettingsComposer.Settings.Filter'),
                                 (201,'PeriodVariant','TimeRange.Variant'),
                                 (301,'ChoiceCaption','Choices[0].Presentation'),
                                 (401,'ChoiceCount','Choices.RowsCount')):
            node=E.SubElement(items,Q+'InputField',name=name,id=str(ident))
            E.SubElement(node,Q+'DataPath').text='ReportValue.'+value
            E.SubElement(node,Q+'ContextMenu',name=name+'ContextMenu',id=str(ident+1))
            E.SubElement(node,Q+'ExtendedTooltip',name=name+'ExtendedTooltip',id=str(ident+2))
        tree.insert(list(tree).index(attributes),items)
        xml=xml_namespaces.render(tree,raw,scopes)
        path.write_text(xml,encoding='utf-8')
        dto=self.life.prepare()
        self.assertIn(form_id,dto['new_ids'])
        sent=packet_objects(dto)
        self.assertIn(b'b9754f01-29e9-11d6-a3c7-0050bae0a776',sent[form_id][2][form_id+'.0'])
        body=sent[owner_id][1]
        period=STANDARD_PERIOD_TYPE.encode()
        self.assertIn(period,body)
        self.assertIn(VALUE_LIST_TYPE.encode(),body)
        replaced=body.replace(period,str(uuid.uuid4()).encode())
        bad_owner=native.Parser(replaced.decode('utf-8-sig')).documents()[0]
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath: ReportValue.TimeRange.Variant'):
            compiled_metadata.validate_form_paths(xml,bad_owner,'Report')
        owner_body=native.Parser(body.decode('utf-8-sig')).documents()[0]
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath: ReportValue.Choices'):
            compiled_metadata.validate_form_paths(xml.replace('Choices.RowsCount','Choices[0].RowsCount'),owner_body,'Report')
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath: ReportValue.SettingsComposer.Unknown'):
            compiled_metadata.validate_form_paths(xml.replace('SettingsComposer.Settings.Filter','SettingsComposer.Unknown'),owner_body,'Report')
        path.write_text(xml.replace('Choices.RowsCount','Choices.ValueType'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Addressed lifecycle reverse export differs from whole target files'):
            self.life.prepare()

    def write_report_with_form(self):
        parent,owner=self.owned.write_owner('Report');schema,_=self.owned.write_template(owner,'Report','DataCompositionSchema',templates.schema_xml())
        self.set_main_schema(owner,'OwnedTemplate');q=self.life.model.inline.q
        source_id=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm'))
        source=self.life.case.work/('target-'+source_id)/'CommonForms/CRSAPI_StartPage.xml'
        raw=source.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        form=str(uuid.uuid4());tree[0].tag=q+'Form';tree[0].set('uuid',form)
        props=tree[0].find(q+'Properties');props.find(q+'Name').text='ReportForm'
        for node in list(props):
            if node.tag.removeprefix(q) in ('UseStandardCommands','Explanation'):props.remove(node)
        path=owner.with_suffix('')/'Forms/ReportForm.xml';path.parent.mkdir(parents=True)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        layout=path.with_suffix('')/'Ext/Form.xml';layout.parent.mkdir(parents=True)
        raw=source.with_suffix('').joinpath('Ext/Form.xml').read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        f='{http://v8.1c.ru/8.3/xcf/logform}';v='{http://v8.1c.ru/8.1/data/core}'
        for pos,(name,value) in enumerate((('WindowOpeningMode','DontBlock'),('Group','Vertical'))):
            node=E.Element(f+name);node.text=value;tree.insert(pos,node)
        attrs=tree.find(f+'Attributes')
        if attrs is None:attrs=E.SubElement(tree,f+'Attributes')
        attr=E.SubElement(attrs,f+'Attribute',name='ReportValue',id='100')
        E.SubElement(E.SubElement(attr,f+'Type'),v+'Type').text='cfg:ReportObject.TemplateOwnerReport'
        tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        layout.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(q+'Properties/'+q+'DefaultForm').text='Report.TemplateOwnerReport.Form.ReportForm'
        children=tree[0].find(q+'ChildObjects');E.SubElement(children,q+'Form').text='ReportForm'
        order=[row['xml_name'] for row in metadata_structure.profile('Report')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return parent,schema,form

    def changed_inventory(self,mutate,*,fallback=False):
        """Exercise the counted-child contract even when discovery counts only the report."""
        run=object_xml_changes.subprocess.run
        def compiler(args,**kwargs):
            selected='--object' in args and args[args.index('--object')+1]=='Report.TemplateOwnerReport'
            if selected and fallback and args[1:3]==['objects','export']:
                return subprocess.CompletedProcess(args,1,b'',b'Error: selected source asset conversion is incomplete: 0 opaque, 1 missing')
            result=run(args,**kwargs)
            if selected and args[1]=='mssql-dump-config' and result.returncode==0:
                report=json.loads(result.stdout.decode('utf-8-sig'));inventory=report['tables'][0]['metadata_root_inventory']
                if inventory.get('expected')==inventory.get('emitted')==len(inventory['entries'])==1:
                    inventory['entries'].append(dict(uuid=self.report_form_id,
                        emitted_path='Reports/TemplateOwnerReport/Forms/ReportForm.xml'))
                    inventory.update(expected=2,emitted=2)
                if inventory.get('expected',0)>1:
                    mutate(inventory);return subprocess.CompletedProcess(args,0,json.dumps(report).encode(),result.stderr)
            return result
        return patch.object(object_xml_changes.subprocess,'run',side_effect=compiler)

    def test_additional_inventory_row_must_belong_to_the_selected_native_subtree(self):
        def mutate(inventory):
            child=next(row for row in inventory['entries'] if '/Forms/' in row['emitted_path'].replace('\\','/'))
            child['uuid']=str(uuid.uuid4())
        with self.changed_inventory(mutate):
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'outside selected ownership'):
                self.test_new_report_schemas_and_typed_default_form_share_one_package()

    def test_additional_inventory_row_must_keep_the_proven_child_path(self):
        def mutate(inventory):
            child=next(row for row in inventory['entries'] if '/Forms/' in row['emitted_path'].replace('\\','/'))
            child['emitted_path']='Bots/ReportForm.xml'
        with self.changed_inventory(mutate):
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'path differs from stored ownership'):
                self.test_new_report_schemas_and_typed_default_form_share_one_package()

    def reject_fallback_form(self,alter,message):
        from crs_tools.exports import scoped_cf_export
        export=scoped_cf_export.selected_export
        changed=[];report_path='Reports/TemplateOwnerReport.xml'
        form_path='Reports/TemplateOwnerReport/Forms/ReportForm.xml';counts_form=False
        def counted(inventory):
            nonlocal counts_form
            counts_form=any(row.get('emitted_path','').replace('\\','/')==form_path for row in inventory['entries'])
        def fragment(driver,source,target,*args,**kwargs):
            result=export(driver,source,target,*args,**kwargs)
            report=result[0]
            if source.name!='fragment.cf' or changed or not counts_form:return result
            rows=report['export']['storage']['entries']
            if not any(report_path in row['outputs'] for row in rows):return result
            row,=(row for row in rows if form_path in row['outputs'])
            alter(report['export'],row,target/form_path);changed.append(True)
            return result
        with self.changed_inventory(counted,fallback=True), \
             patch.object(scoped_cf_export,'selected_export',fragment), \
             patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,message):
                self.test_new_report_schemas_and_typed_default_form_share_one_package()
            assemble.assert_not_called()
        self.assertTrue(changed)

    def test_counted_owned_form_must_have_an_exported_whole_declaration(self):
        def omit(report,row,path):
            path.unlink();row.update(disposition='opaque',outputs=[]);report['files_written']-=1
            report['storage']['opaque']+=1;report['storage']['supported']-=1
        self.reject_fallback_form(omit,'omitted a proven')

    def test_counted_owned_form_in_fallback_must_match_the_proven_identity(self):
        def substitute(_,row,path):
            raw=path.read_bytes();uuid_bytes=row['logical_key'].encode()
            self.assertIn(uuid_bytes,raw);path.write_bytes(raw.replace(uuid_bytes,str(uuid.uuid4()).encode(),1))
        self.reject_fallback_form(substitute,'declaration differs from native identity')

    def test_counted_owned_form_in_fallback_requires_a_single_owner(self):
        def claim_twice(report,_,path):
            rows=report['storage']['entries']
            foreign,=(row for row in rows if row['logical_key']=='root')
            foreign['outputs'].append('Reports/TemplateOwnerReport/Forms/'+path.name)
        self.reject_fallback_form(claim_twice,'declaration differs from proven path or ownership')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialTemplateGraphTests(unittest.TestCase):
    def setUp(self):
        self.case=partial_fixtures.PartialResourceFamilyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.life=self.case.life;self.graph=TemplateGraphTests();self.graph.life=self.life;self.graph.resource=self.case.resource
        self.graph.owned=fixtures.OwnedTemplateTests();self.graph.owned.life=self.life;self.graph.owned.resource=self.case.resource

    def test_new_report_schema_and_typed_form_promote_together_in_the_partial_basis(self):
        root=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][3])==native.ZERO)
        self.case.initialize(root);parent,schema,form=self.graph.write_report_with_form()
        for name in partial_baseline.scan(self.life.working):
            path=self.case.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((self.life.working/name).read_bytes())
        dto,compiled=self.case.prepare(stored=True);self.assertEqual(set(dto['new_ids']),{parent,schema,form})
        self.case.advance(dto,compiled)
        for oid in (parent,schema,form):self.assertIn(oid,self.case.coverage['objects'])
        self.assertIn('Reports/TemplateOwnerReport/Forms/ReportForm/Ext/Form.xml',self.case.coverage['files'])


if __name__=='__main__':unittest.main()
