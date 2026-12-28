"""Real compilation behind MCP/CLI; only read-only repository RPCs are modeled."""
import base64,hashlib,io,json,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.agent import cli, mcp
import test_object_lifecycle as fixture
from crs_tools.formats import native_metadata as native
from crs_tools.exports import partial_baseline
from crs_tools.changes import commit_artifacts
from crs_tools.formats import xml_namespaces, cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.ibcmd import Driver
import test_object_resources as resources
import test_template_resources as templates


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedAgentSourceTests(unittest.TestCase):
    def setUp(self):
        self.life=fixture.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)

    def select(self,oid):
        life=self.life;m=life.case.objects[oid][0];life.oid=oid
        life.case.sources=dict(life.case.sources,snapshots=[],description=dict(id=oid,class_id=native.val(m[2]),
            parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        life.request=dict(life.request,object_id=oid,sources=life.case.sources,expected_version=int(native.val(m[5])))

    def invoke(self,*,mcp_call=False,revision_probe=False,scoped_donor=False,compact_append=False,final_override=None,**options):
        life=self.life;output=life.case.work/('public-'+uuid.uuid4().hex);calls=[];errors=[]
        params=dict(object_id=life.oid,expected_version=life.request['expected_version'],directory=str(life.working),output_directory=str(output),**options)
        config=dict(platform=life.request['platform'],ibcmd=life.request['executable'],url='tcp://127.0.0.1:1/fixture',
            oscript=str(life.case.work/'missing-oscript.exe'))
        request=dict(schema=1,action='changes.prepare',profile='fixture',params=params)
        sourced=set()
        def transport(query,config,*,source_scope=None):
            if source_scope is not None:
                self.assertEqual(query['action'],'partial.sources')
                self.assertFalse(query['params']['include_context'])
                self.assertTrue(query['params']['expected_repository_version'])
            calls.append(query)
            if query['action']=='partial.sources':
                result=life.model.fetch(query['params']['snapshot_ids'],query['params']['streams'])
                if not query['params'].get('include_context',True):result.pop('context')
                if query['params'].get('include_inventory'):
                    result['inventory']=self.inventory()
                    result['descriptions']={life.oid:result['inventory'][life.oid]}
            elif query['action']=='objects.check':
                result={key:life.case.sources[key] for key in ('description','repository_id','repository_version')}
                if compact_append:
                    from crs_tools.repository import repository_objects
                    result['description']=repository_objects.public_description(self.inventory()[life.oid])
                    result['description'].update(final_override or {})
            elif query['action']=='objects.sources' and scoped_donor:
                self.assertEqual(query['params'],dict(object_id=life.oid,format='xml',scoped=True,
                    context_names=[],managed_form_stream_only=True))
                ids=[];key=life.oid
                while key!=native.ZERO:
                    ids.append(key)
                    key=native.val(life.case.objects[key][0][3])
                stream=life.oid+'.0'
                sourced.add(stream)
                result=life.model.fetch(ids,[dict(owner_id=life.oid,name=stream)])
                result.pop('context')
                result.update(description=life.case.sources['description'],context_unavailable=False,
                    snapshots=list(result['snapshots'].values()),descriptions={
                        oid:dict(class_id=native.val(row[0][2]),parent_id=native.val(row[0][3]),name=native.val(row[0][9]))
                        for oid,row in life.case.objects.items() if oid in ids})
            else:raise AssertionError('Unexpected repository action: '+query['action'])
            return result
        def execute(value):
            try:
                checked=cli.validate(value);Path(checked['params']['output_directory']).mkdir()
                return dict(schema=1,ok=True,action=checked['action'],result=cli.backend(checked,config))
            except Exception as error:errors.append(repr(error));raise
        with mock.patch.object(cli,'python_repository_backend',side_effect=transport), \
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF during addressed preparation')):
            if mcp_call:
                buffer=io.BytesIO();server=mcp.Server(execute,buffer)
                try:
                    server.receive(dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion=mcp.PROTOCOL,capabilities={},clientInfo=dict(name='fixture',version='1'))))
                    server.receive(dict(jsonrpc='2.0',method='notifications/initialized'))
                    server.receive(dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name='crs_changes_prepare',arguments=dict(profile='fixture',**params))))
                finally:server.pool.shutdown(wait=True)
                reply=next(row['result'] for row in map(json.loads,buffer.getvalue().splitlines()) if row.get('id')==2)
                self.assertFalse(reply['isError'],errors or reply);result=reply['structuredContent']['result']
            else:result=execute(request)['result']
        self.assertFalse(result['captured'] or result['committed'])
        if revision_probe:
            probe=calls.pop(0)
            self.assertEqual(probe['action'],'partial.sources')
            self.assertEqual(probe['params'],dict(snapshot_ids=[life.oid],streams=[],include_context=False))
        if compact_append:
            self.assertEqual([call['action'] for call in calls],['partial.sources','objects.check'])
            self.assertEqual(calls[0]['params'],dict(snapshot_ids=[life.oid],streams=[],include_context=False,
                include_inventory=True))
        elif scoped_donor:
            self.assertEqual([call['action'] for call in calls],['objects.sources','objects.check'])
        else:
            self.assertTrue(calls);self.assertEqual(calls[0]['action'],'partial.sources')
            self.assertEqual(calls[0]['params'],dict(snapshot_ids=[],streams=[]))
            self.assertEqual(sum(call['params'].get('include_context',True) for call in calls if call['action']=='partial.sources'),1)
            self.assertTrue(all(not call['params'].get('include_context',True) for call in calls[1:]
                                if call['action']=='partial.sources'))
            self.assertTrue(all(call['params']['expected_repository_version']==life.case.sources['repository_version'] for call in calls[1:]
                                if call['action']=='partial.sources'))
        saved=commit_artifacts.artifact(output);life.assert_saved_readback(output,saved)
        streams={row['name'] for query in calls if query['action']=='partial.sources' for row in query['params']['streams']}
        return result,saved,streams|sourced

    def inventory(self):
        def token(value):
            return uuid.UUID(value).bytes_le.hex()+'00000000'
        result={}
        for oid,docs in self.life.case.objects.items():
            fields=list(map(native.val,docs[0][:11]))
            result[oid]=dict(id=oid,class_id=fields[2],parent_id=fields[3],owner_id=fields[4],
                version=int(fields[5]),own_version=int(fields[6]),original=token(fields[7]),local=token(fields[8]),
                name=fields[9],pos=int(fields[10]),deleted=False)
        return result

    def test_catalog_append_with_module_matches_full_graph_from_root_only(self):
        life=self.life
        new,path=life.add_catalog()
        module=path.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True,exist_ok=True)
        module.write_text('// New catalog module\n',encoding='utf-8-sig')
        sent=self.compare_append('Catalog',life.model.oid,new)
        self.assertIn(new+'.0',sent[new][2])

    def test_document_append_with_form_matches_full_graph_from_root_only(self):
        old,new,form,_=self.add_document_with_form(self.life.root_source())
        sent=self.compare_append('Document',old,new,form)
        self.assertIn(form+'.0',sent[form][2])

    def add_document_with_form(self,root):
        life=self.life
        cls=fixture.metadata_identifiers.class_id('Document')
        old,=(key for key,docs in life.case.objects.items() if native.val(docs[0][2])==cls)
        life.root_view.declaration(old)
        source,=(life.root_view.frozen/'Documents').glob('*.xml')
        new,path=life.add_root_member(root,source.read_bytes(),'AddedDocument')
        form,declaration=life.add_form(owner=path)
        return old,new,form,declaration.with_suffix('')/'Ext/Form.xml'

    def test_new_document_form_and_referenced_new_catalog_share_one_compact_read(self):
        life=self.life
        catalog,_=life.add_catalog()
        root=life.working/'Configuration.xml'
        old,document,form,layout=self.add_document_with_form(root)
        request,_=life.form_reference_request(type_name='cfg:CatalogRef.AddressedCatalog')
        layout.write_bytes((Path(request['directory'])/'CommonForms/CRSAPI_StartPage/Ext/Form.xml').read_bytes())
        root.unlink()
        partial_baseline.json_file(life.working/'Configuration.Children.json',dict(schema=1,collections={
            'Catalog':dict(before=[life.model.oid],after=[life.model.oid,catalog]),
            'Document':dict(before=[old],after=[old,document])}))
        sent,packet=self.compare_compact({catalog,document,form})
        proof=next(row for row in packet['verification'] if row['id']==form)
        self.assertEqual(set(proof['relations']),{catalog,document})
        self.assertIn(form+'.0',sent[form][2])

    def test_full_template_preserves_appended_order_independently_of_file_order(self):
        from crs_tools.changes import root_registration_edits

        life=self.life
        first,_=life.add_catalog()
        root=life.working/'Configuration.xml'
        second,_=life.add_root_member(root,life.case.original[life.model.name],'NewCatalog')
        root.unlink()
        plan=root_registration_edits.template_from_body(life.root_view.data,life.model.image[life.oid],life.request['platform'])
        row=plan['collections']['Catalog']
        row['after'].extend([second,first])
        partial_baseline.json_file(life.working/root_registration_edits.PLAN_FILE,plan)
        sent,packet=self.compare_compact({first,second})
        positions={second:len(row['before']),first:len(row['before'])+1}
        self.assertEqual({key:int(native.val(sent[key][0][0][10])) for key in positions},positions)
        self.assertEqual({r['id']:r['pos'] for r in packet['requested'] if r['id'] in positions},positions)

    def root_text_plan(self, *, append=False, stale=False):
        from crs_tools.changes import root_registration_edits

        life=self.life
        root=life.root_source()
        plan=root_registration_edits.template_from_body(life.root_view.data,life.model.image[life.oid],life.request['platform'])
        created=set()
        if append:
            oid,_=life.add_root_member(root,life.case.original[life.model.name],'NewCatalog')
            created.add(oid)
            plan['collections']['Catalog']['after'].append(oid)
            plan['properties']['Comment']['after']='Release with a catalog'
        root.unlink()
        version=plan['properties']['Version']
        version['after']='9.8.7'
        if stale:version['before']='1.0.0.999'
        partial_baseline.json_file(life.working/root_registration_edits.PLAN_FILE,plan)
        return created

    def test_root_text_only_matches_full_graph(self):
        sent,packet=self.compare_compact(self.root_text_plan(),mcp_call=True)
        self.assertEqual(packet['version_code'],'9.8.7')
        self.assertEqual(set(sent),{self.life.oid})

    def test_root_text_without_exportable_declaration_matches_full_graph(self):
        created=self.root_text_plan()
        self.life.make_root_opaque()
        sent,packet=self.compare_compact(created)
        self.assertEqual(packet['version_code'],'9.8.7')
        self.assertFalse(sent[self.life.oid][2])

    def test_root_text_with_catalog_matches_full_graph(self):
        from crs_tools.metadata import native_configuration_reader as reader

        sent,packet=self.compare_compact(self.root_text_plan(append=True))
        self.assertEqual(packet['version_code'],'9.8.7')
        root=self.life.oid
        docs=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
        fields=reader.text_property_fields(docs,root,self.life.request['platform'])
        self.assertEqual(native.val(fields['Comment']),'Release with a catalog')

    def test_root_text_stale_value_rejected_before_compilation(self):
        self.root_text_plan(stale=True)
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Stale plan compiled')), \
                mock.patch.object(self,'inventory',wraps=self.inventory) as inventory:
            with self.assertRaisesRegex(ValueError,'text property changed'):
                self.invoke(compact_append=True)
            inventory.assert_called_once_with()

    def test_root_text_rechecks_source_before_publishing(self):
        self.root_text_plan()
        with self.assertRaisesRegex(ValueError,'addressed source changed during preparation'):
            self.invoke(compact_append=True,final_override=dict(local='ff'*20))
        self.assertFalse(list(self.life.case.work.glob('public-*/*')))

    def test_root_text_verifies_expected_version_before_compilation(self):
        self.root_text_plan()
        self.life.request['expected_version']+=1
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Stale source compiled')):
            with self.assertRaisesRegex(ValueError,'Addressed source version changed'):
                self.invoke(compact_append=True)

    def test_root_text_rejects_mixed_read_before_compilation(self):
        self.root_text_plan()
        fetch=self.life.model.fetch
        def changed(ids,streams):
            return dict(fetch(ids,streams),repository_version_after=str(uuid.uuid4()))
        with mock.patch.object(self.life.model,'fetch',side_effect=changed), \
                mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Mixed read compiled')):
            with self.assertRaisesRegex(ValueError,'Repository changed before compact root preparation'):
                self.invoke(compact_append=True)

    def test_existing_form_uuid_forces_a_pinned_full_read_before_binding(self):
        life=self.life
        old,document,form,_=self.add_document_with_form(life.root_source())
        (life.working/'Configuration.xml').unlink()
        partial_baseline.json_file(life.working/'Configuration.Children.json',dict(schema=1,collections={
            'Document':dict(before=[old],after=[old,document])}))
        inventory=self.inventory()
        inventory[form]=dict(inventory[old],id=form)
        fetch=life.model.fetch
        def changed(ids,streams):
            result=fetch(ids,streams)
            if not ids:result['repository_version_after']=str(uuid.uuid4())
            return result
        with mock.patch.object(self,'inventory',return_value=inventory), \
                mock.patch.object(life.model,'fetch',side_effect=changed) as reader, \
                mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Compiled a stale group')):
            with self.assertRaisesRegex(ValueError,'Repository changed before addressed bootstrap context read'):
                self.invoke()
            self.assertEqual(reader.call_args_list,[mock.call([life.oid],[]),mock.call([],[])])

    def test_new_document_form_referencing_existing_catalog_still_reads_context(self):
        life=self.life
        old,document,form,layout=self.add_document_with_form(life.root_source())
        catalog=life.model.oid
        request,_=life.form_reference_request(type_name='cfg:CatalogRef.'+native.val(life.case.objects[catalog][0][9]))
        layout.write_bytes((Path(request['directory'])/'CommonForms/CRSAPI_StartPage/Ext/Form.xml').read_bytes())
        (life.working/'Configuration.xml').unlink()
        partial_baseline.json_file(life.working/'Configuration.Children.json',dict(schema=1,collections={
            'Document':dict(before=[old],after=[old,document])}))
        result,saved,_=self.invoke(mcp_call=True)
        self.assertNotIn('compact_root_inventory',result['plan']['compilation_context'])
        proof=next(row for row in saved['packet']['verification'] if row['id']==form)
        self.assertEqual(set(proof['relations']),{catalog,document})

    def test_compact_append_rejects_stale_members_before_compilation(self):
        life=self.life
        new,_=life.add_catalog()
        (life.working/'Configuration.xml').unlink()
        partial_baseline.json_file(life.working/'Configuration.Children.json',dict(schema=1,collections={
            'Catalog':dict(before=[],after=[new])}))
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Stale plan compiled')), \
                mock.patch.object(self,'inventory',wraps=self.inventory) as inventory:
            with self.assertRaisesRegex(ValueError,'Root collection changed'):
                self.invoke(compact_append=True)
            inventory.assert_called_once_with()

    def compare_append(self,kind,old,new,*children):
        life=self.life
        (life.working/'Configuration.xml').unlink()
        partial_baseline.json_file(life.working/'Configuration.Children.json',dict(schema=1,collections={
            kind:dict(before=[old],after=[old,new])}))
        return self.compare_compact({new,*children})[0]

    def compare_compact(self,created,*,mcp_call=False):
        life=self.life
        complete=life.prepare()
        result,saved,_=self.invoke(compact_append=True,mcp_call=mcp_call)
        actual=saved['packet']
        for field in ('changed_ids','new_ids','removed_ids','version_code'):
            self.assertEqual(actual[field],complete[field],field)
        self.assertEqual({row['id']:row for row in actual['verification']},
                         {row['id']:row for row in complete['verification']})
        def retained(dto):
            return {row['id']:row for row in dto['requested'] if row['id'] not in created and row['id']!=life.oid}
        self.assertTrue(retained(complete))
        self.assertEqual(retained(actual),retained(complete))
        expected=fixture.packet_objects(complete)
        self.assertTrue(result['plan']['compilation_context']['compact_root_inventory'])
        packet=Path(result['packet_file'])
        sent=fixture.packet_objects(dict(data=base64.b64encode(packet.read_bytes()).decode()))
        self.assertEqual(set(sent),{life.oid,*created})
        self.assertEqual(set(sent),set(expected))
        for oid in sent:
            self.assertEqual(sent[oid][1:],expected[oid][1:])
        return sent,actual

    def test_single_catalog_module_uses_mcp_cli_and_only_the_requested_stream(self):
        from crs_tools.exports.export_coverage import _module
        from crs_tools.changes.module_commit import module_companions
        from test_module_commit import native_module
        from test_partial_structure_preparation import packet_objects
        from crs_tools.changes.xml_compare import file_equal

        life=self.life;owner,key,name=life.metadata_module_group(root_edit=False,owner_edit=False)
        (life.working/'Configuration.xml').unlink();self.select(owner)
        info=b'\xef\xbb\xbf{3,1,0,"source-info",0}'
        life.model.image[key]=native_module(_module(life.model.image[key]),info=info)
        target=(life.working/name).read_bytes()
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{key});self.assertEqual(saved['packet']['changed_ids'],[owner])
        self.assertEqual(result['plan']['changed_files'],[name]);self.assertEqual(result['plan']['compiler'],'ibcmd-overlay-addressed-metadata')
        packet=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        raw=packet_objects(dict(data=packet))[owner][2][key]
        self.assertEqual(module_companions(raw),{'info':info})
        self.assertEqual(_module(raw),target.decode('utf-8-sig'))

        created,_=life.add_form('ScopedInfoForm')
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{key});self.assertEqual(saved['packet']['new_ids'],[created])
        self.assertEqual(result['plan']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        packet=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        raw=packet_objects(dict(data=packet))[owner][2][key]
        self.assertEqual(module_companions(raw),{'info':info})
        self.assertTrue(file_equal(name,_module(raw).encode(),target))

    def test_http_service_lifecycle_preserves_inline_identities_and_module(self):
        from crs_tools.exports.export_coverage import _module
        from crs_tools.repository.metadata_context import children as registered_children
        from crs_tools.metadata.metadata_structure import profile
        from test_partial_structure_preparation import packet_objects
        from xml.etree import ElementTree as ET
        from crs_tools.changes.xml_compare import file_equal

        life = self.life
        configuration = life.root_source()
        root = life.oid
        fixture_path = Path(__file__).with_name('fixtures') / 'compiled_http_service.json'
        case = json.loads(fixture_path.read_text(encoding='utf-8'))
        oid = case['object_id']
        stream_name = oid+'.0'
        name = 'CRSAPI_HTTPService'
        definition = life.working / 'HTTPServices' / (name+'.xml')
        module = definition.with_suffix('') / 'Ext/Module.bsl'
        module.parent.mkdir(parents=True)

        original_root = configuration.read_bytes()
        xml = original_root.decode('utf-8-sig')
        document, scopes = xml_namespaces.parse(xml)
        q = life.model.inline.q
        children = document[0].find(q+'ChildObjects')
        ET.SubElement(children,q+'HTTPService').text = name
        order = [row['xml_name'] for row in profile('Configuration')['collections']]
        children[:] = sorted(children,key=lambda child:order.index(child.tag.removeprefix(q)))
        configuration.write_text(xml_namespaces.render(document,xml,scopes),encoding='utf-8')
        untouched = {key:value for key,value in life.model.image.items() if key != root}

        identities = case['ids']
        retained = {identities['URLTemplate'],identities['Method']}
        stages = [('create',retained),('edit',retained|{identities['SecondMethod']}),('prune',retained)]
        for stage, features in stages:
            with self.subTest(stage=stage):
                row = case['stages'][stage]
                text = _module(bytes.fromhex(row['stream_hex']))
                definition.write_text(row['xml'],encoding='utf-8')
                module.write_bytes(text.encode('utf-8'))
                result, saved, _ = self.invoke(mcp_call=True)
                packet = saved['packet']
                wire = base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii')
                dto = dict(packet,data=wire)
                outgoing = packet_objects(dto)
                if stage == 'create':
                    self.assertEqual(packet['new_ids'],[oid])
                    self.assertEqual(packet['changed_ids'],[root])
                    self.assertEqual(set(outgoing),{root,oid})
                    self.assertIn(oid,dict(registered_children(outgoing[root][0][0])))
                else:
                    self.assertEqual(packet['new_ids'],[])
                    self.assertEqual(packet['changed_ids'],[oid])
                    self.assertEqual(set(outgoing),{oid})
                docs, _, streams = outgoing[oid]
                self.assertEqual({native.val(item) for item in docs[0][13][1:]},features)
                self.assertEqual(set(streams),{stream_name})
                relative_module = module.relative_to(life.working).as_posix()
                self.assertTrue(file_equal(relative_module,_module(streams[stream_name]).encode('utf-8'),
                                           text.encode('utf-8')))
                life.promote_locally(dto)
                if stage == 'create':
                    configuration.unlink()
                    self.select(oid)

        self.select(root)
        configuration.write_bytes(original_root)
        definition.unlink()
        module.unlink()
        result, saved, _ = self.invoke(mcp_call=True)
        packet = saved['packet']
        self.assertEqual(packet['removed_ids'],[oid])
        self.assertEqual(packet['changed_ids'],[root])
        wire = base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii')
        life.promote_locally(dict(packet,data=wire))
        self.assertNotIn(oid,dict(registered_children(life.case.objects[root][0])))
        self.assertEqual({key:value for key,value in life.model.image.items() if key != root},untouched)

    def test_root_resource_removal_uses_mcp_with_only_the_plan(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH
        from test_partial_structure_preparation import packet_objects

        life=self.life;life.root_source().unlink();root=life.oid
        versions=life.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        partial_baseline.json_file(life.working/ROOT_RESOURCE_PLAN,dict(schema=1,remove={PATH:versions[key]}))
        result,saved,streams=self.invoke(mcp_call=True)
        homepage,=(name for name in versions if name.endswith('.8'))
        self.assertEqual(streams,{key,homepage})
        self.assertEqual(result['plan']['deleted_files'],[PATH])
        self.assertFalse(result['plan']['changed_files'])
        self.assertEqual(saved['packet']['changed_ids'],[root])
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        docs,body,payloads=packet_objects(packet)[root]
        self.assertEqual(body,life.model.image[root]);self.assertFalse(payloads)
        self.assertEqual({native.val(name) for name in docs[0][11][1::2]},versions.keys()-{key})
        self.assertEqual(set(partial_baseline.scan(life.working)),{ROOT_RESOURCE_PLAN})

    def test_root_resource_removal_seals_native_packet_when_mcp_cannot_export_root(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH

        life=self.life;life.opaque_root_source();root=life.oid
        versions=life.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        partial_baseline.json_file(life.working/ROOT_RESOURCE_PLAN,dict(schema=1,remove={PATH:versions[key]}))
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{key})
        self.assertTrue(result['plan']['native_root_resource_removal'])
        self.assertEqual(result['files'],[dict(path=PATH,action='delete')])
        self.assertEqual(saved['packet']['changed_ids'],[root])
        self.assertEqual(saved['packet']['verification'][0]['body_sha256'],hashlib.sha256(life.model.image[root]).hexdigest())

    def test_root_resources_are_compiled_in_one_mcp_packet_without_root_xml(self):
        from crs_tools.changes import object_resources
        from test_partial_structure_preparation import packet_objects

        life=self.life;life.root_source().unlink();root=life.oid
        versions=life.root_view.rows[root]['externals']
        home,=(name for name in versions if name.endswith('.8'))
        object_resources.read_source(life.root_view,root,{home})
        name='Ext/HomePageWorkArea.xml'
        module='Ext/SessionModule.bsl'
        path=life.working/name;path.parent.mkdir(exist_ok=True)
        raw=(life.root_view.frozen/name).read_bytes()
        path.write_bytes(raw.replace(b'<Height>10</Height>',b'<Height>24</Height>'))
        (life.working/module).write_bytes(b'// Addressed root module\n')
        life.make_root_opaque()
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{home})
        self.assertEqual(saved['packet']['changed_ids'],[root])
        self.assertEqual(result['files'],[dict(path=name,action='modify'),dict(path=module,action='create')])
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        docs,body,payloads=packet_objects(packet)[root]
        self.assertEqual(body,life.model.image[root])
        self.assertEqual(set(payloads),{home,home.removesuffix('.8')+'.7'})
        self.assertEqual({row['name'] for row in saved['packet']['externals'] if row['action']==0},versions.keys()-{home})

    def test_root_resource_removal_and_edit_share_the_same_mcp_snapshot_and_packet(self):
        from crs_tools.changes import object_resources
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH
        from test_partial_structure_preparation import packet_objects

        life=self.life;life.root_source().unlink();root=life.oid
        versions=life.root_view.rows[root]['externals']
        home,=(key for key in versions if key.endswith('.8'))
        removed,=(key for key in versions if key.endswith('.f'))
        object_resources.read_source(life.root_view,root,{home})
        name='Ext/HomePageWorkArea.xml'
        path=life.working/name;path.parent.mkdir(exist_ok=True)
        raw=(life.root_view.frozen/name).read_bytes()
        path.write_bytes(raw.replace(b'<Height>10</Height>',b'<Height>24</Height>'))
        life.make_root_opaque()
        partial_baseline.json_file(life.working/ROOT_RESOURCE_PLAN,dict(schema=1,remove={PATH:versions[removed]}))
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{home,removed})
        self.assertEqual([{item['name'] for item in rows} for _,rows in life.calls if rows],[{home,removed}])
        self.assertEqual(result['files'],[dict(path=name,action='modify'),dict(path=PATH,action='delete')])
        self.assertEqual(result['plan']['root_resource_removals'],{PATH:versions[removed]})
        self.assertEqual(saved['packet']['changed_ids'],[root])
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        docs,body,payloads=packet_objects(packet)[root]
        self.assertEqual(body,life.model.image[root])
        self.assertEqual(set(payloads),{home})
        self.assertEqual({native.val(value) for value in docs[0][11][1::2]},{home})
        self.assertFalse((Path(result['packet_file']).parent/'submitted'/ROOT_RESOURCE_PLAN).exists())

    def test_existing_form_and_root_home_page_share_one_mcp_packet(self):
        from crs_tools.changes import packet_builder
        from test_partial_structure_preparation import packet_objects

        life=self.life
        form,layout,home,path=life.root_home_page_and_form()
        root=life.oid
        versions=life.root_view.rows[root]['externals']
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(assemble.call_count,1)
        self.assertEqual(streams,{home,form+'.0'})
        self.assertEqual(saved['packet']['changed_ids'],sorted([root,form]))
        self.assertEqual(result['plan']['changed_files'],sorted([layout,path]))
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        changed=packet_objects(packet)
        for key,stream in ((root,home),(form,form+'.0')):
            _,body,payloads=changed[key]
            self.assertEqual(body,life.model.image[key])
            self.assertEqual(set(payloads),{stream})
        self.assertEqual({row['name'] for row in saved['packet']['externals'] if row['action']==0},versions.keys()-{home})

    def test_nested_form_lifecycle_uses_native_root_context(self):
        from test_partial_structure_preparation import packet_objects

        life=self.life;owner=life.oid
        life.opaque_root_source();root=life.oid
        self.select(owner)
        parent=life.working/life.model.name;parent.parent.mkdir(exist_ok=True)
        parent.write_bytes(life.case.original[life.model.name])
        form,path=life.add_form()
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertFalse(streams)
        self.assertTrue(result['plan']['compilation_context']['native_root'])
        self.assertEqual(saved['packet']['new_ids'],[form])
        self.assertEqual(saved['packet']['changed_ids'],[owner])
        created=dict(saved['packet'],data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        self.assertEqual(set(packet_objects(created)),{owner,form})
        self.assertFalse((Path(result['packet_file']).parent/'submitted/Configuration.xml').exists())
        life.promote_locally(created)
        life.remove_form(path)
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertTrue(life.root_view.rows[root]['externals'].keys()<=streams)
        self.assertEqual(saved['packet']['removed_ids'],[form])
        self.assertEqual(saved['packet']['changed_ids'],[owner])
        self.assertEqual({row['id'] for row in saved['sources']},{owner,form})

    def test_new_form_uses_a_local_compiled_cf_through_mcp(self):
        import shutil
        from test_partial_structure_preparation import packet_objects

        life=self.life
        owner=life.oid
        form,declaration=life.add_form('AddressedDonorForm')
        layout=declaration.with_suffix('')/'Ext/Form.xml'
        original=layout.read_bytes()
        target=original.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
        self.assertNotEqual(target,original)
        layout.write_bytes(target)
        donor=life.case.work/'native-form.cf'
        execute=ibcmd_backend.Compiler.execute

        def save_candidate(compiler,*args,**kwargs):
            result=execute(compiler,*args,**kwargs)
            if args[:2]==('cf','bootstrap') and Path(args[3]).name=='compiled.cf':
                shutil.copyfile(args[3],donor)
            return result

        with mock.patch.object(ibcmd_backend.Compiler,'execute',save_candidate):
            ordinary=life.prepare()
        self.assertEqual(ordinary['new_ids'],[form])
        key=form+'.0'
        result,good,support_streams=self.invoke(mcp_call=True,form_cf=str(donor))
        self.assertFalse(support_streams)
        self.assertFalse(result['baseline_required'] or result['plan']['complete_cf_required'])
        self.assertEqual(good['packet']['new_ids'],[form])
        self.assertEqual(result['plan']['supplied_form_records'],[key])
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        docs,_,streams=packet_objects(packet)[form]
        self.assertEqual(native.val(docs[0][3]),owner)
        self.assertEqual(streams,cf_records.read_records(donor,{key}))
        wrong_parent=life.case.work/'missing-registration.cf'
        cf_records.replace_records(donor,wrong_parent,{owner:life.model.image[owner]})
        life.request['form_cf']=str(wrong_parent)
        with self.assertRaisesRegex(ValueError,'requested parent'):
            life.prepare()
        life.request['form_cf']=str(donor)
        layout.write_bytes(original)
        with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
            life.prepare()

    def test_native_root_registration_cycle_without_materializing_sibling_xml(self):
        from crs_tools.metadata import native_collections
        from crs_tools.changes import root_registration_edits as registrations
        from test_partial_structure_preparation import packet_objects

        life=self.life
        created,path=life.add_catalog()
        (life.working/'Configuration.xml').unlink()
        life.make_root_opaque()
        root=life.oid
        cls=registrations.classes()['Catalog']
        owners={key:native.val(docs[0][2]) for key,docs in life.case.objects.items()
                if native.val(docs[0][3])==root}
        original=life.model.image[root]
        _,groups,_=native_collections.groups(original,root,'Configuration',life.request['platform'])
        before=groups[cls]
        plan_file=life.working/registrations.PLAN_FILE

        def stage(old,new,*,compact=False):
            partial_baseline.json_file(plan_file,dict(schema=1,collections={'Catalog':dict(before=old,after=new)}))
            result,saved,_=self.invoke(mcp_call=True,compact_append=compact)
            output=Path(result['packet_file']).parent
            packet=dict(saved['packet'],data=base64.b64encode((output/'packet.bin').read_bytes()).decode('ascii'))
            self.assertFalse((output/'submitted'/'Configuration.xml').exists())
            self.assertIn(registrations.PLAN_FILE,result['plan']['diff'])
            self.assertTrue(result['plan']['compilation_context']['native_root'])
            self.assertEqual(result['plan']['root_registrations']['Catalog'],dict(before=old,after=new))
            return result,packet,packet_objects(packet)

        result,packet,sent=stage(before,before+[created],compact=True)
        self.assertEqual(set(sent),{root,created})
        self.assertTrue(set(before).isdisjoint(result['plan']['compilation_context']['object_ids']))
        self.assertEqual(packet['new_ids'],[created])
        self.assertEqual(result['plan']['root_collection_proof'],native_collections.verify_root_transplant(
            original,sent[root][1],root,life.request['platform'],owners,{cls:before+[created]},carried={cls:before}))
        self.assertEqual(sent[root][2],{})
        life.promote_locally(packet)
        path.unlink()
        result,packet,sent=stage(before+[created],[created]+before)
        self.assertEqual(set(result['plan']['position_ids']),set(before)|{created})
        for key in set(sent)-{root}:
            self.assertEqual(sent[key][1:],(life.model.image[key],{}))
        life.promote_locally(packet)
        result,packet,sent=stage([created]+before,before)
        self.assertEqual(packet['removed_ids'],[created])
        self.assertEqual(sent[root][1],original)

    def test_native_root_registration_refuses_stale_and_referenced_deletion(self):
        from crs_tools.metadata import native_collections
        from crs_tools.changes import root_registration_edits as registrations

        life=self.life
        life.opaque_root_source()
        root=life.oid
        _,groups,_=native_collections.groups(life.model.image[root],root,'Configuration',life.request['platform'])
        before=groups[registrations.classes()['Catalog']]
        plan_file=life.working/registrations.PLAN_FILE
        added=str(uuid.uuid4())
        partial_baseline.json_file(plan_file,dict(schema=1,collections={'Catalog':dict(before=[],after=[added])}))
        with self.assertRaisesRegex(ValueError,'Root collection changed'):
            life.prepare()
        partial_baseline.json_file(plan_file,dict(schema=1,collections={'Catalog':dict(before=before,after=[])}))
        with self.assertRaisesRegex(ValueError,'references deleted metadata'):
            life.prepare()

    def test_native_root_collection_and_homepage_replace_one_reference(self):
        from crs_tools.changes import packet_builder
        from crs_tools.changes import root_registration_edits
        from crs_tools.metadata.native_resource_references import references
        from test_addressed_collections import AddressedCollectionTests
        from test_partial_structure_preparation import packet_objects

        model=AddressedCollectionTests()
        model.life=self.life
        new,old,key=model.common_form_replacement()
        life=self.life;root=life.oid
        (life.working/'Configuration.xml').unlink()
        life.make_root_opaque()
        partial_baseline.json_file(life.working/root_registration_edits.PLAN_FILE,
            dict(schema=1,collections={'CommonForm':dict(before=[old],after=[new])}))
        page=life.working/'Ext/HomePageWorkArea.xml'
        original_page=page.read_bytes()
        page.unlink()
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling reference reached packaging')):
            with self.assertRaisesRegex(ValueError,'references deleted metadata'):
                life.prepare()
        page.write_bytes(original_page)
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result,saved,_=self.invoke(mcp_call=True)
        assemble.assert_called_once()
        packet=saved['packet']
        self.assertEqual(packet['new_ids'],[new])
        self.assertEqual(packet['removed_ids'],[old])
        self.assertEqual(packet['changed_ids'],[root])
        self.assertEqual(result['plan']['root_resource_changes'],[key])
        self.assertIn('Ext/HomePageWorkArea.xml',result['plan']['changed_files'])
        self.assertIn('Ext/HomePageWorkArea.xml',result['plan']['diff'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii')
        sent=packet_objects(dict(data=data))
        self.assertEqual(set(sent),{root,new})
        self.assertIn(new,references('home-page',sent[root][2][key]))
        self.assertNotIn(old,references('home-page',sent[root][2][key]))
        self.assertEqual(set(sent[root][2]),{key})
        self.assertEqual(native.metadata_relations(sent[root][0][0][14])[new],1)

    def test_native_root_collection_and_versioned_homepage_removal(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.root_registration_edits import PLAN_FILE

        life=self.life
        form,_,stream,homepage=life.root_home_page_and_form()
        root=life.oid
        partial_baseline.json_file(life.working/PLAN_FILE,
            dict(schema=1,collections={'CommonForm':dict(before=[form],after=[])}))
        control=life.working/ROOT_RESOURCE_PLAN
        partial_baseline.json_file(control,dict(schema=1,remove={homepage:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'competing local changes'):life.prepare()
        for path in life.working.rglob('*'):
            if path.is_file() and path not in (control,life.working/PLAN_FILE):path.unlink()
        with self.assertRaisesRegex(ValueError,'resource version changed'):life.prepare()
        version=life.root_view.rows[root]['externals'][stream]
        partial_baseline.json_file(control,dict(schema=1,remove={homepage:version}))
        result,saved,_=self.invoke(mcp_call=True)
        self.assertEqual(saved['packet']['removed_ids'],[form])
        self.assertEqual(saved['packet']['changed_ids'],[root])
        self.assertEqual(result['plan']['root_resource_removals'],{homepage:version})
        self.assertNotIn(stream,{row['name'] for row in saved['packet']['externals']})

    def test_reoccupied_command_path_exposes_deletion_and_move_through_mcp(self):
        from crs_tools.exports import configuration_export

        life=self.life
        resource=resources.ObjectResourceTests()
        resource.life=life
        q=configuration_export.Q
        def commands(tree):
            return [row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command'][:2]
        tree,_=xml_namespaces.parse((life.working/life.model.name).read_text(encoding='utf-8-sig'))
        keys=[row.get('uuid')+'.2' for row in commands(tree)]
        view=resource.source_resource(life.oid,set(keys))
        declaration=life.working/view.data['objects'][life.oid]['definition']['path']
        raw=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        first,second=commands(tree)
        tree[0].find(q+'ChildObjects').remove(second)
        first.find(q+'Properties/'+q+'Name').text=second.findtext(q+'Properties/'+q+'Name')
        declaration.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        previous,current=(view.data['entries'][key]['outputs'][0] for key in keys)
        (life.working/current).write_bytes((life.working/previous).read_bytes())
        (life.working/previous).unlink()

        result,saved,_=self.invoke(mcp_call=True)
        self.assertEqual([row for row in result['files'] if row['path'].endswith('.bsl')],
                         [dict(path=current,action='delete'),
                          dict(path=current,action='rename',previous_path=previous,content_changed=False)])
        self.assertEqual({row['name']:row['action'] for row in saved['packet']['externals'] if row['name'] in keys},
                         {keys[0]:0})

    def test_native_root_renames_owner_and_form_without_sending_the_root(self):
        self.check_native_root_rename(add_member=False)

    def test_native_root_combines_rename_creation_and_changed_positions(self):
        self.check_native_root_rename(add_member=True)

    def test_native_root_rename_retains_unsubmitted_form_and_stream(self):
        from crs_tools.metadata import native_collections
        from crs_tools.changes import root_registration_edits as registrations
        from test_partial_structure_preparation import packet_objects

        life=self.life
        form,name=life.rename_owner_with_form()
        (life.working/'Configuration.xml').unlink()
        life.make_root_opaque()
        root,owner=life.oid,life.model.oid
        _,groups,_=native_collections.groups(life.model.image[root],root,'Configuration',life.request['platform'])
        before=groups[registrations.classes()['Catalog']]
        partial_baseline.json_file(life.working/registrations.PLAN_FILE,
                                   dict(schema=1,collections={'Catalog':dict(before=before,after=before)}))
        children=life.working/'Catalogs'/name/'Forms'
        submitted={path:path.read_bytes() for path in children.rglob('*') if path.is_file()}
        for path in submitted:path.unlink()
        layout=next(path for path in submitted if path.name=='Form.xml')
        layout.write_bytes(submitted[layout])
        with self.assertRaisesRegex(ValueError,'Missing or inconsistent new partial declaration'):
            life.prepare()
        layout.unlink()

        current=life.case.objects[form][0]
        result,saved,streams=self.invoke(mcp_call=True)
        packet=saved['packet']
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii')
        sent=packet_objects(dict(data=data))
        self.assertEqual(set(sent),{owner,form})
        self.assertFalse(packet['new_ids'] or packet['removed_ids'])
        self.assertEqual(result['plan']['retained_descendants'],[form])
        self.assertNotIn(form+'.0',streams)
        self.assertIn(name,native.val(sent[form][0][0][15]))
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),native.metadata_relations(current[14]))
        self.assertEqual(sent[form][1:],(life.model.image[form],{}))
        retained=next(row for row in packet['externals'] if row['name']==form+'.0')
        self.assertEqual(retained['action'],0)
        self.assertEqual(retained['version'],uuid.UUID(native.val(current[11][2])).bytes_le.hex()+'00000000')

    def check_native_root_rename(self, *, add_member):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_collections
        from crs_tools.changes import root_registration_edits as registrations
        from test_partial_structure_preparation import packet_objects

        life=self.life
        form,name=life.rename_owner_with_form()
        (life.working/'Configuration.xml').unlink()
        life.make_root_opaque()
        root,owner=life.oid,life.model.oid
        root_body=life.model.image[root]
        cls=registrations.classes()['Catalog']
        _,groups,_=native_collections.groups(root_body,root,'Configuration',life.request['platform'])
        before=groups[cls]
        created=None
        if add_member:
            sample=fixture.ObjectLifecycleTests()
            sample.setUp()
            self.addCleanup(sample.doCleanups)
            created,path=sample.add_catalog()
            (life.working/'Catalogs'/path.name).write_bytes(path.read_bytes())
        after=[created,*before] if created else before
        partial_baseline.json_file(life.working/registrations.PLAN_FILE,
                                   dict(schema=1,collections={'Catalog':dict(before=before,after=after)}))
        result,saved,_=self.invoke(mcp_call=True)
        packet=saved['packet']
        sent=packet_objects(dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii')))
        self.assertEqual(set(sent),{owner,form,root,created} if created else {owner,form})
        self.assertFalse(packet['removed_ids'])
        self.assertEqual(packet['new_ids'],[created] if created else [])
        self.assertEqual(set(result['plan']['position_ids']),{owner} if created else set())
        self.assertEqual(result['plan']['root_renames'][owner]['after'],name)
        self.assertEqual(native.val(sent[owner][0][0][9]),name)
        self.assertEqual(native.val(sent[form][0][0][3]),owner)
        self.assertIn(name,native.val(sent[form][0][0][15]))
        self.assertEqual(sent[form][1:],(life.model.image[form],{}))
        self.assertFalse(any(row['action']==1 for row in packet['externals'] if row['object_id']==owner))
        if created:
            self.assertEqual(dict(metadata_context.children(sent[root][0][0]))[created],cls)
            expected={oid:native.val(docs[0][2]) for oid,docs in life.case.objects.items()
                      if native.val(docs[0][3])==root}
            native_collections.verify_root_transplant(root_body,sent[root][1],root,
                life.request['platform'],expected,{cls:after})

    def test_single_form_and_its_module_use_mcp_cli_without_all_asset_export(self):
        from test_repository_cache import context

        life=self.life;forms,layouts,modules=life.metadata_form_group()
        root=life.oid
        life.case.objects[forms[0]][0][4]=native.atom(root)
        life.case.fixture['context']=life.case.sources['context']=context(life.case.objects)
        (life.working/'Configuration.xml').unlink();self.select(forms[0])
        declaration=life.working/life.root_view.data['objects'][forms[0]]['definition']['path']
        declaration.unlink()
        result,saved,streams=self.invoke(mcp_call=True,revision_probe=True)
        self.assertEqual(streams,{forms[0]+'.0'});self.assertEqual(saved['packet']['changed_ids'],forms)
        self.assertEqual(result['plan']['changed_files'],sorted(layouts+modules))
        self.assertEqual(saved['packet']['verification'][0]['owner_id'],root)
        self.assertFalse(declaration.exists())

        from crs_tools.build import addressed_content
        from crs_tools.changes import packet_builder
        overlay=addressed_content.overlay;module=life.working/modules[0]
        def change_input(*args,**kwargs):
            output=overlay(*args,**kwargs)
            module.write_bytes(module.read_bytes()+b'\n')
            return output
        with mock.patch.object(addressed_content,'overlay',side_effect=change_input), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Changed files must not be sealed')):
            with self.assertRaisesRegex(ValueError,'lifecycle inputs changed'):life.prepare()

    def test_whole_html_template_uses_mcp_without_a_base_and_reads_only_its_stream(self):
        builder=resources.ObjectResourceTests();builder.life=self.life
        oid,primary=builder.html_template_source(with_attachment=True,attachment_name='a.xml')
        declaration=self.life.working/builder.source_view.data['objects'][oid]['definition']['path']
        declaration.unlink()
        page=primary.with_suffix('')/'index.html';page.write_bytes(b'<html><body>MCP template edit</body></html>')
        attachment=primary.with_suffix('')/'_files/a.xml'
        attachment.write_bytes(b'\xffMCP attachment edit')
        result,saved,streams=self.invoke(mcp_call=True,revision_probe=True)
        self.assertIn('Binary file ', result['diff'])
        self.assertEqual(streams,{oid+'.0'});self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertFalse(result['baseline_required']);self.assertEqual(result['plan']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertFalse(declaration.exists())

    def test_only_whole_form_module_uses_mcp_and_preserves_native_layout(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import partial_form_files
        from test_partial_structure_preparation import packet_objects

        life = self.life
        oid, declaration = life.add_form()
        help_dir = declaration.with_suffix('')/'Ext/Help'
        help_dir.mkdir()
        help_dir.with_suffix('.xml').write_text(
            '<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>',
            encoding='utf-8')
        (help_dir/'ru.html').write_bytes(b'<html><body>Retain form help</body></html>')
        life.promote_locally(life.prepare())
        stream = oid + '.0'
        original = life.model.image[stream]
        self.assertEqual(native.val(native_form_reader.bundle(original)[2]), '')
        for name in partial_baseline.scan(life.working):
            (life.working/name).unlink()
        module = declaration.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir(parents=True)
        path = module.relative_to(life.working).as_posix()
        first = b'Procedure First()\nEndProcedure\n'
        module.write_bytes(first)
        self.select(oid)

        result, saved, streams = self.invoke(mcp_call=True,revision_probe=True)
        self.assertEqual(streams, {stream})
        self.assertEqual(saved['packet']['changed_ids'], [oid])
        self.assertIn((oid+'.1', 0), {(row['name'], row['action']) for row in saved['packet']['externals']})
        self.assertEqual(result['plan']['changed_files'], [path])
        self.assertFalse(result['baseline_required'])
        self.assertEqual(result['plan']['compiler'], 'ibcmd-load-addressed-form-module')
        self.assertEqual(set(partial_baseline.scan(life.working)), {path})
        packet = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        _, body, compiled = packet_objects(dict(data=packet))[oid]
        self.assertEqual(body, life.model.image[oid])
        self.assertEqual(set(compiled), {stream})
        partial_form_files.verify_module_only(original, compiled[stream], path, first)

        life.promote_locally(life.prepare())
        with mock.patch.object(Driver, 'execute', side_effect=AssertionError('No compilation for unchanged BSL')):
            self.assertFalse(life.prepare()['has_changes'])
        for target in (b'Procedure Second()\nEndProcedure\n', b''):
            with self.subTest(target=target):
                module.write_bytes(target)
                previous = life.model.image[stream]
                dto = life.prepare()
                _, body, compiled = packet_objects(dto)[oid]
                self.assertEqual(body, life.model.image[oid])
                partial_form_files.verify_module_only(previous, compiled[stream], path, target)
                life.promote_locally(dto)

        module.write_bytes(first)
        read_fragment = cf_records.read_fragment

        def altered_layout(output):
            records = read_fragment(output)
            records[stream] += b'\n'
            return records

        with mock.patch.object(cf_records, 'read_fragment', side_effect=altered_layout):
            with self.assertRaisesRegex(ValueError, 'changed native layout or service fields'):
                life.prepare()

        wrong = module.parents[2].with_name('AnotherForm')/'Ext/Form/Module.bsl'
        wrong.parent.mkdir(parents=True)
        module.rename(wrong)
        with self.assertRaisesRegex(ValueError, 'does not match the selected managed form'):
            life.prepare()

    def test_dcs_parameter_uses_mcp_and_the_referenced_catalog_without_a_base(self):
        builder=templates.TemplateResourceTests();builder.life=self.life
        builder.resource=resources.ObjectResourceTests();builder.resource.life=self.life
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=builder.source('DataCompositionSchema',templates.schema_xml())
        primary.write_bytes(templates.schema_xml(parameter_type='CatalogRef.'+name))
        result,saved,streams=self.invoke(mcp_call=True,revision_probe=True)
        self.assertEqual(streams,{oid+'.0'});self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertIn(catalog,result['plan']['compilation_context']['object_ids'])
        self.assertFalse(result['baseline_required'])

    def test_spreadsheet_whole_resource_uses_mcp_without_a_base(self):
        builder=templates.TemplateResourceTests();builder.life=self.life
        builder.resource=resources.ObjectResourceTests();builder.resource.life=self.life
        oid,primary=builder.source('SpreadsheetDocument',templates.spreadsheet_xml())
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'MCP cell'))
        result,saved,streams=self.invoke(mcp_call=True,revision_probe=True)
        self.assertEqual(streams,{oid+'.0'});self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertFalse(result['baseline_required'])

    def test_form_metadata_does_not_fetch_its_nonempty_help_bundle(self):
        builder=resources.ObjectResourceTests();builder.life=self.life;oid=builder.help_source(with_attachment=True)
        life=self.life;name=builder.source_view.data['objects'][oid]['definition']['path']
        self.preserved_files={path:(life.working/path).read_bytes() for path in partial_baseline.scan(life.working) if path!=name}
        for path in partial_baseline.scan(life.working):
            if path!=name:(life.working/path).unlink()
        path=life.working/name;raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(life.model.inline.q+'Properties/'+life.model.inline.q+'Comment').text='Lazy form metadata'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.select(oid)
        result,saved,streams=self.invoke()
        self.assertNotIn(oid+'.1',streams);self.assertIn(oid+'.0',streams)
        self.assertEqual(saved['packet']['changed_ids'],[oid]);self.assertEqual(result['plan']['changed_files'],[name])
        self.assertTrue(all(row['action']==0 for row in saved['packet']['externals']))

    def test_single_help_bundle_compiles_through_cli_with_its_whole_payload(self):
        builder=resources.ObjectResourceTests();builder.life=self.life;oid=builder.help_source(with_attachment=True)
        page=next(self.life.working.rglob('*.html'));page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Lazy help edit</p></body>'))
        self.select(oid);result,saved,streams=self.invoke()
        self.assertIn(oid+'.1',streams);self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in saved['packet']['externals'] if row['action']==1],[oid+'.1'])
        self.assertEqual(result['plan']['changed_files'],[page.relative_to(self.life.working).as_posix()])

    def paired_resources(self, *, picture=False, module=False, create=False):
        builder=resources.ObjectResourceTests()
        builder.life=self.life
        help_bundle=builder.first_help if create else builder.help_source
        if module:
            first,stream,_=self.life.metadata_module_group(root_edit=False,owner_edit=False)
            (self.life.working/'Configuration.xml').unlink()
            declaration=self.life.root_view.data['objects'][first]['definition']['path']
        elif picture:
            first,binary=builder.picture_source()
            binary.write_bytes(builder.png((0,255,0)))
            stream=first+'.0'
        else:
            first=help_bundle(kind='Catalog',with_attachment=True)
            page=next(self.life.working.rglob('*.html'))
            page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Changed catalog page</p></body>'))
            stream=first+'.1'
        directory=self.life.working
        if not module:declaration=builder.source_view.data['objects'][first]['definition']['path']
        second=help_bundle(with_attachment=True)
        page=next(self.life.working.rglob('*.html'))
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Changed form page</p></body>'))
        second_declaration=builder.source_view.data['objects'][second]['definition']['path']
        for path in partial_baseline.scan(directory):
            target=self.life.working/path
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((directory/path).read_bytes())
        return {first:declaration,second:second_declaration},{stream,second+'.1'}

    def compare_resource_group(self, *, picture=False, module=False, edit_owner=False, create=False):
        life=self.life
        paths,changed=self.paired_resources(picture=picture,module=module,create=create)
        first,second=paths
        if edit_owner:
            path=life.working/paths[first]
            raw=path.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(raw)
            tree[0].find(life.model.inline.q+'Properties/'+life.model.inline.q+'Comment').text='Updated owner'
            path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        complete=life.prepare()
        expected=fixture.packet_objects(complete)
        self.assertEqual(set(expected),paths.keys())
        self.assertEqual({name for row in expected.values() for name in row[2]},changed)
        for oid,path in paths.items():
            if not edit_owner or oid!=first:(life.working/path).unlink()
        inputs=partial_baseline.scan(life.working)
        result,saved,streams=self.invoke(mcp_call=not edit_owner)
        self.assertEqual(partial_baseline.scan(life.working),inputs)
        self.assertEqual(set(saved['packet']['changed_ids']),paths.keys())
        self.assertEqual(set(result['plan']['changed_files']),set(complete['review']['changed_files']))
        self.assertEqual({row['id']:row for row in saved['packet']['verification']},
                         {row['id']:row for row in complete['verification']})
        actual=fixture.packet_objects(dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()))
        self.assertEqual({oid:row[1:] for oid,row in actual.items()},{oid:row[1:] for oid,row in expected.items()})
        self.assertEqual(changed&streams,set() if create else changed)
        def retained(dto):
            return {row['name']:row['version'] for row in dto['externals'] if row['action']==0}
        self.assertEqual(retained(saved['packet']),retained(complete))
        self.assertIn(second+'.0',retained(complete))
        self.assertNotIn(second+'.0',actual[second][2])

    def test_paired_resources_help_bundles_of_different_owners(self):
        self.compare_resource_group()

    def test_paired_resources_first_help_of_different_owners(self):
        self.compare_resource_group(create=True)

    def test_paired_resources_picture_and_help(self):
        self.compare_resource_group(picture=True)

    def test_paired_resources_with_explicit_owner_edit(self):
        self.compare_resource_group(edit_owner=True)

    def test_paired_resources_module_and_help(self):
        self.compare_resource_group(module=True)

    def test_paired_resources_without_primary_or_selected_owner_are_rejected(self):
        life=self.life
        owners,_=self.paired_resources()
        first,second=owners
        for path in owners.values():(life.working/path).unlink()
        primary=life.working/owners[first].removesuffix('.xml')/'Ext/Help.xml'
        index=primary.read_bytes()
        primary.unlink()
        with self.assertRaises(ValueError):
            life.prepare()
        primary.write_bytes(index)
        for name in partial_baseline.scan(life.working):
            if name.startswith(owners[second].removesuffix('.xml')+'/'):
                (life.working/name).unlink()
        with self.assertRaisesRegex(ValueError,'selected source owner'):
            life.prepare()

    def test_new_form_reference_is_resolved_by_the_graph_planner_through_mcp(self):
        life=self.life;catalog=life.oid;request,form=life.form_reference_request()
        life.working=Path(request['directory']);life.request=request;life.case.sources=request['sources'];self.select(form)
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(saved['packet']['changed_ids'],[form]);self.assertIn(form+'.0',streams)
        self.assertEqual(result['plan']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertIn(catalog,saved['packet']['verification'][0]['relations'])

    def test_removing_only_the_form_module_file_is_sealed_as_a_change_through_mcp(self):
        life=self.life;life.metadata_form_group(layout_edit=False);life.promote_locally(life.prepare())
        forms,layouts,_=life.metadata_form_group(layout_edit=False,module_edit=False)
        (life.working/'Configuration.xml').unlink();self.select(forms[0]);module=layouts[0][:-4]+'/Module.bsl'
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertTrue(result['has_changes']);self.assertEqual(saved['packet']['changed_ids'],forms)
        self.assertIn(dict(path=module,action='delete'),result['files'])
        self.assertEqual(streams,{forms[0]+'.0'});self.assertEqual(result['plan']['deleted_files'],[module])

    def test_existing_form_layout_and_omitted_module_share_one_addressed_stream(self):
        from crs_tools.exports import export_coverage
        from crs_tools.build import addressed_selection
        from crs_tools.changes import packet_builder
        from test_partial_structure_preparation import packet_objects

        life=self.life
        life.metadata_form_group(layout_edit=False)
        life.promote_locally(life.prepare())
        forms,layouts,_=life.metadata_form_group(module_edit=False)
        form,=forms
        layout,=layouts
        module=layout[:-4]+'/Module.bsl'
        (life.working/'Configuration.xml').unlink()
        self.select(form)
        with mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('No base-free form build')), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result,saved,streams=self.invoke(mcp_call=True)
        assemble.assert_called_once()
        self.assertEqual(result['plan']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertEqual(result['plan']['changed_files'],[layout])
        self.assertEqual(result['plan']['deleted_files'],[module])
        self.assertIn(dict(path=module,action='delete'),result['files'])
        self.assertEqual(saved['packet']['changed_ids'],[form])
        key=form+'.0'
        self.assertEqual(streams,{key})
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        _,body,payloads=packet_objects(packet)[form]
        self.assertEqual(body,life.model.image[form])
        self.assertEqual(set(payloads),{key})
        self.assertTrue(export_coverage._form_module(life.model.image[key]))
        self.assertEqual(export_coverage._form_module(payloads[key]),'')

    def test_existing_form_uses_a_local_compiled_cf_through_mcp(self):
        from crs_tools.cache import repository_cache
        from test_partial_structure_preparation import packet_objects

        life=self.life
        life.metadata_form_group(layout_edit=False)
        life.promote_locally(life.prepare())
        forms,layouts,_=life.metadata_form_group(module_edit=False)
        form,=forms
        layout,=layouts
        module=layout[:-4]+'/Module.bsl'
        (life.working/'Configuration.xml').unlink()
        (life.working/(layout.removesuffix('/Ext/Form.xml')+'.xml')).unlink()
        self.select(form)

        root,rows,_=repository_cache.inventory(life.case.sources['context'])
        image=dict(life.model.image,root=native.text_bytes([[native.atom(2),native.atom(root)]]),version=b'{216,0}')
        image['versions']=repository_cache.service_versions(image,rows)
        key=form+'.0'
        old=life.case.work/'old-module.cf'
        cf_records.write_cf(old,image)
        life.request['form_cf']=str(old)
        with self.assertRaisesRegex(ValueError,'differs from whole target file: .*Module.bsl'):
            life.prepare()
        life.request.pop('form_cf')
        (life.working/module).write_bytes(b'')
        stock=life.prepare()
        (life.working/module).unlink()
        stream=packet_objects(stock)[form][2][key]
        donor=life.case.work/'addressed-existing-form.cf'
        cf_records.replace_records(old,donor,{key:stream})

        result,saved,streams=self.invoke(mcp_call=True,scoped_donor=True,form_cf=str(donor))
        self.assertFalse(result['baseline_required'] or result['plan']['complete_cf_required'])
        self.assertEqual(result['plan']['supplied_form_records'],[key])
        self.assertEqual(result['plan']['changed_files'],[layout])
        self.assertEqual(result['plan']['deleted_files'],[module])
        self.assertEqual(saved['packet']['changed_ids'],[form])
        self.assertEqual(streams,{key})
        packet=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode('ascii'))
        self.assertEqual(packet_objects(packet)[form][1:],(life.model.image[form],{key:stream}))


if __name__=='__main__':unittest.main()
