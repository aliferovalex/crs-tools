"""Real compilation behind MCP/CLI; only read-only repository RPCs are modeled."""
import base64,hashlib,io,json,os,subprocess,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agent_cli as cli,agent_mcp as mcp
import test_object_lifecycle as fixture
import native_metadata as native,partial_baseline,commit_artifacts,xml_namespaces,ibcmd_backend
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

    def invoke(self,*,mcp_call=False):
        life=self.life;output=life.case.work/('public-'+uuid.uuid4().hex);calls=[];errors=[]
        params=dict(object_id=life.oid,expected_version=life.request['expected_version'],directory=str(life.working),output_directory=str(output))
        config=dict(platform=life.request['platform'],ibcmd=life.request['executable'],url='tcp://127.0.0.1:1/fixture',
            oscript='fixture-oscript-read-only',module_path=str(life.case.work))
        request=dict(schema=1,action='changes.prepare',profile='fixture',params=params);run=subprocess.run
        def transport(cmd,*args,**kwargs):
            if cmd[0]!=config['oscript']:return run(cmd,*args,**kwargs)
            query=json.loads(Path(cmd[2]).read_text(encoding='utf-8-sig'));calls.append(query)
            if query['action']=='partial.sources':
                result=life.model.fetch(query['params']['snapshot_ids'],query['params']['streams'])
                graph=base64.b64decode(result.pop('context'),validate=True)
                if 'context_output' in query['connection']:
                    Path(query['connection']['context_output']).write_bytes(graph)
                    result['context_artifact']=dict(bytes=len(graph),sha256=hashlib.sha256(graph).hexdigest())
            elif query['action']=='objects.check':
                result={key:life.case.sources[key] for key in ('description','repository_id','repository_version')}
            else:raise AssertionError('Unexpected repository action: '+query['action'])
            Path(cmd[3]).write_text(json.dumps(dict(ok=True,result=result)),encoding='utf-8')
            return subprocess.CompletedProcess(cmd,0,b'',b'')
        def execute(value):
            try:
                checked=cli.validate(value);Path(checked['params']['output_directory']).mkdir()
                return dict(schema=1,ok=True,action=checked['action'],result=cli.backend(checked,config))
            except Exception as error:errors.append(repr(error));raise
        with mock.patch.object(cli.subprocess,'run',side_effect=transport), \
                mock.patch.object(ibcmd_backend,'read_cf',side_effect=AssertionError('No complete source CF during addressed preparation')):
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
        self.assertTrue(calls);self.assertEqual(calls[0]['action'],'partial.sources')
        self.assertEqual(calls[0]['params'],dict(snapshot_ids=[],streams=[]))
        self.assertEqual(sum('context_output' in call['connection'] for call in calls),1)
        self.assertTrue(all(not call['params'].get('include_context',True) for call in calls[1:]
                            if call['action']=='partial.sources'))
        self.assertTrue(all(call['params']['expected_repository_version']==life.case.sources['repository_version'] for call in calls[1:]
                            if call['action']=='partial.sources'))
        saved=commit_artifacts.artifact(output);life.assert_saved_readback(output,saved)
        streams={row['name'] for query in calls if query['action']=='partial.sources' for row in query['params']['streams']}
        return result,saved,streams

    def test_single_catalog_module_uses_mcp_cli_and_only_the_requested_stream(self):
        life=self.life;owner,key,name=life.metadata_module_group(root_edit=False,owner_edit=False)
        (life.working/'Configuration.xml').unlink();self.select(owner)
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{key});self.assertEqual(saved['packet']['changed_ids'],[owner])
        self.assertEqual(result['plan']['changed_files'],[name]);self.assertEqual(result['plan']['compiler'],'ibcmd-overlay-addressed-metadata')

    def test_root_resource_removal_uses_mcp_with_only_the_plan(self):
        from partial_resource_files import ROOT_RESOURCE_PLAN
        from standalone_exchange import PATH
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
        from partial_resource_files import ROOT_RESOURCE_PLAN
        from standalone_exchange import PATH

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
        import object_resources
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
        import object_resources
        from partial_resource_files import ROOT_RESOURCE_PLAN
        from standalone_exchange import PATH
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
        import packet_builder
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

    def test_single_form_and_its_module_use_mcp_cli_without_all_asset_export(self):
        from test_repository_cache import context

        life=self.life;forms,layouts,modules=life.metadata_form_group()
        root=life.oid
        life.case.objects[forms[0]][0][4]=native.atom(root)
        life.case.fixture['context']=life.case.sources['context']=context(life.case.objects)
        (life.working/'Configuration.xml').unlink();self.select(forms[0])
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{forms[0]+'.0'});self.assertEqual(saved['packet']['changed_ids'],forms)
        self.assertEqual(result['plan']['changed_files'],sorted(layouts+modules))
        self.assertEqual(saved['packet']['verification'][0]['owner_id'],root)

    def test_whole_html_template_uses_mcp_without_a_base_and_reads_only_its_stream(self):
        builder=resources.ObjectResourceTests();builder.life=self.life
        oid,primary=builder.html_template_source(with_attachment=True)
        page=primary.with_suffix('')/'index.html';page.write_bytes(b'<html><body>MCP template edit</body></html>')
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{oid+'.0'});self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertFalse(result['baseline_required']);self.assertEqual(result['plan']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')

    def test_dcs_parameter_uses_mcp_and_the_referenced_catalog_without_a_base(self):
        builder=templates.TemplateResourceTests();builder.life=self.life
        builder.resource=resources.ObjectResourceTests();builder.resource.life=self.life
        catalog=self.life.oid;name=native.val(self.life.case.objects[catalog][0][9])
        oid,primary=builder.source('DataCompositionSchema',templates.schema_xml())
        primary.write_bytes(templates.schema_xml(parameter_type='CatalogRef.'+name))
        result,saved,streams=self.invoke(mcp_call=True)
        self.assertEqual(streams,{oid+'.0'});self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertIn(catalog,result['plan']['compilation_context']['object_ids'])
        self.assertFalse(result['baseline_required'])

    def test_spreadsheet_whole_resource_uses_mcp_without_a_base(self):
        builder=templates.TemplateResourceTests();builder.life=self.life
        builder.resource=resources.ObjectResourceTests();builder.resource.life=self.life
        oid,primary=builder.source('SpreadsheetDocument',templates.spreadsheet_xml())
        primary.write_bytes(primary.read_bytes().replace(b'Original cell',b'MCP cell'))
        result,saved,streams=self.invoke(mcp_call=True)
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


if __name__=='__main__':unittest.main()
