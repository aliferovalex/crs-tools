"""Whole interface/content resources share addressed preparation and graph binding."""
import os,unittest,base64,json,uuid
from pathlib import Path
from unittest import mock
import test_object_resources as fixtures
import test_object_graph_lifecycle as graph_fixture
import test_agent_addressed_sources as agent_fixture
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.changes import object_bootstrap, object_resources
from crs_tools.changes import packet_builder
from crs_tools.exports import object_xml_changes
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.resource=fixtures.ObjectResourceTests();self.resource.setUp();self.addCleanup(self.resource.doCleanups)
        self.life=self.resource.life

    def source(self,kind,suffix):
        oid=next(key for key,docs in self.life.case.objects.items()
            if native.val(docs[0][2])==metadata_identifiers.class_id(kind))
        names={native.val(key) for key in self.life.case.objects[oid][0][11][1::2] if native.val(key).endswith(suffix)}
        self.assertEqual(len(names),1);self.stream=next(iter(names))
        view=self.resource.source_resource(oid,names)
        outputs=view.data['entries'][self.stream]['outputs'];self.assertEqual(len(outputs),1)
        return oid,self.life.working/outputs[0]

    def without_participant_xml(self,ids):
        export=object_xml_changes.export

        def declaration(executable,platform,snapshots,key,work,**options):
            if key in ids and options.get('declaration_only'):
                raise object_xml_changes.ExportUnavailable('Participant declaration unavailable')
            return export(executable,platform,snapshots,key,work,**options)

        return mock.patch.object(object_xml_changes,'export',side_effect=declaration)

    def test_exchange_plan_content_changes_registration_and_removes_old_dependency(self):
        oid,path=self.source('ExchangePlan','.1');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        tree[:]=[item for item in tree if item.findtext(q+'Metadata').startswith('Catalog.')]
        tree[0].find(q+'AutoRecord').text='Deny';path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
        proof=dto['verification'][0]
        document=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        self.assertNotIn(document,proof['relations'])
        self.assertIn(self.stream,packet_objects(dto)[oid][2])

    def test_exchange_plan_content_can_be_replaced_by_an_explicit_empty_collection(self):
        oid,path=self.source('ExchangePlan','.1');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[:]=[];path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def test_addressed_exchange_content_binds_document_when_declaration_is_unavailable(self):
        from crs_tools.formats import cf_records
        from crs_tools.changes import native_owner_paths
        from crs_tools.metadata.native_resource_references import exchange_plan_modes

        oid,path=self.source('ExchangePlan','.1')
        (self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']).unlink()
        document=next(key for key,docs in self.life.case.objects.items()
                      if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        item,=(item for item in tree if item.findtext(q+'Metadata').startswith('Document.'))
        selector=item.findtext(q+'Metadata')
        def wrong_registration(*args,**kwargs):
            return iter(()) if kwargs['label']=='Addressed exchange plan' else registered(*args,**kwargs)

        registered=native_owner_paths.declarations
        item.find(q+'AutoRecord').text='Allow'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with self.without_participant_xml({document}), \
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            with mock.patch.object(native_owner_paths,'declarations',side_effect=wrong_registration), \
                    mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No unverified membership')):
                with self.assertRaisesRegex(ValueError,'differs from its native registration'):
                    self.life.prepare()
            for present in (True,False,True):
                if present:
                    if item not in tree:tree.append(item)
                    item.find(q+'AutoRecord').text='Allow'
                else:tree.remove(item)
                path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
                self.life.calls.clear()
                dto=self.life.prepare()
                sent=packet_objects(dto)
                self.assertEqual(set(sent),{oid})
                self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
                self.assertEqual(exchange_plan_modes(sent[oid][2][self.stream]).get(document),1 if present else None)
                self.assertEqual(sent[oid][1],self.life.model.image[oid])
                proof=dto['review']['exchange_plan_target_context'][self.stream]
                self.assertEqual(proof['after'].get(selector),dict(owner_id=document,mode='Allow') if present else None)
                self.assertEqual(document in dto['verification'][0]['relations'],present)
                self.assertTrue(any(document in ids for ids,_ in self.life.calls))
                self.assertTrue(all(not any(row['owner_id']==document for row in streams) for _,streams in self.life.calls))
                self.life.promote_locally(dto)

    def test_unresolved_exchange_membership_cannot_reach_packet_assembly(self):
        _,path=self.source('ExchangePlan','.1');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find('{http://v8.1c.ru/8.3/xcf/extrnprops}Metadata').text='Catalog.MissingOwner'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with unresolved membership')):
            with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference'):self.life.prepare()

    def test_addressed_exchange_content_without_plan_declaration(self):
        from crs_tools.formats import cf_records
        from crs_tools.metadata.native_resource_references import exchange_plan_modes
        from test_module_commit import native_module

        oid,path=self.source('ExchangePlan','.1')
        (self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']).unlink()
        module=oid+'.2'
        self.resource.add_source_stream(oid,'.2',native_module(''))
        document=next(key for key,docs in self.life.case.objects.items()
                      if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        catalog=next(key for key,docs in self.life.case.objects.items()
                     if native.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        initial=path.read_bytes()
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        text=initial.decode('utf-8-sig')
        tree,scope=xml_namespaces.parse(text)
        items={item.findtext(q+'Metadata').split('.')[0]:item for item in tree}
        items['Document'].find(q+'AutoRecord').text='Allow'
        versions=({catalog:1,document:1},{catalog:1},{},{catalog:1,document:1})
        with self.without_participant_xml({oid,catalog,document}), \
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            for modes in versions:
                tree[:]=[items[kind] for kind,member in (('Catalog',catalog),('Document',document)) if member in modes]
                path.write_text(xml_namespaces.render(tree,text,scope),encoding='utf-8')
                self.life.calls.clear()
                dto=self.life.prepare()
                sent=packet_objects(dto)
                self.assertEqual(set(sent),{oid})
                self.assertEqual(sent[oid][1],self.life.model.image[oid])
                self.assertEqual(exchange_plan_modes(sent[oid][2][self.stream]),modes)
                self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
                self.assertEqual([row['name'] for row in dto['externals'] if row['action']==0],[module])
                self.assertTrue(all(module not in {row['name'] for row in rows} for _,rows in self.life.calls))
                relation=dto['verification'][0]['relations']
                self.assertEqual({catalog,document}&relation.keys(),modes.keys())
                self.assertEqual(dto['review']['changed_files'],[path.relative_to(self.life.working).as_posix()])
                self.life.promote_locally(dto)
                with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No no-op packet')):
                    self.assertFalse(self.life.prepare()['has_changes'])

    def test_addressed_exchange_content_adds_first_stream_to_native_plan(self):
        from crs_tools.metadata.native_resource_references import exchange_plan_modes

        oid,path=self.source('ExchangePlan','.1')
        (self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']).unlink()
        original=path.read_text(encoding='utf-8-sig')
        header=self.life.case.objects[oid][0]
        old=native.metadata_relations(header[14])
        for participant in exchange_plan_modes(self.life.model.image.pop(self.stream)):old.pop(participant,None)
        header[14]=[native.atom(len(old)),*(native.atom(key) for key in old),*(native.atom(flag) for flag in old.values())]
        header[11]=[native.atom(0)]
        self.life.case.fixture['context']=self.life.case.sources['context']=context(self.life.case.objects)
        tree,scope=xml_namespaces.parse(original)
        expected=tree[:]
        with self.without_participant_xml({oid}):
            tree[:]=[]
            path.write_text(xml_namespaces.render(tree,original,scope),encoding='utf-8')
            self.assertFalse(self.life.prepare()['has_changes'])
            module=path.with_name('ManagerModule.bsl')
            module.write_bytes(b'Procedure Added() Export\nEndProcedure\n')
            dto=self.life.prepare()
            self.assertEqual(set(packet_objects(dto)[oid][2]),{oid+'.3'})
            module.unlink()
            tree[:]=expected
            path.write_text(xml_namespaces.render(tree,original,scope),encoding='utf-8')
            dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertFalse(dto['source_files'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
        self.assertEqual(len(exchange_plan_modes(packet_objects(dto)[oid][2][self.stream])),2)

    def test_addressed_native_plan_compiles_content_and_modules_together(self):
        from crs_tools.formats import cf_records
        from crs_tools.changes import module_commit
        from crs_tools.metadata.native_resource_references import exchange_plan_modes
        from test_module_commit import native_module

        oid,path=self.source('ExchangePlan','.1')
        declaration=self.resource.source_view.data['objects'][oid]['definition']['path']
        (self.life.working/declaration).unlink()
        module=oid+'.2'
        manager=oid+'.3'
        initial=native_module('Procedure Before()\nEndProcedure\n',info=b'{3,1,0,"source-info",0}')
        self.resource.add_source_stream(oid,'.2',initial)
        self.assertNotIn(manager,self.life.model.image)
        raw=path.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(raw)
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        tree[:]=[item for item in tree if item.findtext(q+'Metadata').startswith('Document.')]
        tree[0].find(q+'AutoRecord').text='Allow'
        path.write_text(xml_namespaces.render(tree,raw,scope),encoding='utf-8')
        submitted={module:('ObjectModule.bsl','Procedure After()\nEndProcedure\n'),
                   manager:('ManagerModule.bsl','Procedure Added() Export\nEndProcedure\n')}
        for name,value in submitted.values():path.with_name(name).write_bytes(value.encode())
        document=next(key for key,docs in self.life.case.objects.items()
                      if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        with self.without_participant_xml({oid,document}), \
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            agent=agent_fixture.AddressedAgentSourceTests()
            agent.life=self.life
            prepared,saved,reads=agent.invoke(mcp_call=True)
            self.assertEqual(saved['packet']['changed_ids'],[oid])
            self.assertEqual(reads,{self.stream,module})
            self.assertFalse(prepared['captured'] or prepared['committed'])
            dto=self.life.prepare()
            sent=packet_objects(dto)
            self.assertEqual(set(sent),{oid})
            self.assertEqual(sent[oid][1],self.life.model.image[oid])
            self.assertEqual(set(sent[oid][2]),{self.stream,module,manager})
            self.assertEqual(exchange_plan_modes(sent[oid][2][self.stream]),{document:1})
            self.assertEqual(module_commit.module_companions(sent[oid][2][module]),module_commit.module_companions(initial))
            for key,(_,value) in submitted.items():
                self.assertEqual(module_commit.source_text(sent[oid][2][key]).splitlines(),value.splitlines())
            self.assertEqual({Path(name).name for name in dto['review']['changed_files']},
                             {'Content.xml','ObjectModule.bsl','ManagerModule.bsl'})
            self.life.promote_locally(dto)
            with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No no-op packet')):
                self.assertFalse(self.life.prepare()['has_changes'])
            path.with_name('ObjectModule.bsl').write_bytes(b'')
            empty=self.life.prepare()
            streams=packet_objects(empty)[oid][2]
            self.assertEqual(set(streams),{module})
            self.assertEqual(module_commit.source_text(streams[module]),'')
            self.assertEqual(module_commit.module_companions(streams[module]),module_commit.module_companions(initial))

    def test_addressed_native_plan_rejects_unbound_member_and_competing_file(self):
        oid,path=self.source('ExchangePlan','.1')
        (self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']).unlink()
        original=path.read_bytes()
        target=original.replace(b'Document.CRSAPI_TestDocument',b'Document.MissingExchangeMember')
        self.assertNotEqual(target,original)
        path.write_bytes(target)
        with self.without_participant_xml({oid}), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No unverified archive')):
            with self.assertRaisesRegex(ValueError,'Unresolved or ambiguous exchange plan participant'):
                self.life.prepare()
            path.write_bytes(original)
            path.with_name('UnexpectedModule.bsl').write_bytes(b'')
            with self.assertRaises(object_xml_changes.ExportUnavailable):
                self.life.prepare()

    def test_addressed_create_exchange_plan_with_native_document(self):
        from crs_tools.metadata import compiled_graph
        from crs_tools.metadata import metadata_structure
        from xml.etree import ElementTree as ET
        from crs_tools.metadata.native_resource_references import exchange_plan_modes

        oid,path=self.source('ExchangePlan','.1')
        data=self.resource.source_view.data['objects'][oid]['definition']
        declaration_xml=(self.life.working/data['path']).read_text(encoding='utf-8-sig')
        content=path.read_bytes()
        document=next(oid for oid,docs in self.life.case.objects.items()
                      if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        catalog=next(oid for oid,docs in self.life.case.objects.items()
                     if native.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        name='AddressedNativeParticipantPlan'
        tree,_=xml_namespaces.parse(declaration_xml)
        values={oid,*(child.text for field in tree.iter(compiled_graph.XR+'GeneratedType') for child in field)}
        identities={value:str(uuid.uuid4()) for value in values}
        for value,replacement in identities.items():declaration_xml=declaration_xml.replace(value,replacement)
        root=self.life.root_source()
        source=root.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(source)
        q='{'+xml_namespaces.MD+'}'
        children=tree[0].find(q+'ChildObjects')
        ET.SubElement(children,q+'ExchangePlan').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,source,scope),encoding='utf-8')
        target=self.life.working/'ExchangePlans'/(name+'.xml')
        resource=target.with_suffix('')/'Ext'/'Content.xml'
        resource.parent.mkdir(parents=True)
        target.write_text(declaration_xml.replace(data['name'],name),encoding='utf-8')
        resource.write_bytes(content)
        with self.without_participant_xml({catalog,document}):
            dto=self.life.prepare()
        created=identities[oid]
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{self.life.oid,created})
        self.assertEqual(dto['new_ids'],[created])
        self.assertEqual(exchange_plan_modes(sent[created][2][created+'.1']),{catalog:1,document:0})
        self.assertTrue({catalog,document}<=next(row for row in dto['verification'] if row['id']==created)['relations'].keys())

    def test_exchange_plan_can_include_new_catalogs_in_the_same_packet(self):
        graph=graph_fixture.ObjectGraphLifecycleTests();graph.setUp();self.addCleanup(graph.doCleanups)
        graph.predefined_cycle();self.life=graph.life
        oid=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('ExchangePlan'))
        view=object_bootstrap.Context(self.life.request,self.life.oid,None,None,self.life.case.work/'exchange-context',self.life.model.fetch)
        view.declaration(oid);object_resources.read_source(view,oid,{oid+'.1'})
        for name,row in view.data['files'].items():
            if row['owner_ids']!=[oid]:continue
            path=self.life.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((view.frozen/name).read_bytes())
        path=self.life.working/view.data['entries'][oid+'.1']['outputs'][0]
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        for item,name in zip(tree,('CycleA','CycleB')):item.find('{http://v8.1c.ru/8.3/xcf/extrnprops}Metadata').text='Catalog.'+name
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.life.calls.clear();dto=self.life.prepare();self.assertEqual(dto['new_ids'],sorted(graph.created.values()))
        proof=next(row for row in dto['verification'] if row['id']==oid)
        self.assertEqual(set(proof['relations'])&set(graph.created.values()),set(graph.created.values()))
        self.assertTrue(all(not(set(ids)&set(graph.created.values())) for ids,_ in self.life.calls))

    def test_home_page_changes_the_whole_resource_on_the_root_feature(self):
        oid,path=self.source('Configuration','.8');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('.//{http://v8.1c.ru/8.3/xcf/extrnprops}Height').text='20'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
        form=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm'))
        self.assertIn(form,dto['verification'][0]['relations'])

    def test_home_page_can_clear_its_form_without_deleting_the_form_object(self):
        oid,path=self.source('Configuration','.8');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        for column in tree.findall(q+'Column'):column[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['removed_ids'])

    def test_root_pictures_share_addressed_export_without_a_configuration_module(self):
        from crs_tools.metadata import native_configuration_reader as reader

        self.life.root_source();oid=self.life.oid
        body=self.life.model.image[oid]
        feature=reader.contained_objects(native.Parser(body.decode('utf-8-sig')).documents(),oid,
                                         self.life.request['platform'])[reader.ROOT_FEATURE_CLASS]
        names={feature+'.2':'Splash',feature+'.1':'Logo',feature+'.c':'MainSectionPicture'}
        picture=b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent></Picture></ExtPicture>'
        for name in names.values():
            primary=self.life.working/f'Ext/{name}.xml';folder=primary.with_suffix('')
            folder.mkdir(parents=True);primary.write_bytes(picture)
            (folder/'Picture.png').write_bytes(self.resource.png((255,0,0)))

        dto=self.life.prepare();descriptor,compiled,streams=packet_objects(dto)[oid]
        self.assertEqual(compiled,body);self.assertEqual(set(streams),set(names))
        self.assertNotIn(feature+'.7',{native.val(value) for value in descriptor[0][11][1::2]})
        self.life.promote_locally(dto)
        view=self.resource.source_resource(oid,set(names))
        for key,name in names.items():
            payload=f'Ext/{name}/Picture.png'
            self.assertEqual(set(view.data['entries'][key]['outputs']),{f'Ext/{name}.xml',payload})
            self.assertEqual((self.life.working/payload).read_bytes(),self.resource.png((255,0,0)))
        (self.life.working/'Ext/Splash/Picture.png').write_bytes(self.resource.png((0,255,0)))
        dto=self.life.prepare();_,compiled,streams=packet_objects(dto)[oid]
        self.assertEqual(compiled,body);self.assertEqual(set(streams),{feature+'.2'})

    def standalone_source(self):
        self.life.root_source();module=self.life.working/'Ext/ManagedApplicationModule.bsl';module.parent.mkdir(parents=True,exist_ok=True)
        # Test-only source; the module bytes are produced by stock ibcmd.
        module.write_text('// Тестовый модуль приложения\nProcedure AddressedProbe()\nEndProcedure\n',encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        return self.source('Configuration','.f')

    def standalone_change(self):
        oid,path=self.standalone_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        tree[:]=[item for item in tree if item.tag!=q+'UsedItem' or not item.findtext(q+'Metadata').startswith('Document.')]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,path

    def test_standalone_content_changes_membership_as_a_whole(self):
        oid,path=self.standalone_change()
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])

    def test_standalone_content_is_prepared_and_sealed_through_mcp(self):
        oid,_=self.standalone_change();agent=agent_fixture.AddressedAgentSourceTests();agent.life=self.life
        result,saved,_=agent.invoke(mcp_call=True)
        self.assertEqual(saved['packet']['changed_ids'],[oid]);self.assertFalse(result['captured'] or result['committed'])

    def test_standalone_source_stream_cannot_come_from_another_repository_version(self):
        self.standalone_change();fetch=self.life.model.fetch;changed=[]
        def concurrent(ids,streams):
            value=fetch(ids,streams)
            if any(row['name']==self.stream for row in streams):
                value['repository_version']=str(uuid.uuid4());changed.append(True)
            return value
        with mock.patch.object(self.life.model,'fetch',side_effect=concurrent),\
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet from mixed context')):
            with self.assertRaisesRegex(ValueError,'Repository changed during addressed bootstrap source read'):self.life.prepare()
        self.assertTrue(changed)

    def test_standalone_exchange_period_is_preserved_in_the_native_packet(self):
        from crs_tools.changes import standalone_exchange
        oid,path=self.standalone_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('{http://v8.1c.ru/8.3/xcf/extrnprops}DataExchangeSettings/{http://v8.1c.ru/8.3/xcf/extrnprops}ExchangePeriod').text='600'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid])
        _,_,streams=packet_objects(dto)[oid]
        self.assertEqual(set(streams),{self.stream})
        self.assertEqual(standalone_exchange.contents(streams[self.stream])[-1][2],'600')

    def test_standalone_export_without_a_real_module_reads_only_the_content_stream(self):
        from crs_tools.changes import standalone_exchange
        _,path=self.source('Configuration','.f')
        tree,_,_,_=standalone_exchange.settings(path.read_bytes())
        self.assertEqual(tree.tag,standalone_exchange.Q+'StandaloneContent')
        self.assertEqual({row['name'] for _,streams in self.life.calls for row in streams},{self.stream})

    def command_source(self,suffix):
        name='native_command_interface.json' if suffix=='.a' else 'native_main_section_interface.json'
        saved=json.loads(Path(__file__).parent.joinpath('fixtures',name).read_text(encoding='utf-8'))
        oid=saved['owner_id'];key=saved['stream'];docs=self.life.case.objects[oid][0]
        self.life.model.image[key]=base64.b64decode(saved['native']);docs[11].extend([native.atom(key,True),native.atom(str(uuid.uuid4()))])
        docs[11][0]=native.atom((len(docs[11])-1)//2)
        self.life.case.fixture['context']=context(self.life.case.objects)
        self.life.case.sources['context']=self.life.case.fixture['context']
        view=self.resource.source_resource(oid,{key});self.stream=key
        return oid,self.life.working/view.data['entries'][key]['outputs'][0]

    def command_visibility(self,suffix):
        oid,path=self.command_source(suffix);raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('.//{http://v8.1c.ru/8.3/xcf/readable}Common').text='false'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.stream])
        self.assertIn(self.stream,packet_objects(dto)[oid][2])

    def test_root_command_visibility_changes_the_whole_interface(self):self.command_visibility('.a')

    def test_main_section_command_visibility_uses_the_same_route(self):self.command_visibility('.9')

    def clear_and_restore_command_interface(self,suffix):
        from crs_tools.exports import export_coverage
        oid,path=self.command_source(suffix);raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[:]=[];path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        _,_,streams=packet_objects(dto)[oid]
        self.assertEqual(set(streams),{self.stream})
        self.assertTrue(export_coverage.empty_command_interface(streams[self.stream]))
        self.life.promote_locally(dto)
        path.write_text(raw,encoding='utf-8')
        restored=self.life.prepare()
        _,_,streams=packet_objects(restored)[oid]
        self.assertEqual(set(streams),{self.stream})
        self.assertFalse(export_coverage.empty_command_interface(streams[self.stream]))

    def test_command_interface_can_be_cleared_and_restored_from_whole_files(self):self.clear_and_restore_command_interface('.a')

    def test_main_section_command_interface_can_be_cleared_and_restored_from_whole_files(self):self.clear_and_restore_command_interface('.9')

    def test_report_cannot_omit_a_nonempty_root_command_interface(self):
        from crs_tools.ibcmd import Driver
        saved=json.loads(Path(__file__).parent.joinpath('fixtures/native_command_interface.json').read_text(encoding='utf-8'))
        export=Driver.export_configuration
        omitted=[]
        def incomplete(compiler,source,target,platform,**kwargs):
            report=export(compiler,source,target,platform,**kwargs)
            for row in report['export']['storage']['entries']:
                if row['logical_key']!=saved['stream']:continue
                self.assertEqual(row['outputs'],['Ext/CommandInterface.xml'])
                (target/row['outputs'][0]).unlink()
                row.update(disposition='opaque',outputs=[])
                report['export']['files_written']-=1
                omitted.append(True)
            return report
        with mock.patch.object(Driver,'export_configuration',incomplete):
            with self.assertRaisesRegex(ValueError,'did not support every selected record'):
                self.command_source('.a')
        self.assertTrue(omitted)

    def test_subsystem_interface_resolves_its_command_owner_from_the_whole_file(self):
        oid,_=self.resource.add_object('Subsystem','AddressedSubsystem',[('IncludeHelpInContents','false'),('IncludeInCommandInterface','true'),
            ('UseOneCommand','false'),('Explanation',None),('Picture',None),('Content',None)])
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,set())
        path=next(self.life.working.rglob('AddressedSubsystem.xml')).with_suffix('')/'Ext/CommandInterface.xml';path.parent.mkdir(parents=True)
        saved=json.loads(Path(__file__).parent.joinpath('fixtures/native_command_interface.json').read_text(encoding='utf-8'))
        path.write_text(saved['xml'],encoding='utf-8');self.life.calls.clear()
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])
        catalog=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        self.assertIn(catalog,dto['verification'][0]['relations'])
        self.assertTrue(any(catalog in ids for ids,_ in self.life.calls))

    def test_command_interface_discovery_warning_needs_native_inverse_proof(self):
        export=object_xml_changes.export
        def without_proof(*args,**kwargs):
            kwargs['diagnostic_verifier']=None;return export(*args,**kwargs)
        with mock.patch.object(object_xml_changes,'export',side_effect=without_proof):
            with self.assertRaisesRegex(ValueError,'unsupported properties in requested native assets'):
                self.test_subsystem_interface_resolves_its_command_owner_from_the_whole_file()

    def test_incomplete_command_interface_export_cannot_pass_native_inverse(self):
        execute=object_xml_changes.subprocess.run;changed=[]
        def corrupt(args,**kwargs):
            result=execute(args,**kwargs)
            if result.returncode or changed:return result
            if args[1:3]==['objects','export']:folder=Path(args[args.index('--target-dir')+1])
            elif args[1:3]==['cf','export']:folder=Path(args[4])
            else:return result
            for path in (folder/'Subsystems').rglob('CommandInterface.xml'):
                raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
                node=tree.find('.//{http://v8.1c.ru/8.3/xcf/readable}Common')
                self.assertEqual(node.text,'true');node.text='false'
                path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');changed.append(path)
            return result
        with mock.patch.object(object_xml_changes.subprocess,'run',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'loses native resource values'):
                self.test_subsystem_interface_resolves_its_command_owner_from_the_whole_file()
        self.assertTrue(changed)


if __name__=='__main__':unittest.main()
