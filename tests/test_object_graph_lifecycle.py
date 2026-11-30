"""New mutually referenced metadata is allocated as one graph, never in steps."""
import base64,copy,json,os,sys,unittest,uuid,zlib
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as E
import test_object_lifecycle as fixture
import compiled_graph,metadata_structure,native_metadata as native,object_commit,packet_builder,configuration_export,metadata_identifiers
import xml_namespaces
import test_agent_addressed_sources as agent_fixture
import test_object_resources as resources
from test_partial_structure_preparation import packet_objects


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectGraphLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.life=fixture.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)
        saved=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text(encoding='utf-8'))
        self.attributes=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))['stages']

    def attribute(self,stage,name,identity,reference=None,*,kind='Catalog',owner_kind='Catalog'):
        q=self.life.model.inline.q;tree=E.fromstring(self.attributes[stage]['owner_xml'])
        old=tree[0].findtext(q+'Properties/'+q+'Name')
        node=copy.deepcopy(tree.find('.//'+q+'Attribute'));node.set('uuid',identity)
        node.find(q+'Properties/'+q+'Name').text=name
        if reference:
            for item in node.iter():
                if item.text:item.text=item.text.replace(old,reference)
            props=node.find(q+'Properties')
            props.find(q+'Type/{http://v8.1c.ru/8.1/data/core}Type').text='cfg:'+kind+'Ref.'+reference
            props.find(q+'FillValue').text=kind+'.'+reference+'.EmptyRef'
        if owner_kind=='Document':
            properties=node.find(q+'Properties');properties.remove(properties.find(q+'Use'))
        return node

    def create_cycle(self,*,kinds=('Catalog','Catalog'),same_name=False):
        life=self.life;root=life.root_source();q=life.model.inline.q;self.created={};self.paths={};self.features={}
        self.kinds=dict(zip(('CycleA','CycleB'),kinds));self.names={label:'CycleObject' if same_name else label for label in self.kinds}
        for label,kind in self.kinds.items():
            source=next(oid for oid,docs in life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id(kind))
            life.root_view.declaration(source);definition=life.root_view.data['objects'][source]['definition']
            original=(life.root_view.frozen/definition['path']).read_text(encoding='utf-8-sig')
            old=E.fromstring(original)[0].findtext(q+'Properties/'+q+'Name');name=self.names[label]
            tree,_=xml_namespaces.parse(original);identities={node.get('uuid') for node in tree[0].iter() if node.get('uuid')}
            identities.update(child.text for node in tree[0].iter(compiled_graph.XR+'GeneratedType') for child in node)
            text=original.replace(old,name)
            for value in identities:text=text.replace(value,str(uuid.uuid4()))
            tree,scopes=xml_namespaces.parse(text);node=tree[0];children=node.find(q+'ChildObjects')
            if children is None:children=E.SubElement(node,q+'ChildObjects')
            children.clear();oid=node.get('uuid');self.created[label]=oid;identity=str(uuid.uuid4());self.features[label]=identity
            other='CycleB' if label=='CycleA' else 'CycleA'
            children.append(self.attribute('self-reference','Peer',identity,self.names[other],kind=self.kinds[other],owner_kind=kind))
            tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
            tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
            tree.set('xmlns:xr','http://v8.1c.ru/8.3/xcf/readable')
            path=life.working/(configuration_export.folder(kind)+'/'+name+'.xml');path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8');self.paths[label]=path
        text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);children=tree[0].find(q+'ChildObjects')
        for label in self.created:E.SubElement(children,q+self.kinds[label]).text=self.names[label]
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')

    def prepare(self):return self.life.prepare()

    def test_create_mutual_references_in_one_packet_without_intermediate_repository_versions(self):
        self.create_cycle();self.life.calls.clear()
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:dto=self.prepare()
        self.assertEqual(assemble.call_count,1);self.assertEqual(dto['new_ids'],sorted(self.created.values()))
        self.assertEqual(dto['changed_ids'],[self.life.oid]);self.assertEqual(set(packet_objects(dto)),{self.life.oid,*self.created.values()})
        for name,oid in self.created.items():
            proof=next(row for row in dto['verification'] if row['id']==oid)
            other=self.created['CycleB' if name=='CycleA' else 'CycleA']
            self.assertEqual(proof['relations'][other],0);self.assertIn(self.features[name],proof['features'])
        self.assertTrue(all(not (set(ids)&set(self.created.values())) for ids,_ in self.life.calls))

    def remove(self,*names):
        life=self.life;q=life.model.inline.q;root=life.working/'Configuration.xml'
        text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);children=tree[0].find(q+'ChildObjects')
        removed={(q+self.kinds[label],self.names[label]) for label in names}
        children[:]=[node for node in children if (node.tag,node.text) not in removed]
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for name in names:self.paths[name].unlink()

    def test_delete_all_objects_of_a_reference_cycle_in_one_packet(self):
        self.create_cycle();self.life.promote_locally(self.prepare());self.remove('CycleA','CycleB')
        dto=self.prepare();self.assertEqual(dto['removed_ids'],sorted(self.created.values()))
        self.assertEqual(set(packet_objects(dto)),{self.life.oid})

    def test_surviving_reference_prevents_deleting_only_one_side_of_the_cycle(self):
        self.create_cycle();self.life.promote_locally(self.prepare());self.remove('CycleA')
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with dangling reference')):
            with self.assertRaisesRegex(ValueError,'deleted|Unresolved|names no file'):self.prepare()

    def test_delete_one_side_and_clear_surviving_reference_in_the_same_packet(self):
        self.create_cycle();self.life.promote_locally(self.prepare());self.remove('CycleA')
        q=self.life.model.inline.q;path=self.paths['CycleB'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects');children[:]=[self.attribute('before','Peer',self.features['CycleB'],owner_kind=self.kinds['CycleB'])]
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema');path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.prepare();self.assertEqual(dto['removed_ids'],[self.created['CycleA']])
        self.assertEqual(set(dto['changed_ids']),{self.life.oid,self.created['CycleB']})
        proof=next(row for row in dto['verification'] if row['id']==self.created['CycleB'])
        self.assertNotIn(self.created['CycleA'],proof['relations']);self.assertIn(self.features['CycleB'],proof['features'])

    def test_same_named_catalog_and_document_resolve_mutual_types_by_class(self):
        self.create_cycle(kinds=('Catalog','Document'),same_name=True);dto=self.prepare()
        self.assertEqual(dto['new_ids'],sorted(self.created.values()))
        for label,oid in self.created.items():
            proof=next(row for row in dto['verification'] if row['id']==oid)
            self.assertEqual(proof['metadata_name'],'CycleObject');self.assertEqual(proof['class_id'],metadata_identifiers.class_id(self.kinds[label]))
            self.assertIn(self.created['CycleB' if label=='CycleA' else 'CycleA'],proof['relations'])

    def test_new_reference_cycle_is_prepared_and_sealed_through_mcp_cli(self):
        self.create_cycle(kinds=('Catalog','Document'),same_name=True)
        agent=agent_fixture.AddressedAgentSourceTests();agent.life=self.life
        result,saved,_=agent.invoke(mcp_call=True)
        self.assertEqual(saved['packet']['new_ids'],sorted(self.created.values()))
        self.assertEqual([row['id'] for row in saved['sources']],[self.life.oid])
        self.assertFalse(result['captured'] or result['committed'])

    def predefined_cycle(self):
        builder=resources.ObjectResourceTests();builder.life=self.life
        _,source=builder.predefined_source();raw=source.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q='{http://v8.1c.ru/8.3/xcf/predef}'
        for item in tree.iter(q+'Item'):item.set('id',str(uuid.uuid4()))
        self.predefined_id=tree.find(q+'Item').get('id');self.predefined_name=tree.findtext(q+'Item/'+q+'Name')
        raw=xml_namespaces.render(tree,raw,scopes);self.create_cycle()
        target=self.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml';target.parent.mkdir(parents=True)
        target.write_text(raw,encoding='utf-8')
        q=self.life.model.inline.q;path=self.paths['CycleA'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('.//'+q+'Attribute/'+q+'Properties/'+q+'FillValue').text='Catalog.CycleB.'+self.predefined_name
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_new_object_default_can_reference_a_new_predefined_value_in_the_same_packet(self):
        self.predefined_cycle();dto=self.prepare()
        self.assertEqual(dto['new_ids'],sorted(self.created.values()))
        self.assertIn(self.created['CycleB']+'.1c',packet_objects(dto)[self.created['CycleB']][2])
        proof=next(row for row in dto['verification'] if row['id']==self.created['CycleA'])
        self.assertEqual(proof['relations'][self.created['CycleB']],0)

    def default_value(self,value):
        q=self.life.model.inline.q;path=self.paths['CycleA'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('.//'+q+'Attribute/'+q+'Properties/'+q+'FillValue').text=value
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_existing_selected_owner_predefined_values_are_context_without_resubmitting_the_resource(self):
        self.predefined_cycle();self.default_value('Catalog.CycleB.EmptyRef');self.life.promote_locally(self.prepare())
        path=self.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml'
        self.preserved_files={path.relative_to(self.life.working).as_posix():path.read_bytes()};path.unlink()
        self.default_value('Catalog.CycleB.'+self.predefined_name);self.life.calls.clear();dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[self.created['CycleA']])
        self.assertFalse(dto['externals'])
        self.assertTrue(any(any(row['name']==self.created['CycleB']+'.1c' for row in streams) for _,streams in self.life.calls))
        self.assertNotIn(path.relative_to(self.life.working).as_posix(),dto['target_files'])

    def test_new_predefined_reference_without_whole_resource_is_rejected(self):
        self.predefined_cycle();(self.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml').unlink()
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet without a named value')):
            with self.assertRaisesRegex(ValueError,'resource must be supplied as a whole file'):self.prepare()

    def test_replacing_predefined_data_cannot_restore_a_referenced_item_from_old_context(self):
        self.predefined_cycle();self.default_value('Catalog.CycleB.EmptyRef');self.life.promote_locally(self.prepare())
        self.default_value('Catalog.CycleB.'+self.predefined_name)
        path=self.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml';raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[:]=[item for item in tree if item.get('id')!=self.predefined_id]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with a removed named value')):
            with self.assertRaisesRegex(ValueError,'unknown predefined item'):self.prepare()

    def test_source_declaration_with_predefined_default_can_be_edited_addressedly(self):
        self.predefined_cycle();self.life.promote_locally(self.prepare())
        path=self.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml'
        self.preserved_files={path.relative_to(self.life.working).as_posix():path.read_bytes()};path.unlink()
        q=self.life.model.inline.q;path=self.paths['CycleA'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find(q+'Catalog/'+q+'Properties/'+q+'Comment').text='Addressed default context'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.prepare();self.assertEqual(dto['changed_ids'],[self.created['CycleA']]);self.assertFalse(dto['externals'])

    def test_new_owned_form_and_module_can_reference_another_new_owner_in_the_same_packet(self):
        self.predefined_cycle();life=self.life;q=life.model.inline.q
        common=next(key for key,docs in life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm'))
        source=life.case.work/('target-'+common)/'CommonForms/CRSAPI_StartPage.xml'
        raw=source.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        self.form_id=str(uuid.uuid4());tree[0].tag=q+'Form';tree[0].set('uuid',self.form_id)
        props=tree[0].find(q+'Properties');props.find(q+'Name').text='GraphForm'
        for node in list(props):
            if node.tag.removeprefix(q) in ('UseStandardCommands','ExtendedPresentation','Explanation'):props.remove(node)
        path=self.paths['CycleA'].with_suffix('')/'Forms/GraphForm.xml';path.parent.mkdir(parents=True)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        layout=path.with_suffix('')/'Ext/Form.xml';layout.parent.mkdir(parents=True)
        raw=source.with_suffix('').joinpath('Ext/Form.xml').read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        f='{http://v8.1c.ru/8.3/xcf/logform}';v='{http://v8.1c.ru/8.1/data/core}'
        for pos,(name,value) in enumerate((('WindowOpeningMode','DontBlock'),('Group','Vertical'))):
            node=E.Element(f+name);node.text=value;tree.insert(pos,node)
        attrs=tree.find(f+'Attributes')
        if attrs is None:attrs=E.SubElement(tree,f+'Attributes')
        attr=E.SubElement(attrs,f+'Attribute',dict(name='Peer',id='100'))
        E.SubElement(E.SubElement(attr,f+'Type'),v+'Type').text='cfg:CatalogRef.CycleB'
        tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        layout.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        module=layout.with_suffix('')/'Module.bsl';module.parent.mkdir()
        # Explicit test-only placeholder; no production task is implied.
        module.write_text('// +- LME aliferov.av (#TASK-123) (17.11.2026) Тестовый модуль новой формы\n&AtClient\nProcedure GraphProbe()\nEndProcedure\n',encoding='utf-8')
        owner=self.paths['CycleA'];raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects');E.SubElement(children,q+'Form').text='GraphForm'
        order=[row['xml_name'] for row in metadata_structure.profile('Catalog')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.prepare();self.assertEqual(set(dto['new_ids']),{self.form_id,*self.created.values()})
        proof=next(row for row in dto['verification'] if row['id']==self.form_id)
        self.assertEqual(proof['relations'][self.created['CycleB']],1)
        self.assertIn(self.form_id+'.0',packet_objects(dto)[self.form_id][2])


if __name__=='__main__':unittest.main()
