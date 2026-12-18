"""Concurrent native lifecycle changes refresh only local workspace state."""
import base64,copy,json,os,re,sys,unittest,uuid
from pathlib import Path
import tempfile
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.repository import metadata_context
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace import partial_receipts as receipts
from crs_tools.changes import partial_refresh as refresh
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.workspace import workspace_recovery
import test_partial_structure_preparation as fixtures
from test_repository_cache import context


class IncomingNativeRegistrationTests(unittest.TestCase):
    def test_root_help_accepts_only_a_proven_empty_unrepresented_stream(self):
        from crs_tools.changes import partial_incoming
        from test_configuration_root import OID

        key=OID+'.3';name='Ext/Help.xml'
        entry=dict(owner_id=OID,outputs=[])
        current=dict(root_id=OID,objects={OID:dict(definition=None,entries=[key])},files={},entries={key:entry})
        cases=(('opaque',b'{5,0}',None),('failed',b'{5,0,0}',None),
               ('failed',b'{5,1,"ru",{#base64:aHRtbA==},0}','missing an expected file'),
               ('failed',b'{5,0,0,1}','Unmapped native help fields'))
        with tempfile.TemporaryDirectory() as directory:
            for status,raw,error in cases:
                with self.subTest(status=status,raw=raw):
                    entry['status']=status
                    proof={key:dict(codec='Help',action='modify',path=name,sha256=repository_cache.digest(raw))}
                    with mock.patch.object(cf_records,'read_records',return_value={key:raw}):
                        if error is None:
                            self.assertEqual(partial_incoming.verify_root_exports(current,Path(directory),proof,cf='confirmed'),{key})
                        else:
                            with self.assertRaisesRegex(ValueError,error):
                                partial_incoming.verify_root_exports(current,Path(directory),proof,cf='confirmed')

    def test_incoming_picture_checks_payload_transparency_and_removed_companions(self):
        from crs_tools.changes import partial_incoming
        from test_configuration_root import OID

        key=OID+'.2';name='Ext/Splash.xml';asset='Ext/Splash/Picture.png'
        xml=b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>true</xr:LoadTransparent><xr:TransparentPixel x="1" y="2"/></Picture></ExtPicture>'
        content=b'expected image'
        proof={key:dict(path=name,codec='Picture',action='modify',picture=dict(
            sha256=repository_cache.digest(content),transparent=True,pixel=[1,2]))}
        current=dict(root_id=OID,objects={OID:dict(definition=None,entries=[key])},
            entries={key:dict(status='supported',owner_id=OID,outputs=[name,asset])},files={})
        with tempfile.TemporaryDirectory() as directory:
            received=Path(directory);(received/asset).parent.mkdir(parents=True)
            def put(path,raw):
                (received/path).write_bytes(raw)
                current['files'][path]=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[OID])
            for changed_xml,changed_binary in ((xml,b'foreign image'),(xml.replace(b'x="1"',b'x="9"'),content)):
                put(name,changed_xml);put(asset,changed_binary)
                with self.assertRaisesRegex(ValueError,'differs from native payload or transparency'):
                    partial_incoming.verify_root_exports(current,received,proof)
            put(name,xml);put(asset,content)
            partial_incoming.verify_root_exports(current,received,proof)
            current['entries'].clear();current['objects'][OID]['entries'].clear();current['files'].pop(name)
            with self.assertRaisesRegex(ValueError,'deleted root resource still has an export'):
                partial_incoming.verify_root_exports(current,received,{key:dict(path=name,codec='Picture',action='delete')})

    def test_root_module_output_must_match_its_native_text(self):
        from crs_tools.changes import partial_incoming
        from test_configuration_root import OID
        stream=OID+'.6';name='Ext/ManagedApplicationModule.bsl'
        expected=b'// expected BSL\r\n';actual=b'// changed by exporter\r\n'
        proof={stream:dict(path=name,codec='Module',action='create',text_sha256=repository_cache.digest(expected))}
        current=dict(root_id=OID,objects={OID:dict(definition=None,entries=[OID,stream])},
                     entries={OID:dict(status='opaque',owner_id=OID,outputs=[]),
                              stream:dict(status='supported',owner_id=OID,outputs=[name])},files={})
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/name;file.parent.mkdir()
            for raw in (actual,expected):
                current['files'][name]=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[OID])
                file.write_bytes(raw)
                if raw==expected:partial_incoming.verify_root_exports(current,Path(directory),proof)
                else:
                    with self.assertRaisesRegex(ValueError,'differs from native text'):
                        partial_incoming.verify_root_exports(current,Path(directory),proof)
            current['objects'][OID]['entries']=[OID]
            current['entries'].pop(stream)
            removed={stream:dict(path=name,codec='Module',action='delete')}
            with self.assertRaisesRegex(ValueError,'deleted root resource still has an export'):
                partial_incoming.verify_root_exports(current,Path(directory),removed)
            current['files'][name.swapcase()]=current['files'].pop(name)
            with self.assertRaisesRegex(ValueError,'deleted root resource still has an export'):
                partial_incoming.verify_root_exports(current,Path(directory),removed)
            file.unlink();current['files'].clear()
            partial_incoming.verify_root_exports(current,Path(directory),removed)

    def test_native_root_change_requires_exactly_a_collection_change_and_preserved_streams(self):
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes import partial_incoming
        from test_configuration_root import body,CHILD,CLASS,OID,OTHER

        stream=OID+'.4';stream_version='source version'
        root=dict(parent_id=native.ZERO,definition=None,entries=[OID,stream],externals={stream:stream_version})
        child=dict(parent_id=OID,class_id=CLASS)
        original=native.text_bytes(body())
        changed=native.text_bytes(body(children=(CHILD,OTHER)))
        reference=dict(root_id=OID,objects={OID:root,CHILD:child},files={},entries={
            OID:dict(owner_id=OID,status='opaque',outputs=[]),
            stream:dict(owner_id=OID,status='opaque',outputs=[])})
        receipt=dict(expected_objects={},source_objects={OID:root},
                     expected_entries={OID:repository_cache.digest(original),stream:'expected stream'})
        state=dict(root_id=OID,platform='8.5.1.1529',objects={OID:copy.deepcopy(root),CHILD:child,OTHER:child},
                   entries={OID:repository_cache.digest(changed),stream:'expected stream'})
        image={'old':{OID:original},'new':{OID:changed}}
        with mock.patch.object(cf_records,'read_records',side_effect=lambda path,_:image[path]):
            verify=lambda:partial_incoming.verify_root_changes(reference,receipt,state,'old','new')
            self.assertEqual(verify()['native_root_collections'][CLASS]['count'],2)
            corrupted=native.text_bytes(body(children=(CHILD,OTHER),extra='unrelated root field'))
            image['new'][OID]=corrupted;state['entries'][OID]=repository_cache.digest(corrupted)
            with self.assertRaisesRegex(ValueError,'outside changed stored collections'):verify()
            image['new'][OID]=changed;state['entries'][OID]=repository_cache.digest(changed)
            state['objects'][OID]['externals'][stream]='different version'
            with self.assertRaisesRegex(ValueError,'opaque stream changed'):verify()
            state['objects'][OID]['externals'][stream]=stream_version
            state['objects'].pop(OTHER);image['new'][OID]=original;state['entries'][OID]=repository_cache.digest(original)
            with self.assertRaisesRegex(ValueError,'without a proven collection'):verify()

    def test_nested_native_owner_proves_canonical_path_and_a_deleted_registration(self):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes import partial_incoming
        from test_configuration_root import body,CHILD,CLASS,OID,OTHER

        form_class=metadata_identifiers.class_id('CatalogForm')
        root=dict(parent_id=native.ZERO,class_id=metadata_identifiers.class_id('Configuration'),definition=None,entries=[OID])
        catalog=dict(parent_id=OID,class_id=CLASS,definition=None,entries=[CHILD])
        relative='Catalogs/NativeCatalog/Forms/IncomingForm.xml'
        form=dict(parent_id=CHILD,class_id=form_class,
                  definition=dict(name='IncomingForm',kind='Form',path=relative),entries=[OTHER])
        obj={OID:root,CHILD:catalog,OTHER:form}
        def coverage(ids,path=relative,raw=None):
            files={path:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[OTHER])} if raw is not None else {}
            return dict(objects={oid:obj[oid] for oid in ids},files=files,
                        entries={oid:dict(owner_id=oid,status='supported' if oid==OTHER else 'opaque',
                                          outputs=[path] if oid==OTHER else []) for oid in ids})
        def identity(oid,name):
            return [native.atom(3),[native.atom(1),native.atom(0),native.atom(oid)],native.atom(name,True)]
        catalog_info=identity(CHILD,'NativeCatalog')
        child_group=[native.atom(form_class),native.atom(1),native.atom(OTHER)]
        image={OID:native.text_bytes(body()),CHILD:native.text_bytes([[catalog_info,child_group]]),
               OTHER:native.text_bytes([identity(OTHER,'IncomingForm')])}
        state=dict(root_id=OID,platform='8.5.1.1529',entries={oid:repository_cache.digest(raw) for oid,raw in image.items()})
        receipt=dict(expected_objects={},expected_entries={})
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(cf_records,'read_records',
                 side_effect=lambda _,names:{oid:image[oid] for oid in names}):
            received=Path(directory)
            xml=('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><Form uuid="'+OTHER+
                 '"><Properties><Name>IncomingForm</Name></Properties></Form></MetaDataObject>').encode()
            file=received/relative;file.parent.mkdir(parents=True);file.write_bytes(xml)
            previous=coverage((OID,CHILD));current=coverage(obj,raw=xml)
            def inspect(old,new):
                return partial_incoming.inspect(old,new,state,receipt,None,received,old,received)
            self.assertEqual(inspect(previous,current)['added_ids'],[OTHER])
            wrong='Catalogs/WrongCatalog/Forms/IncomingForm.xml'
            wrong_file=received/wrong;wrong_file.parent.mkdir(parents=True);wrong_file.write_bytes(xml)
            form['definition']['path']=wrong
            with self.assertRaisesRegex(ValueError,'differs from native parent registration'):
                inspect(previous,coverage(obj,wrong,xml))
            form['definition']['path']=relative
            with self.assertRaisesRegex(ValueError,'native child map'):
                inspect(current,previous)
            image[CHILD]=native.text_bytes([[catalog_info,[native.atom(form_class),native.atom(0)]]])
            self.assertEqual(inspect(current,previous)['removed_ids'],[OTHER])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class IncomingStructureTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.PartialStoredPreparationTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.case

    def own_submission(self):
        oid=self.case.ids['Catalog']
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[oid]))
        name=self.case.coverage['objects'][oid]['definition']['path'];path=self.case.working/name
        raw=path.read_bytes();edited,count=re.subn(rb'<Comment(?:\s*/>|>.*?</Comment>)',b'<Comment>own submitted change</Comment>',raw,count=1,flags=re.S)
        self.assertEqual(count,1);path.write_bytes(edited)
        dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled)
        self.update=receipts.register(dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],executable=self.case.compiler,python=sys.executable),dto,base64.b64decode(dto['data']))
        self.own=dto,compiled;self.own_file=name,edited;path.write_bytes(raw)

    def concurrent(self,action):
        saved={name:(self.case.working/name).read_bytes() for name in partial.scan(self.case.working)}
        result=action();dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled)
        for name in partial.scan(self.case.working).keys()-saved.keys():(self.case.working/name).unlink()
        for name,raw in saved.items():
            path=self.case.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        name,raw=self.own_file;(self.case.working/name).write_bytes(raw)
        self.receive_packet(dto,compiled)
        return result

    def own_confirmed(self):
        image=cf_records.read_cf(Path(self.own[1]['compiled_cf']))
        objects=metadata_context.context_objects(self.case.data['context'])
        for oid,(docs,_,_) in fixtures.packet_objects(self.own[0]).items():objects[oid]=fixtures.source_docs(docs)
        return image,objects

    def receive_packet(self,dto,compiled):
        image,objects=self.own_confirmed();other=cf_records.read_cf(Path(compiled['compiled_cf']))
        for key in set(compiled['changed_records'])|set(compiled.get('added_records',[])):image[key]=other[key]
        for key in compiled.get('removed_records',[]):image.pop(key,None)
        for oid in dto['removed_ids']:objects.pop(oid)
        for oid,(docs,_,_) in fixtures.packet_objects(dto).items():objects[oid]=fixtures.source_docs(docs)
        self.publish_received(image,objects)
        self.incoming=dto,compiled

    def receive_root_streams_only(self,selected,removed=()):
        from crs_tools.formats import native_metadata as native

        root=self.case.ids['Configuration'];incoming,compiled=self.incoming
        changed=fixtures.source_docs(fixtures.packet_objects(incoming)[root][0])[0][11]
        stamps={native.val(name):version for name,version in zip(changed[1::2],changed[2::2])}
        image,objects=self.own_confirmed();image.update(cf_records.read_records(Path(compiled['compiled_cf']),selected))
        for key in removed:image.pop(key)
        streams=objects[root][0][11]
        pairs=[(name,stamps[native.val(name)] if native.val(name) in selected else version)
               for name,version in zip(streams[1::2],streams[2::2]) if native.val(name) not in removed]
        objects[root][0][11]=[native.atom(len(pairs)),*(atom for pair in pairs for atom in pair)]
        self.publish_received(image,objects)

    def publish_received(self,image,objects):
        state,_=self.case.cache.load_state();state=copy.deepcopy(state)
        state['objects']=repository_cache.inventory(context(objects))[1];state['repository_version']=str(uuid.uuid4())
        image['versions']=repository_cache.service_versions(image,state['objects'])
        published=self.case.cache.publish(image,state)
        self.request=dict(self.update,mode='advance',generation=published['generation'],packet=self.own[0]['data'])

    def promote(self):
        with mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Complete image must stay file-backed')):
            result=baseline.run(self.request)
        self.current=partial.verify(Path(result['manifest_file']).parent,result,all_files=True)
        return result

    def added(self,form=False,empty=False,module=None):
        if form:
            oid,child,path=self.model.add_catalog_with_form()
        else:oid,path=self.model.fixture.clone('Catalog','ConcurrentCatalog');child=None
        if empty or module is not None:
            target=path.with_suffix('')/'Ext/Form/Module.bsl';target.parent.mkdir(parents=True);target.write_bytes(module or b'')
        dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        return oid,child,path

    def rename(self,oid,name):
        import test_partial_rename
        helper=test_partial_rename.PartialRenameTests();helper.case=self.case
        return helper.rename(oid,name)

    def adopt_opaque_root(self):
        state,_=self.case.cache.load_state()
        basis=baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
            cache_directory=str(self.case.cache.directory),generation=state['generation'],
            working_directory=str(self.case.work/'opaque-incoming')))
        self.case.basis=basis;self.case.working=Path(basis['working_directory'])
        self.case.coverage=partial.verify(Path(basis['manifest_file']).parent,basis)
        self.assertIsNone(self.case.coverage['objects'][state['root_id']]['definition'])

    def test_initialize_complete_and_partial_baselines_preserves_native_exchange_settings(self):
        from contextlib import nullcontext
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.formats import xml_namespaces

        root=self.case.ids['Configuration'];name=exchange.PATH
        path=self.case.working/name;old=path.read_bytes()
        setting=b'<ExchangePeriod>300</ExchangePeriod>';self.assertIn(setting,old)
        path.write_bytes(old.replace(setting,b'<ExchangePeriod>663</ExchangePeriod>'))
        self.model.advance(*self.model.prepare())
        state,cf=self.case.cache.load_state()
        key,=(key for key,row in self.case.coverage['entries'].items() if name in row['outputs'])
        self.assertEqual(exchange.contents(cf_records.read_records(cf,{key})[key])[-1][2],'663')
        exporter=Driver.export_configuration
        for allow_partial in (False,True):
            with self.subTest(allow_partial=allow_partial):
                request=dict(mode='initialize',allow_partial=allow_partial,executable=self.case.compiler,
                    cache_directory=str(self.case.cache.directory),generation=state['generation'],
                    working_directory=str(self.case.work/f'standalone-basis-{allow_partial}'))
                forbid_decode=(mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Complete image decoded'))
                               if allow_partial else nullcontext())
                with forbid_decode:
                    def wrong_lists(driver,source,target,platform,**kwargs):
                        report=exporter(driver,source,target,platform,**kwargs)
                        if source!=cf:return report
                        output=target/name;raw=output.read_text(encoding='utf-8-sig')
                        tree,scopes=xml_namespaces.parse(raw);q=exchange.Q
                        used=tree.find(q+'UsedItem/'+q+'Metadata');unused=tree.find(q+'UnusedItem/'+q+'Metadata')
                        used.text,unused.text=unused.text,used.text
                        output.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
                        return report
                    pointer=self.case.cache.directory/'baseline.json';prior=pointer.read_bytes()
                    with mock.patch.object(Driver,'export_configuration',wrong_lists):
                        with self.assertRaisesRegex(ValueError,'differs from native standalone content'):baseline.run(request)
                    self.assertEqual(pointer.read_bytes(),prior)
                    self.assertFalse(Path(request['working_directory']).exists())
                    result=baseline.run(request)
                working=Path(result['working_directory'])
                if allow_partial:
                    self.assertFalse((working/name).exists())
                    partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id'],object_ids=[root]))
                    partial.verify(Path(result['manifest_file']).parent,result,all_files=True)
                else:self.assertEqual(baseline.read(self.case.cache.directory,verify_all_files=True),result)
                for directory in (working,Path(result['baseline_directory'])):
                    self.assertEqual(exchange.settings((directory/name).read_bytes())[-1][1],'663')
                if not allow_partial:
                    target=working/name;edited=target.read_bytes().replace(b'>663<',b'>720<')
                    target.write_bytes(edited);reopened=baseline.run(request)
                    self.assertFalse(reopened['working_directory_created'])
                    self.assertEqual(target.read_bytes(),edited)
                    self.assertEqual(exchange.settings((Path(reopened['baseline_directory'])/name).read_bytes())[-1][1],'663')

    def test_git_source_and_merge_keep_native_standalone_settings(self):
        import shutil
        from crs_tools.exports import configuration_export as export
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.workspace import xml_git

        if shutil.which('git') is None:self.skipTest('Git is required')
        name=exchange.PATH;source=self.case.working/name;before=source.read_bytes()
        def export_snapshot(directory):
            state,cf=self.case.cache.load_state()
            options=dict(compiler=dict(backend='ibcmd',executable=self.case.compiler,base_cf=str(cf)))
            with Driver(options) as compiler:compiler.export_configuration(cf,directory,state['platform'])
            return state
        base=self.case.work/'git-original';base_state=export_snapshot(base)
        local=self.case.work/'git-working';shutil.copytree(base,local)
        request=dict(cache_directory=str(self.case.cache.directory),generation=base_state['generation'],
                     executable=self.case.compiler,baseline_directory=str(base),directory=str(local),source_branch='storage/incoming')
        first=xml_git.reconcile(request);self.assertTrue(first['merged'],first)
        document=next((local/'Documents').glob('*.xml'))
        xml,count=re.subn(rb'<Comment(?:\s*/>|>.*?</Comment>)',b'<Comment>Local independent change</Comment>',
                         document.read_bytes(),count=1,flags=re.S)
        self.assertEqual(count,1);document.write_bytes(xml)
        edited=export.inventory(local)[1];self.assertIn(b'Local independent change',edited[document.relative_to(local).as_posix()])
        source.write_bytes(before.replace(b'<ExchangePeriod>300</ExchangePeriod>',b'<ExchangePeriod>733</ExchangePeriod>'))
        self.model.advance(*self.model.prepare())
        state,_=self.case.cache.load_state()
        result=xml_git.reconcile(dict(request,generation=state['generation']));self.assertTrue(result['merged'],result)
        git=xml_git.Git(result['git_directory'],source_branch='storage/incoming')
        self.assertNotEqual(first['repository_commit'],result['repository_commit'])
        self.assertEqual(exchange.settings(git.files(git.head())[name])[-1][1],'733')
        self.assertEqual(exchange.settings(git.files(first['repository_commit'])[name])[-1][1],'300')
        self.assertEqual(export.inventory(local)[1],edited)
        for directory in (result['directory'],result['baseline_directory']):
            self.assertEqual(exchange.settings((Path(directory)/name).read_bytes())[-1][1],'733')
        self.assertIn(b'Local independent change',(Path(result['directory'])/document.relative_to(local)).read_bytes())

        stale=self.case.work/'git-stale-original';export_snapshot(stale)
        self.assertEqual(exchange.settings((stale/name).read_bytes())[-1][1],'300')
        stale_work=self.case.work/'git-stale-working';shutil.copytree(stale,stale_work)
        reused=xml_git.reconcile(dict(request,generation=state['generation'],baseline_directory=str(stale),directory=str(stale_work)))
        self.assertTrue(reused['merged'],reused)
        self.assertEqual(reused['repository_commit'],result['repository_commit'])
        for directory in (reused['directory'],reused['baseline_directory']):
            self.assertEqual(exchange.settings((Path(directory)/name).read_bytes())[-1][1],'733')

        legacy=xml_git.Git(result['git_directory'],source_branch='storage/legacy');_,image,_=self.case.cache.load()
        recorded=xml_git.record_source(legacy,state,export.inventory(stale)[1],image)
        legacy_request=dict(request,generation=state['generation'],baseline_directory=str(stale),directory=str(stale_work),
                            source_branch='storage/legacy')
        recovered=xml_git.reconcile(legacy_request)
        self.assertTrue(recovered['merged'],recovered)
        self.assertEqual(legacy.head(),recorded)
        self.assertEqual(exchange.settings(legacy.files(recorded)[name])[-1][1],'300')
        for directory in (recovered['directory'],recovered['baseline_directory']):
            self.assertEqual(exchange.settings((Path(directory)/name).read_bytes())[-1][1],'733')

        catalog=self.case.materialize('Catalog')
        body,count=re.subn(rb'<Comment(?:\s*/>|>.*?</Comment>)',b'<Comment>Next repository change</Comment>',
                          catalog.read_bytes(),count=1,flags=re.S)
        self.assertEqual(count,1);catalog.write_bytes(body)
        self.model.advance(*self.model.prepare())
        latest,_=self.case.cache.load_state()
        root=state['root_id']
        self.assertEqual(latest['objects'][root]['externals'],state['objects'][root]['externals'])
        after=xml_git.reconcile(dict(legacy_request,generation=latest['generation']))
        self.assertTrue(after['merged'],after)
        self.assertNotEqual(legacy.head(),recorded)
        self.assertEqual(exchange.settings(legacy.files(legacy.head())[name])[-1][1],'733')

    def test_incoming_standalone_restores_the_period_and_rejects_changed_membership(self):
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.formats import xml_namespaces

        root=self.case.ids['Configuration'];name=exchange.PATH
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            file=self.case.working/name;old=file.read_bytes()
            key,=(key for key,row in self.case.coverage['entries'].items() if name in row['outputs'])
            settings=b'<ExchangePeriod>300</ExchangePeriod>';self.assertIn(settings,old)
            changed=old.replace(settings,b'<ExchangePeriod>612</ExchangePeriod>')
            self.own_submission();source,_=self.case.cache.load_state()
            self.concurrent(lambda:file.write_bytes(changed));self.receive_root_streams_only({key})
            confirmed,cf=self.case.cache.load_state()
            self.assertEqual(confirmed['objects'][root]['local'],source['objects'][root]['local'])
            self.assertEqual(confirmed['entries'][root],source['entries'][root])
            self.assertEqual(exchange.contents(cf_records.read_records(cf,{key})[key])[-1][2],'612')
            marker=self.case.working/partial.MARKER;prior_marker=marker.read_bytes()
            exporter=Driver.export_configuration
            def swap_memberships(driver,source,target,platform,**kwargs):
                report=exporter(driver,source,target,platform,**kwargs)
                if target.name=='received':
                    path=target/name;raw=path.read_text(encoding='utf-8-sig')
                    tree,scopes=xml_namespaces.parse(raw);q=exchange.Q
                    used=tree.find(q+'UsedItem/'+q+'Metadata');unused=tree.find(q+'UnusedItem/'+q+'Metadata')
                    used.text,unused.text=unused.text,used.text
                    path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
                return report
            with mock.patch.object(Driver,'export_configuration',swap_memberships):
                with self.assertRaisesRegex(ValueError,'differs from native standalone content'):self.promote()
            self.assertEqual(marker.read_bytes(),prior_marker)
            self.assertEqual(file.read_bytes(),old)
            result=self.promote();proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual(proof['action'],'modify')
            self.assertEqual(proof['references'],dict(added=[],removed=[]))
            for directory in (self.case.working,Path(result['baseline_directory'])):
                _,_,selector,options=exchange.settings((directory/name).read_bytes())
                self.assertIsNone(selector)
                self.assertEqual(options[1],'612')
            self.case.basis=result;self.case.coverage=self.current
            self.assertFalse(self.model.fixture.compile(plan=True)['has_changes'])
            file.write_bytes(file.read_bytes().replace(b'>612<',b'>720<'))
            compiled=self.model.fixture.compile();self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(exchange.contents(cf_records.read_records(compiled['compiled_cf'],{key})[key])[-1][2],'720')

    def test_incoming_standalone_restores_selector_without_an_extra_priority(self):
        from crs_tools.changes import standalone_exchange as exchange

        root=self.case.ids['Configuration'];name=exchange.PATH
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            plan,row=next((oid,row) for oid,row in self.case.coverage['objects'].items()
                          if row['definition'] and row['definition']['kind']=='ExchangePlan')
            selector='ExchangePlan.'+row['definition']['name']
            file=self.case.working/name;old=file.read_bytes()
            key,=(key for key,row in self.case.coverage['entries'].items() if name in row['outputs'])
            before=b'<DataExchangeSettings>';after=(f'<DataExchangeSettings><ExchangePlanUUID>{selector}</ExchangePlanUUID>').encode('utf-8')
            self.assertNotIn(b'ExchangePlanUUID',old);changed=old.replace(before,after)
            self.own_submission();self.concurrent(lambda:file.write_bytes(changed));self.receive_root_streams_only({key})
            result=self.promote();proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual(proof['references']['added'],[plan])
            for directory in (self.case.working,Path(result['baseline_directory'])):
                tree,_,node,_=exchange.settings((directory/name).read_bytes())
                self.assertEqual(node.text,selector)
                self.assertFalse(any(item.findtext(exchange.Q+'Metadata')==selector for item in tree.findall(exchange.Q+'PriorityItem')))

    def test_incoming_standalone_and_the_represented_root_advance_together(self):
        from crs_tools.exports import configuration_export as export
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.formats import xml_namespaces

        root=self.case.ids['Configuration'];name=exchange.PATH
        self.assertIsNotNone(self.case.coverage['objects'][root]['definition'])
        file=self.case.working/name;old=file.read_bytes()
        config=self.case.working/'Configuration.xml';original=config.read_text(encoding='utf-8-sig')
        tree,ns=xml_namespaces.parse(original);q=export.Q
        version=tree.find(q+'Configuration/'+q+'Properties/'+q+'Version')
        self.assertIsNotNone(version);version.text='3.1.41.555'
        updated=xml_namespaces.render(tree,original,ns)
        settings=b'<ExchangePeriod>300</ExchangePeriod>';self.assertIn(settings,old)
        key,=(key for key,row in self.case.coverage['entries'].items() if name in row['outputs'])
        self.own_submission();source,_=self.case.cache.load_state()
        def edit():
            config.write_text(updated,encoding='utf-8')
            file.write_bytes(old.replace(settings,b'<ExchangePeriod>645</ExchangePeriod>'))
        self.concurrent(edit)
        confirmed,_=self.case.cache.load_state()
        self.assertNotEqual(confirmed['entries'][root],source['entries'][root])
        self.assertNotEqual(confirmed['entries'][key],source['entries'][key])
        result=self.promote()
        for directory in (self.case.working,Path(result['baseline_directory'])):
            self.assertEqual(exchange.settings((directory/name).read_bytes())[-1][1],'645')
            node=partial.metadata(directory/'Configuration.xml',root)
            self.assertEqual(node.findtext(q+'Properties/'+q+'Version'),'3.1.41.555')
        structure=self.current['refresh']['structure']
        self.assertEqual(structure['native_root_streams'][key]['action'],'modify')
        self.assertNotIn('native_root_collections',structure)

    def test_incoming_client_interface_checks_panel_order_without_a_new_root_version(self):
        from crs_tools.changes import xml_compare
        from crs_tools.formats import xml_namespaces
        from xml.etree import ElementTree as ET
        from test_client_application_interface import PATH,PANELS,layout

        root=self.case.ids['Configuration'];file=self.case.working/PATH
        raw=layout(position=str(uuid.uuid4())).decode('utf-8')
        tree,scopes=xml_namespaces.parse(raw);q=tree.tag.split('}')[0]+'}'
        top=tree.find(q+'top');next_top=ET.Element(q+'top');tree.insert(1,next_top)
        second=ET.SubElement(next_top,q+'panel',id=str(uuid.uuid4()))
        ET.SubElement(second,q+'uuid').text=PANELS[1]
        original=xml_namespaces.render(tree,raw,scopes).encode('utf-8');file.write_bytes(original)
        tree[:2]=[next_top,top]
        changed=xml_namespaces.render(tree,raw,scopes).encode('utf-8')
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            file=self.case.working/PATH;previous=file.read_bytes()
            key,=(key for key,row in self.case.coverage['entries'].items() if PATH in row['outputs'])
            self.own_submission();state,_=self.case.cache.load_state()
            self.concurrent(lambda:file.write_bytes(changed));self.receive_root_streams_only({key})
            confirmed,_=self.case.cache.load_state()
            self.assertEqual(confirmed['objects'][root]['local'],state['objects'][root]['local'])
            self.assertEqual(confirmed['entries'][root],state['entries'][root])
            marker=self.case.working/partial.MARKER;original_marker=marker.read_bytes()
            exporter=Driver.export_configuration
            def old_order(driver,cf,target,platform,**kwargs):
                report=exporter(driver,cf,target,platform,**kwargs)
                if target.name=='received':(target/PATH).write_bytes(previous)
                return report
            with mock.patch.object(Driver,'export_configuration',old_order):
                with self.assertRaisesRegex(ValueError,'differs from native client application interface'):self.promote()
            self.assertEqual(marker.read_bytes(),original_marker)
            self.assertEqual(file.read_bytes(),previous)
            result=self.promote();proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual((proof['action'],proof['path']),('modify',PATH))
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue(xml_compare.file_equal(PATH,changed,(directory/PATH).read_bytes()))

    def test_incoming_first_client_interface_uses_the_canonical_export(self):
        from crs_tools.changes import xml_compare
        from test_client_application_interface import PATH,layout

        root=self.case.ids['Configuration'];raw=layout('PictureOnLeftAndText')
        (self.case.working/PATH).write_bytes(raw)
        dto,compiled=self.model.prepare();key,=compiled['added_records']
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            self.own_submission();(self.case.working/self.own_file[0]).write_bytes(self.own_file[1])
            self.receive_packet(dto,compiled);result=self.promote()
            proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual((proof['action'],proof['path']),('create',PATH))
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue(xml_compare.file_equal(PATH,raw,(directory/PATH).read_bytes()))

    def test_incoming_deleted_client_interface_removes_the_stream_and_file(self):
        from crs_tools.formats import native_metadata as native
        from test_client_application_interface import PATH,layout

        root=self.case.ids['Configuration'];(self.case.working/PATH).write_bytes(layout())
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            key,=(key for key,row in self.case.coverage['entries'].items() if PATH in row['outputs'])
            self.own_submission();(self.case.working/self.own_file[0]).write_bytes(self.own_file[1])
            image,objects=self.own_confirmed();image.pop(key)
            streams=objects[root][0][11]
            pairs=[pair for pair in zip(streams[1::2],streams[2::2]) if native.val(pair[0])!=key]
            objects[root][0][11]=[native.atom(len(pairs)),*(item for pair in pairs for item in pair)]
            self.publish_received(image,objects);result=self.promote()
            self.assertEqual(self.current['refresh']['structure']['native_root_streams'][key]['action'],'delete')
            self.assertNotIn(key,self.current['entries'])
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertFalse((directory/PATH).exists())

    def root_catalog_plan(self,edit):
        from crs_tools.changes import root_registration_edits
        _,cf=self.case.cache.load_state()
        catalog=root_registration_edits.template(self.case.coverage,cf,self.case.data['platform'])['collections']['Catalog']
        catalog['after']=edit(catalog['before'])
        partial.json_file(self.case.working/root_registration_edits.PLAN_FILE,dict(schema=1,collections=dict(Catalog=catalog)))

    def new_opaque_catalog(self,*,with_form=False):
        oid,path=self.model.fixture.clone('Catalog','ConcurrentNativeCatalog',register=False)
        form=self.model.add_owned_form(path,'IncomingForm') if with_form else None
        self.root_catalog_plan(lambda before:[*before,oid])
        return oid,form,path

    def test_incoming_first_root_module_is_verified_with_configuration_xml_unavailable(self):
        root=self.case.ids['Configuration'];name='Ext/SessionModule.bsl'
        file=self.case.working/name;file.write_bytes(b'// incoming first session module\r\n')
        dto,compiled=self.model.prepare()
        stream=next(key for key,row in compiled['new_entries'].items() if row['outputs']==[name])
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[root]))
            self.own_submission()
            source=self.case.working/self.own_file[0];source.write_bytes(self.own_file[1])
            self.receive_packet(dto,compiled)
            result=self.promote()
            change=self.current['refresh']['structure']['native_root_streams'][stream]
            self.assertEqual(change['action'],'create')
            self.assertEqual(change['path'],name)
            received=(self.case.working/name).read_bytes()
            self.assertEqual(received.removeprefix(b'\xef\xbb\xbf'),file.read_bytes())
            self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),received)
            self.assertIsNone(self.current['objects'][root]['definition'])

    def test_incoming_root_module_edits_match_native_text_without_a_new_root_version(self):
        from crs_tools.exports import export_coverage

        root=self.case.ids['Configuration'];name='Ext/SessionModule.bsl';cleared='Ext/ExternalConnectionModule.bsl'
        original=b'// Original text of the session fixture\r\n'
        modified=b'// Changed text of the session fixture\r\n'
        old_connection=b'// Original text of the connection fixture\r\n'
        (self.case.working/name).write_bytes(original)
        (self.case.working/cleared).write_bytes(old_connection)
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            files={path:self.case.working/path for path in (name,cleared)}
            keys={path:key for key,row in self.case.coverage['entries'].items() for path in row['outputs'] if path in files}
            self.assertEqual(keys.keys(),files.keys())
            self.own_submission();source,_=self.case.cache.load_state()
            def edit():
                files[name].write_bytes(modified);files[cleared].write_bytes(b'')
            self.concurrent(edit);self.receive_root_streams_only(set(keys.values()))
            confirmed,_=self.case.cache.load_state()
            self.assertEqual(confirmed['objects'][root]['local'],source['objects'][root]['local'])
            self.assertEqual(confirmed['entries'][root],source['entries'][root])
            marker=self.case.working/partial.MARKER;old_marker=marker.read_bytes()
            exporter=Driver.export_configuration

            def omit(target,report,path):
                exports=report['export'];storage=exports['storage']
                row=next(row for row in storage['entries'] if row['logical_key']==keys[path])
                if row['outputs']:
                    self.assertEqual(row['outputs'],[path]);self.assertEqual(row['disposition'],'supported')
                    (target/path).unlink();row.update(disposition='opaque',outputs=[])
                    exports['files_written']-=1;storage['supported']-=1;storage['opaque']+=1

            working_before={path:file.read_bytes() for path,file in files.items()}
            self.assertEqual(working_before[name].removeprefix(b'\xef\xbb\xbf'),original)
            self.assertEqual(working_before[cleared].removeprefix(b'\xef\xbb\xbf'),old_connection)
            for defect,message in (('altered','differs from native text'),('omitted','lacks its complete canonical export')):
                def damaged(driver,cf,target,platform,**kwargs):
                    report=exporter(driver,cf,target,platform,**kwargs)
                    if target.name=='received':
                        if defect=='altered':(target/name).write_bytes(original)
                        else:omit(target,report,name)
                    return report
                with mock.patch.object(Driver,'export_configuration',damaged):
                    with self.assertRaisesRegex(ValueError,message):self.promote()
                self.assertEqual(marker.read_bytes(),old_marker)
                self.assertEqual({path:file.read_bytes() for path,file in files.items()},working_before)

            def omit_empty(driver,cf,target,platform,**kwargs):
                report=exporter(driver,cf,target,platform,**kwargs)
                if target.name=='received':omit(target,report,cleared)
                return report
            with mock.patch.object(Driver,'export_configuration',omit_empty):result=self.promote()
            changes=self.current['refresh']['structure']['native_root_streams']
            self.assertEqual({key:proof['action'] for key,proof in changes.items()},dict.fromkeys(keys.values(),'modify'))
            self.assertIn(keys[cleared],self.current['entries'])
            received=(self.case.working/name).read_bytes()
            self.assertEqual(received.removeprefix(b'\xef\xbb\xbf'),modified)
            self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),received)
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertEqual((directory/cleared).read_bytes(),b'')
            self.case.basis=result;self.case.coverage=self.current
            self.assertFalse(self.model.fixture.compile(plan=True)['has_changes'])
            files[cleared].write_bytes(old_connection)
            refilled=self.model.fixture.compile()
            self.assertEqual(refilled['changed_records'],[keys[cleared]])
            self.assertEqual(export_coverage._module(cf_records.read_records(refilled['compiled_cf'],{keys[cleared]})[keys[cleared]]),
                             old_connection.decode('utf-8'))

    def write_root_help(self,html,attachments):
        index=self.case.working/'Ext/Help.xml';folder=index.with_suffix('');folder.mkdir(parents=True,exist_ok=True)
        index.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        (folder/'ru.html').write_bytes(html)
        for name,content in attachments.items():
            path=folder/'_files'/name;path.parent.mkdir(exist_ok=True);path.write_bytes(content)

    def test_incoming_root_help_materializes_index_page_and_attachment(self):
        from crs_tools.changes import xml_compare

        root=self.case.ids['Configuration'];name='Ext/Help.xml'
        page=xml_compare.HELP_DOCTYPE+b'<html><body>Incoming root help</body></html>'
        attachment=b'\x00\xffverified incoming attachment'
        self.write_root_help(page,{'resource.bin':attachment})
        dto,compiled=self.model.prepare()
        stream,=(key for key,row in compiled['new_entries'].items() if name in row['outputs'])
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            self.own_submission()
            (self.case.working/self.own_file[0]).write_bytes(self.own_file[1])
            self.receive_packet(dto,compiled)
            result=self.promote()
            proof=self.current['refresh']['structure']['native_root_streams'][stream]
            self.assertEqual((proof['action'],proof['path'],proof['codec']),('create',name,'Help'))
            self.assertIsNone(self.current['objects'][root]['definition'])
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue((directory/name).is_file())
                self.assertTrue(xml_compare.file_equal('Ext/Help/ru.html',page,(directory/'Ext/Help/ru.html').read_bytes()))
                self.assertEqual((directory/'Ext/Help/_files/resource.bin').read_bytes(),attachment)

    def test_incoming_root_help_replaces_page_and_attachment_with_unchanged_root_version(self):
        from crs_tools.changes import xml_compare

        root=self.case.ids['Configuration'];index='Ext/Help.xml';page_path='Ext/Help/ru.html'
        first='Ext/Help/_files/old.bin';last='Ext/Help/_files/new.bin'
        old_page=xml_compare.HELP_DOCTYPE+b'<html><body>Old root help</body></html>'
        new_page=xml_compare.HELP_DOCTYPE+b'<html><body>New root help</body></html>'
        self.write_root_help(old_page,{'old.bin':b'original'});self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            self.own_submission()
            source,_=self.case.cache.load_state()
            key,=(key for key,row in self.case.coverage['entries'].items() if index in row['outputs'])
            def edit():
                (self.case.working/first).unlink()
                self.write_root_help(new_page,{'new.bin':b'changed attachment'})
            self.concurrent(edit);self.receive_root_streams_only({key})
            received,_=self.case.cache.load_state()
            self.assertEqual(received['objects'][root]['local'],source['objects'][root]['local'])
            self.assertEqual(received['entries'][root],source['entries'][root])
            marker=self.case.working/partial.MARKER;original_marker=marker.read_bytes()
            exporter=Driver.export_configuration
            def corrupt_attachment(driver,cf,target,platform,**kwargs):
                report=exporter(driver,cf,target,platform,**kwargs)
                if target.name=='received':(target/last).write_bytes(b'foreign attachment')
                return report
            with mock.patch.object(Driver,'export_configuration',corrupt_attachment):
                with self.assertRaisesRegex(ValueError,'changed native help content'):self.promote()
            self.assertEqual(marker.read_bytes(),original_marker)
            self.assertEqual((self.case.working/first).read_bytes(),b'original')
            result=self.promote()
            self.assertEqual(self.current['refresh']['structure']['native_root_streams'][key]['action'],'modify')
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue(xml_compare.file_equal(page_path,new_page,(directory/page_path).read_bytes()))
                self.assertEqual((directory/last).read_bytes(),b'changed attachment')
                self.assertFalse((directory/first).exists())

    def check_incoming_root_help_clear(self,*,keep_stream):
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes import xml_compare

        root=self.case.ids['Configuration'];index='Ext/Help.xml'
        self.write_root_help(xml_compare.HELP_DOCTYPE+b'<html><body>Old help</body></html>',{'old.bin':b'attachment'})
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            key,=(key for key,row in self.case.coverage['entries'].items() if index in row['outputs'])
            files=self.case.coverage['entries'][key]['outputs']
            self.own_submission();(self.case.working/self.own_file[0]).write_bytes(self.own_file[1])
            image,objects=self.own_confirmed()
            streams=objects[root][0][11]
            pairs=[pair for pair in zip(streams[1::2],streams[2::2]) if native.val(pair[0])!=key]
            if keep_stream:
                image[key]=b'{5,0,0}';pairs.append((native.atom(key,True),native.atom(str(uuid.uuid4()))))
            else:image.pop(key)
            objects[root][0][11]=[native.atom(len(pairs)),*(item for pair in pairs for item in pair)]
            self.publish_received(image,objects)
            result=self.promote()
            proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual(proof['action'],'modify' if keep_stream else 'delete')
            self.assertEqual(key in self.current['entries'],keep_stream)
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue(all(not (directory/name).exists() for name in files if name!=index))
                primary=directory/index
                if keep_stream and primary.exists():
                    from xml.etree import ElementTree as ET
                    self.assertEqual(len(ET.fromstring(primary.read_bytes())),0)
                else:self.assertFalse(primary.exists())

    def test_incoming_deleted_root_help_removes_the_whole_bundle(self):
        self.check_incoming_root_help_clear(keep_stream=False)

    def test_incoming_empty_root_help_clears_files_while_preserving_native_stream(self):
        self.check_incoming_root_help_clear(keep_stream=True)

    def write_root_interfaces(self):
        result={}
        for stem,fixture in (('CommandInterface','native_command_interface'),
                             ('MainSectionCommandInterface','native_main_section_interface')):
            example=json.loads(Path(__file__).with_name('fixtures').joinpath(fixture+'.json').read_text(encoding='utf-8'))
            name=f'Ext/{stem}.xml';raw=example['xml'].encode('utf-8')
            (self.case.working/name).write_bytes(raw)
            result[example['stream']]=(name,raw)
        return result

    def test_incoming_first_root_command_interfaces_match_their_native_streams(self):
        from crs_tools.changes import xml_compare
        from crs_tools.formats import xml_namespaces
        from xml.etree import ElementTree as ET

        root=self.case.ids['Configuration'];interfaces=self.write_root_interfaces()
        page='Ext/HomePageWorkArea.xml';path=self.case.working/page
        old=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(old);q=tree.tag.split('}')[0]+'}'
        tree.find(q+'WorkingAreaTemplate').text='TwoColumnsEqualWidth'
        tree.remove(tree.find(q+'Column'));tree.extend([ET.Element(q+'LeftColumn'),ET.Element(q+'RightColumn')])
        page_xml=xml_namespaces.render(tree,old,scopes).encode('utf-8');path.write_bytes(page_xml)
        page_key,=(key for key,row in self.case.coverage['entries'].items() if page in row['outputs'])
        dto,compiled=self.model.prepare()
        self.assertEqual(set(compiled['added_records']),set(interfaces))
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            self.own_submission();(self.case.working/self.own_file[0]).write_bytes(self.own_file[1])
            self.receive_packet(dto,compiled)
            expected_files={name for name,_ in interfaces.values()}|{page}
            compiler=Driver.execute;contexts=[]
            def observe(driver,*args,**options):
                if args[:2]==('cf','bootstrap'):
                    inputs=Path(args[2]);matched={name for name in expected_files if (inputs/name).exists()}
                    if matched:contexts.append(matched)
                return compiler(driver,*args,**options)
            with mock.patch.object(Driver,'execute',observe):result=self.promote()
            self.assertEqual(contexts,[expected_files])
            changes=self.current['refresh']['structure']['native_root_streams']
            self.assertEqual({key:row['action'] for key,row in changes.items()},{**dict.fromkeys(interfaces,'create'),page_key:'modify'})
            for name,raw in [*interfaces.values(),(page,page_xml)]:
                for directory in (self.case.working,Path(result['baseline_directory'])):
                    self.assertTrue(xml_compare.file_equal(name,raw,(directory/name).read_bytes()))

    def test_incoming_command_interfaces_reject_changed_visibility_and_clear_empty_interface(self):
        from crs_tools.changes import xml_compare

        root=self.case.ids['Configuration'];interfaces=self.write_root_interfaces()
        changed,cleared=interfaces
        name,original=interfaces[changed];clear_name,_=interfaces[cleared]
        desired=original.replace(b'>true<',b'>false<')
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            self.own_submission();source,_=self.case.cache.load_state()
            def modify():
                (self.case.working/name).write_bytes(desired)
                empty=b'<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
                (self.case.working/clear_name).write_bytes(empty)
            self.concurrent(modify);self.receive_root_streams_only(set(interfaces))
            confirmed,_=self.case.cache.load_state()
            self.assertEqual(confirmed['objects'][root]['local'],source['objects'][root]['local'])
            self.assertEqual(confirmed['entries'][root],source['entries'][root])
            old=(self.case.working/name).read_bytes();marker=self.case.working/partial.MARKER;old_marker=marker.read_bytes()
            exporter=Driver.export_configuration
            def wrong_visibility(target,report):
                (target/name).write_bytes(original)
            def omit_nonempty(target,report):
                (target/name).unlink();export=report['export'];storage=export['storage']
                row=next(row for row in storage['entries'] if row['logical_key']==changed)
                row.update(disposition='opaque',outputs=[])
                export['files_written']-=1;storage['supported']-=1;storage['opaque']+=1
            for damage,message in ((wrong_visibility,'differs from native command interface'),
                                   (omit_nonempty,'lacks its canonical export')):
                def damaged_export(driver,cf,target,platform,**kwargs):
                    report=exporter(driver,cf,target,platform,**kwargs)
                    if target.name=='received':damage(target,report)
                    return report
                with mock.patch.object(Driver,'export_configuration',damaged_export):
                    with self.assertRaisesRegex(ValueError,message):self.promote()
                self.assertEqual(marker.read_bytes(),old_marker)
                self.assertEqual((self.case.working/name).read_bytes(),old)
                self.assertTrue((self.case.working/clear_name).exists())
            result=self.promote();changes=self.current['refresh']['structure']['native_root_streams']
            self.assertEqual({key:row['action'] for key,row in changes.items()},dict.fromkeys(interfaces,'modify'))
            self.assertIn(cleared,self.current['entries'])
            for directory in (self.case.working,Path(result['baseline_directory'])):
                self.assertTrue(xml_compare.file_equal(name,desired,(directory/name).read_bytes()))
                self.assertFalse((directory/clear_name).exists())

    def write_root_picture(self,slot,payload_name,content):
        primary=self.case.working/f'Ext/{slot}.xml';payload=primary.with_suffix('')/payload_name
        payload.parent.mkdir(parents=True,exist_ok=True)
        xml=b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>FILE</xr:Abs><xr:LoadTransparent>true</xr:LoadTransparent><xr:TransparentPixel x="0" y="0"/></Picture></ExtPicture>'
        primary.write_bytes(xml.replace(b'FILE',payload_name.encode('ascii')))
        payload.write_bytes(content)

    def test_incoming_root_picture_materializes_the_whole_bundle_without_root_xml(self):
        from test_object_resources import ObjectResourceTests

        root=self.case.ids['Configuration'];name='Ext/Splash.xml';binary='Ext/Splash/Picture.png'
        content=ObjectResourceTests.png((255,0,0));self.write_root_picture('Splash','Picture.png',content)
        dto,compiled=self.model.prepare()
        stream,=(key for key,row in compiled['new_entries'].items() if name in row['outputs'])
        original=self.case.image[root]
        self.assertEqual(fixtures.packet_objects(dto)[root][1],original)
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[root]))
            self.own_submission()
            source=self.case.working/self.own_file[0];source.write_bytes(self.own_file[1])
            self.receive_packet(dto,compiled)
            result=self.promote()
            change=self.current['refresh']['structure']['native_root_streams'][stream]
            self.assertEqual((change['action'],change['path']),('create',name))
            self.assertEqual(change['picture'],dict(sha256=repository_cache.digest(content),transparent=True,pixel=[0,0]))
            self.assertEqual((self.case.working/binary).read_bytes(),content)
            self.assertEqual((Path(result['baseline_directory'])/binary).read_bytes(),content)
            self.assertIsNone(self.current['objects'][root]['definition'])

    def test_incoming_root_picture_replaces_and_deletes_clean_bundles_with_unchanged_root_version(self):
        from test_object_resources import ObjectResourceTests

        root=self.case.ids['Configuration'];png=ObjectResourceTests.png((255,0,0))
        old_picture='Ext/Splash/Picture.png';new_picture='Ext/Splash/Picture.gif'
        removed={'Ext/MainSectionPicture.xml','Ext/MainSectionPicture/Picture.png'}
        gif=base64.b64decode('R0lGODlhAQABAIABAP///wAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==')
        self.write_root_picture('Splash','Picture.png',png)
        self.write_root_picture('MainSectionPicture','Picture.png',png)
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[root]))
            self.own_submission()
            state,_=self.case.cache.load_state()
            splash,=(key for key,row in self.case.coverage['entries'].items() if old_picture in row['outputs'])
            discarded,=(key for key,row in self.case.coverage['entries'].items() if removed<=set(row['outputs']))
            def edit():
                (self.case.working/old_picture).unlink()
                self.write_root_picture('Splash','Picture.gif',gif)
            self.concurrent(edit)

            self.receive_root_streams_only({splash},{discarded})
            received,_=self.case.cache.load_state()
            self.assertEqual(received['objects'][root]['local'],state['objects'][root]['local'])
            self.assertEqual(received['entries'][root],state['entries'][root])

            marker=self.case.working/partial.MARKER;original_marker=marker.read_bytes()
            export=Driver.export_configuration
            def foreign_picture(driver,source,target,platform,**kwargs):
                report=export(driver,source,target,platform,**kwargs)
                if target.name=='received':(target/new_picture).write_bytes(png)
                return report
            with mock.patch.object(Driver,'export_configuration',foreign_picture):
                with self.assertRaisesRegex(ValueError,'differs from native payload or transparency'):self.promote()
            self.assertEqual(marker.read_bytes(),original_marker)
            self.assertEqual((self.case.working/old_picture).read_bytes(),png)

            result=self.promote();proofs=self.current['refresh']['structure']['native_root_streams']
            self.assertEqual({key:row['action'] for key,row in proofs.items()},{splash:'modify',discarded:'delete'})
            for location in (self.case.working,Path(result['baseline_directory'])):
                self.assertEqual((location/new_picture).read_bytes(),gif)
                self.assertTrue(all(not (location/name).exists() for name in removed|{old_picture}))

    def test_incoming_home_page_checks_layout_without_a_change_to_root_or_links(self):
        from crs_tools.changes import xml_compare
        from crs_tools.changes import xml_metadata_references
        from crs_tools.formats import xml_namespaces
        from xml.etree import ElementTree as ET

        root=self.case.ids['Configuration'];name='Ext/HomePageWorkArea.xml'
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[root]))
            file=self.case.working/name;original=file.read_bytes()
            tree,scopes=xml_namespaces.parse(original.decode('utf-8-sig'));q=tree.tag.split('}')[0]+'}'
            tree.find(q+'WorkingAreaTemplate').text='TwoColumnsEqualWidth'
            right=tree.find(q+'Column');right.tag=q+'RightColumn';tree.insert(1,ET.Element(q+'LeftColumn'))
            right.find(q+'Item/'+q+'Height').text='27'
            edited=xml_namespaces.render(tree,original.decode('utf-8-sig'),scopes).encode('utf-8')
            self.assertEqual(xml_metadata_references.read(original.decode('utf-8-sig'))[0],
                             xml_metadata_references.read(edited.decode('utf-8'))[0])
            key,=(key for key,row in self.case.coverage['entries'].items() if name in row['outputs'])
            self.own_submission();source,_=self.case.cache.load_state()
            self.concurrent(lambda:file.write_bytes(edited));self.receive_root_streams_only({key})
            confirmed,_=self.case.cache.load_state()
            self.assertEqual(confirmed['objects'][root]['local'],source['objects'][root]['local'])
            self.assertEqual(confirmed['entries'][root],source['entries'][root])

            marker=self.case.working/partial.MARKER;old_marker=marker.read_bytes()
            exporter=Driver.export_configuration
            for property_name in ('height','column'):
                def tampered(driver,cf,target,platform,**kwargs):
                    report=exporter(driver,cf,target,platform,**kwargs)
                    if target.name=='received':
                        output=target/name;raw=output.read_text(encoding='utf-8-sig')
                        layout,ns=xml_namespaces.parse(raw);right=layout.find(q+'RightColumn');item=right.find(q+'Item')
                        if property_name=='height':item.find(q+'Height').text='10'
                        else:
                            right.remove(item);layout.find(q+'LeftColumn').append(item)
                        output.write_text(xml_namespaces.render(layout,raw,ns),encoding='utf-8')
                    return report
                with mock.patch.object(Driver,'export_configuration',tampered):
                    with self.assertRaisesRegex(ValueError,'differs from native home page'):self.promote()
                self.assertEqual(marker.read_bytes(),old_marker)
                self.assertEqual(file.read_bytes(),original)
            result=self.promote();change=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual(change['action'],'modify')
            self.assertEqual(change['references'],dict(added=[],removed=[]))
            for path in (file,Path(result['baseline_directory'])/name):
                self.assertTrue(xml_compare.file_equal(name,edited,path.read_bytes()))

    def test_incoming_deleted_root_home_page_loses_its_native_key_and_clean_file(self):
        from crs_tools.formats import native_metadata as native
        root=self.case.ids['Configuration'];name='Ext/HomePageWorkArea.xml'
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[root]))
            file=self.case.working/name;self.assertTrue(file.is_file())
            key=next(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[name])
            self.own_submission()
            source=self.case.working/self.own_file[0];source.write_bytes(self.own_file[1])
            image,objects=self.own_confirmed()
            image.pop(key)
            metadata=objects[root][0];streams=metadata[11]
            retained=[pair for pair in zip(streams[1::2],streams[2::2]) if native.val(pair[0])!=key]
            metadata[11]=[native.atom(len(retained)),*(atom for pair in retained for atom in pair)]
            self.publish_received(image,objects)
            result=self.promote()
            proof=self.current['refresh']['structure']['native_root_streams'][key]
            self.assertEqual(proof['action'],'delete')
            self.assertNotIn(key,self.current['entries'])
            self.assertFalse(file.exists())
            self.assertFalse((Path(result['baseline_directory'])/name).exists())

    def test_incoming_creation_uses_native_registration_without_configuration_xml(self):
        root=self.case.ids['Configuration']
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root();self.own_submission()
            oid,form,path=self.concurrent(lambda:self.new_opaque_catalog(with_form=True))
            result=self.promote()
            self.assertEqual(set(self.current['refresh']['structure']['added_ids']),{oid,form})
            self.assertTrue(self.current['refresh']['structure']['native_root_collections'])
            self.assertFalse(path.exists())
            self.assertIsNone(self.current['objects'][root]['definition'])
            self.assertEqual(self.current['objects'][form]['parent_id'],oid)
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_root_text_advances_opaque_baseline_with_own_catalog_edit(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes import partial_incoming
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        original=self.case.image[root]
        control=self.case.working/root_registration_edits.PLAN_FILE
        documents=native.Parser(original.decode('utf-8-sig')).documents()
        fields=native_configuration_reader.text_property_fields(documents,root,self.case.data['platform'])
        changes={name:dict(before=native.val(fields[name]),after=value)
                 for name,value in dict(Version='4.5.6',NamePrefix='Incoming',Comment='Report "change"').items()}
        partial.json_file(control,dict(schema=1,collections={},properties=changes))
        addressed=self.model.prepare_addressed(root,[control],set())
        headers,body,streams=fixtures.packet_objects(addressed)[root]
        self.assertFalse(streams)

        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            state,_=self.case.cache.load_state()
            with self.assertRaisesRegex(ValueError,'outside verified registrations and root properties'):
                partial_incoming.verify_root_body(self.case.coverage,state,original,body.replace(b'{',b'{ ',1))
            self.own_submission()
            name,raw=self.own_file
            (self.case.working/name).write_bytes(raw)
            image,objects=self.own_confirmed()
            image[root]=body
            objects[root]=fixtures.source_docs(headers)
            self.publish_received(image,objects)
            result=self.promote()
            self.assertIsNone(self.current['objects'][root]['definition'])
            self.assertEqual(self.current['refresh']['structure']['native_root_properties'],changes)
            self.assertEqual((self.case.working/name).read_bytes(),raw)
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_default_language_advances_opaque_root_with_own_catalog_change(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes import partial_incoming
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        language=self.case.ids['Language']
        catalog=self.case.ids['Catalog']
        source=self.case.image[root]
        control=self.case.working/root_registration_edits.PLAN_FILE
        partial.json_file(control,dict(schema=1,collections={},default_language=dict(before=language,after=None)))
        addressed=self.model.prepare_addressed(root,[control],set())
        headers,body,streams=fixtures.packet_objects(addressed)[root]
        self.assertFalse(streams)

        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            state,_=self.case.cache.load_state()
            platform=state['platform']
            text=body.decode('utf-8-sig')
            _,slot=native_configuration_reader.default_language_field(native.Parser(text).documents(),root,platform)
            foreign=splice(body,text,[(slot.start,slot.end,catalog)])
            with self.assertRaisesRegex(ValueError,'DefaultLanguage is not a registered language'):
                partial_incoming.verify_root_body(self.case.coverage,state,source,foreign)
            with self.assertRaisesRegex(ValueError,'outside verified registrations and root properties'):
                partial_incoming.verify_root_body(self.case.coverage,state,source,body.replace(b'{',b'{ ',1))

            self.own_submission()
            name,raw=self.own_file
            (self.case.working/name).write_bytes(raw)
            image,objects=self.own_confirmed()
            image[root]=body
            objects[root]=fixtures.source_docs(headers)
            self.publish_received(image,objects)
            result=self.promote()
            self.assertIsNone(self.current['objects'][root]['definition'])
            self.assertEqual(self.current['refresh']['structure']['native_root_default_language'],
                dict(before=language,after=None))
            self.assertEqual((self.case.working/name).read_bytes(),raw)
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_default_roles_advance_opaque_root_with_unchanged_submitted_catalog(self):
        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        names=('ConcurrentFirstDefaultRole','ConcurrentSecondDefaultRole')
        roles=fixtures.set_default_roles(config,names,create=names)
        self.model.advance(*self.model.prepare())
        role_ids=[roles[name][0] for name in names]
        fixtures.set_default_roles(config,(names[1],))
        addressed=self.model.prepare_addressed(root,[config],set())
        headers,body,streams=fixtures.packet_objects(addressed)[root]
        self.assertFalse(streams)

        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            self.own_submission()
            name,raw=self.own_file
            (self.case.working/name).write_bytes(raw)
            image,objects=self.own_confirmed()
            image[root]=body
            objects[root]=fixtures.source_docs(headers)
            self.publish_received(image,objects)
            result=self.promote()
            self.assertIsNone(self.current['objects'][root]['definition'])
            self.assertEqual(self.current['refresh']['structure']['native_root_default_roles'],
                dict(before=role_ids,after=role_ids[1:]))
            self.assertEqual((self.case.working/name).read_bytes(),raw)
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_creation_can_change_the_opaque_roots_home_page(self):
        from crs_tools.formats import xml_namespaces
        root=self.case.ids['Configuration'];page='Ext/HomePageWorkArea.xml'
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[root]))
            file=self.case.working/page;old_page=file.read_text(encoding='utf-8-sig')
            self.own_submission()
            link='Catalog.ConcurrentNativeCatalog.Form.IncomingForm'
            def add():
                ids=self.new_opaque_catalog(with_form=True)
                tree,scopes=xml_namespaces.parse(old_page);q=tree.tag.split('}')[0]+'}'
                column=tree.find(q+'Column');item=copy.deepcopy(column.find(q+'Item'))
                item.find(q+'Form').text=link;column.append(item)
                file.write_text(xml_namespaces.render(tree,old_page,scopes),encoding='utf-8')
                return ids
            oid,form,_=self.concurrent(add)
            execute=Driver.execute
            pointer=(self.case.cache.directory/'baseline.json').read_bytes()
            for defect,message in (('link','home page export differs from native links'),
                                   ('order','differs from native home page')):
                def damaged(driver,*args,**options):
                    report=execute(driver,*args,**options)
                    if args[:2]==('cf','export'):
                        output=Path(args[3])/page;xml=output.read_text(encoding='utf-8-sig')
                        self.assertIn(link,xml)
                        if defect=='link':xml=xml.replace(link,'CommonForm.Wrong')
                        else:
                            tree,scopes=xml_namespaces.parse(xml);q=tree.tag.split('}')[0]+'}'
                            column=tree.find(q+'Column');self.assertEqual(len(column),2)
                            column[:]=reversed(column)
                            xml=xml_namespaces.render(tree,xml,scopes)
                        output.write_text(xml,encoding='utf-8')
                    return report
                with mock.patch.object(Driver,'execute',damaged):
                    with self.assertRaisesRegex(ValueError,message):self.promote()
                self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)
            result=self.promote()
            self.assertIn(link,file.read_text(encoding='utf-8-sig'))
            self.assertIsNone(self.current['objects'][root]['definition'])
            change=self.current['refresh']['structure']
            self.assertEqual(set(change['added_ids']),{oid,form})
            self.assertTrue(change['native_root_collections'])
            resource=next(row for row in change['native_root_streams'].values() if row['path']==page)
            self.assertIn(form,resource['references']['added'])
            self.assertIn(link,resource['names'])
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_rename_uses_native_registration_without_configuration_xml(self):
        oid,form,_=self.added(form=True)
        root=self.case.ids['Configuration']
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                     object_ids=[oid,form]))
            self.own_submission()
            old,new=self.concurrent(lambda:self.rename(oid,'ConcurrentNativeRename'))
            result=self.promote()
            self.assertFalse(old.exists());self.assertTrue(new.is_file())
            self.assertIsNone(self.current['objects'][root]['definition'])
            self.assertEqual(self.current['objects'][oid]['definition']['name'],'ConcurrentNativeRename')
            form_path=self.current['objects'][form]['definition']['path']
            self.assertTrue((self.case.working/form_path).is_file())
            self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                                               baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_deletion_verifies_native_collection_without_configuration_xml(self):
        from crs_tools.changes import root_registration_edits
        root=self.case.ids['Configuration']
        with self.model.hide_from_export({root}):
            self.adopt_opaque_root()
            oid,_,path=self.new_opaque_catalog()
            dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
            (self.case.working/root_registration_edits.PLAN_FILE).unlink()
            self.own_submission()
            self.concurrent(lambda:self.root_catalog_plan(lambda before:[key for key in before if key!=oid]))
            self.promote()
            self.assertEqual(self.current['refresh']['structure']['removed_ids'],[oid])
            self.assertTrue(self.current['refresh']['structure']['native_root_collections'])
            self.assertFalse(path.exists())

    def test_incoming_creation_updates_parent_and_keeps_new_object_sparse(self):
        self.own_submission()
        oid,path=self.concurrent(lambda:self.model.fixture.clone('Catalog','ConcurrentCatalog'))
        result=self.promote();self.assertIn(oid,self.current['objects']);self.assertFalse(path.exists())
        self.assertIn(b'<Catalog>ConcurrentCatalog</Catalog>',(self.case.working/'Configuration.xml').read_bytes())
        self.assertEqual(self.current['refresh']['structure']['added_ids'],[oid])
        self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))['has_changes'])
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id'],object_ids=[oid]))
        self.assertTrue(path.is_file());self.assertEqual(self.promote()['baseline_id'],result['baseline_id'])

    def test_incoming_deletion_removes_clean_materialized_files(self):
        oid,_,path=self.added();self.own_submission()
        def remove():
            root=self.model.fixture.root;name=self.case.coverage['objects'][oid]['definition']['name']
            root.write_text(root.read_text(encoding='utf-8-sig').replace('<Catalog>'+name+'</Catalog>',''),encoding='utf-8')
        self.concurrent(remove);self.promote()
        self.assertNotIn(oid,self.current['objects']);self.assertFalse(path.exists())
        self.assertEqual(self.current['refresh']['structure']['removed_ids'],[oid])

    def test_incoming_rename_relocates_materialized_subtree(self):
        oid,form,path=self.added(form=True);self.own_submission()
        old,new=self.concurrent(lambda:self.rename(oid,'ConcurrentRename'))
        result=self.promote();self.assertFalse(old.exists());self.assertTrue(new.is_file())
        self.assertEqual(self.current['objects'][oid]['definition']['name'],'ConcurrentRename')
        form_path=self.current['objects'][form]['definition']['path']
        self.assertTrue((self.case.working/form_path).is_file())
        self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))['has_changes'])

    def test_incoming_rename_collision_saves_absent_base_and_can_be_resolved(self):
        oid,_,_=self.added();self.own_submission()
        old,new=self.concurrent(lambda:self.rename(oid,'ConcurrentRename'))
        new.write_bytes(b'local unrelated file at incoming path')
        with self.assertRaises(refresh.WorkspaceConflict):self.promote()
        request=dict(self.update,binding=dict(repository_id=self.case.data['repository_id'],platform=self.case.data['platform']),packet_sha256=self.own[0]['review']['packet_sha256'])
        report=workspace_recovery.inspect(request);self.assertEqual(len(report['files']),1);row=report['files'][0]
        self.assertIsNone(row['base_file']);self.assertIsNone(row['base_sha256'])
        self.assertEqual(Path(row['local_file']).read_bytes(),b'local unrelated file at incoming path')
        request.update(conflict_sha256=report['conflict_sha256'],resolutions=[dict(path=row['path'],choice='incoming',expected_local_sha256=row['current_local_sha256'])])
        result=workspace_recovery.resolve(request);self.assertTrue(result['workspace_updated']);self.assertFalse(old.exists())
        self.assertIn(b'<Name>ConcurrentRename</Name>',new.read_bytes())
        self.assertTrue(workspace_recovery.resolve(request)['already_resolved'])

    def test_incoming_rename_keeps_explicit_empty_form_module_at_new_path(self):
        oid,form,_=self.added(form=True,empty=True);self.own_submission()
        self.concurrent(lambda:self.rename(oid,'ConcurrentRename'));self.promote()
        definition=self.current['objects'][form]['definition']['path']
        module=definition[:-4]+'/Ext/Form/Module.bsl'
        self.assertIn(module,self.current['files']);self.assertEqual((self.case.working/module).read_bytes(),b'')

    def test_incoming_uuid_replacement_under_same_name_updates_materialized_owner(self):
        old,_,path=self.added();self.own_submission()
        name=self.case.coverage['objects'][old]['definition']['name']
        new,_=self.concurrent(lambda:self.model.fixture.clone('Catalog',name,register=False))
        result=self.promote();self.assertNotIn(old,self.current['objects']);self.assertIn(new,self.current['objects'])
        self.assertIn(new.encode(),path.read_bytes())
        self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))['has_changes'])

    def test_concurrent_change_to_submitted_object_cannot_be_promoted(self):
        self.own_submission()
        def conflicting():
            path=self.case.working/self.own_file[0]
            raw=path.read_bytes();edited,count=re.subn(rb'<Comment(?:\s*/>|>.*?</Comment>)',b'<Comment>conflicting other submission</Comment>',raw,count=1,flags=re.S)
            self.assertEqual(count,1);path.write_bytes(edited)
        self.concurrent(conflicting);pointer=(self.case.cache.directory/'baseline.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'native contents'):self.promote()
        self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_export_cannot_omit_a_registered_native_child(self):
        self.own_submission();self.concurrent(lambda:self.model.fixture.clone('Catalog','ConcurrentCatalog'))
        execute=Driver.execute;pointer=(self.case.cache.directory/'baseline.json').read_bytes()
        def incomplete(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','export'):
                path=Path(args[3])/'Configuration.xml'
                path.write_text(path.read_text(encoding='utf-8-sig').replace('<Catalog>ConcurrentCatalog</Catalog>',''),encoding='utf-8')
            return result
        with mock.patch.object(Driver,'execute',incomplete):
            with self.assertRaisesRegex(ValueError,'parent registration|child map|collection count'):self.promote()
        self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_entry_export_failure_cannot_be_interpreted_as_incoming_deletion(self):
        self.own_submission();self.concurrent(lambda:self.model.fixture.clone('Catalog','ConcurrentCatalog'))
        execute=Driver.execute;pointer=(self.case.cache.directory/'baseline.json').read_bytes()
        oid=self.case.ids['CommonForm'];name=self.case.coverage['objects'][oid]['definition']['path']
        def lost(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','export'):
                (Path(args[3])/name).unlink();result=copy.deepcopy(result);result['ok']=False
                result['errors']=[dict(code='entry_export_failed',message='simulated unselected export failure')]
                result['export']['files_written']-=1;storage=result['export']['storage']
                storage['supported']-=1;storage['failed']+=1
                row=next(row for row in storage['entries'] if row['logical_key']==oid)
                row.update(disposition='failed',outputs=[])
            return result
        with mock.patch.object(Driver,'execute',lost):
            with self.assertRaisesRegex(ValueError,'lost a represented|lost supported'):self.promote()
        self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_incoming_module_clear_does_not_restore_old_nonempty_text(self):
        _,form,path=self.added(form=True,module=b'// original form module\n');self.own_submission()
        module=path.with_suffix('')/'Ext/Form/Module.bsl'
        self.concurrent(lambda:module.write_bytes(b''));result=self.promote()
        name=module.relative_to(self.case.working).as_posix()
        if name in self.current['files']:self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),b'')
        self.assertFalse(module.exists() and module.read_bytes())
        self.assertFalse(baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))['has_changes'])


if __name__=='__main__':unittest.main()
