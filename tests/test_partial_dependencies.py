"""Whole-file references use shared graph rules with unavailable XML retained."""
import base64,copy,json,os,sys,tempfile,types,unittest,uuid,zlib
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.metadata import compiled_graph
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.build import partial_preparation
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import compiled_dependencies
from crs_tools.exports import configuration_export as export
from crs_tools.changes import partial_dependencies
from crs_tools.metadata import native_object_reader
from crs_tools.formats import xml_namespaces
from xml.etree import ElementTree as ET


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class NativePartialDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.data=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text(encoding='utf-8'))
        source=self.work/'source.cf';source.write_bytes(base64.b64decode(self.data['source_cf']))
        root,objects,_=repository_cache.inventory(self.data['context'])
        self.cache=repository_cache.Cache(self.work/'cache');self.compiler=os.environ['CRS_IBCMD_TEST_EXE']
        self.state=dict(repository_id=self.data['repository_id'],root_id=root,repository_version=self.data['repository_version'],platform=self.data['platform'],objects=objects)
        self.image=cf_records.read_cf(source);self.cache.publish(self.image,self.state)
        self.initialize()

    def initialize(self):
        state,cf=self.cache.load_state();key=uuid.uuid4().hex;folder=self.cache.directory/'baselines'/key;xml=folder/'xml';folder.mkdir(parents=True)
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=self.compiler,base_cf=str(cf)))) as driver:
            report=driver.execute('cf','export',cf,xml,'--platform',state['platform'])
        # Model an unsupported exporter record over genuine native data. Its
        # UUID remains in root children/context/CF and must never be decoded.
        constant=next(row for row in report['export']['storage']['entries'] if any(path.startswith('Constants/') for path in row['outputs']))
        self.hidden=constant['logical_key'];paths=list(constant['outputs'])
        self.hidden_files={path:(xml/path).read_bytes() for path in paths}
        for path in paths:(xml/path).unlink()
        report['export']['files_written']-=len(paths);report['export']['storage']['supported']-=1;report['export']['storage']['opaque']+=1
        constant.update(disposition='opaque',outputs=[])
        report_file=folder/'input-report.json';partial.json_file(report_file,report)
        self.basis=baseline.run(dict(mode='adopt_partial',cache_directory=str(self.cache.directory),generation=state['generation'],snapshot_id=key,
                                    report_file=str(report_file),working_directory=str(self.work/('working-'+key))))
        self.coverage=partial.verify(folder,self.basis);self.working=Path(self.basis['working_directory'])
        self.ids={kind:next(oid for oid,row in self.coverage['objects'].items() if row['definition'] and row['definition']['kind']==kind)
                  for kind in ('Configuration','CommonForm','Catalog','Language')}

    def materialize(self,kind):
        oid=self.ids[kind];partial_workspace.materialize(dict(cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],object_ids=[oid]))
        return self.working/self.coverage['objects'][oid]['definition']['path']

    def prepare(self,*,minimal_cf=False,**request_updates):
        original=cf_records.read_records
        def bounded(path,names,**options):
            self.assertNotIn(self.hidden,set(names),'Unrepresented native body was read')
            return original(path,names,**options)
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Whole CF decoded')),\
             mock.patch.object(cf_records,'read_records',side_effect=bounded):
            output=self.work/('compiled-'+uuid.uuid4().hex)
            compiled=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
                                      executable=self.compiler,output_directory=str(output),minimal_cf=minimal_cf))
            request=dict(cache_directory=str(self.cache.directory),compilation_directory=str(output),review_sha256=compiled['review_sha256'],
                repository_id=self.data['repository_id'],repository='fixture',platform=self.data['platform'],repository_version=self.data['repository_version'],
                repository_version_after=self.data['repository_version'],context=self.data['context'],snapshots=self.data['snapshots'])
            request.update(request_updates)
            self.last_request=request
            return partial_preparation.prepare(request),compiled

    def test_existing_form_fragment_matches_complete_overlay_packet(self):
        definition=self.materialize('CommonForm')
        form=definition.with_suffix('')/'Ext/Form.xml'
        raw=form.read_text(encoding='utf-8-sig')
        self.assertIn('<AutoCommandBar',raw)
        form.write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar',1),encoding='utf-8')
        prepare=partial_preparation.prepare
        def fixed_versions(request):
            ids=(uuid.UUID(int=i,version=4) for i in range(1,100))
            with mock.patch.object(uuid,'uuid4',side_effect=ids):
                return prepare(request)
        with mock.patch.object(partial_preparation,'prepare',side_effect=fixed_versions):
            full,review=self.prepare()
            fragment,compact=self.prepare(minimal_cf=True)
        self.assertNotIn(self.hidden,compact['fragment_records'])
        self.assertEqual(set(compact['fragment_records']),set(cf_records.read_cf(compact['compiled_cf'])))
        for field in ('changed_records','source_objects','changed_files','diff_sha256'):
            self.assertEqual(review[field],compact[field])
        for field in ('data','changed_ids','verification','externals'):
            self.assertEqual(full[field],fragment[field])

    def test_form_attribute_ignored_by_overlay_is_verified_through_bootstrap(self):
        definition=self.materialize('CommonForm');form=definition.with_suffix('')/'Ext/Form.xml'
        raw=form.read_text(encoding='utf-8-sig')
        target='<Attributes><Attribute name="Reference" id="1"><Type><v8:Type>cfg:CatalogRef.CRSAPI_TestCatalog</v8:Type></Type></Attribute></Attributes>'
        self.assertIn('<Attributes/>',raw);form.write_text(raw.replace('<Attributes/>',target),encoding='utf-8')
        from test_repository_cache import snapshot
        _,rows,objects=repository_cache.inventory(self.data['context'])
        snapshots=dict(self.data['snapshots'])
        for oid in (self.ids['Catalog'],self.ids['Language']):
            if oid not in snapshots:
                streams={key:self.image[key] for key in rows[oid]['externals']}
                snapshots[oid]=snapshot(oid,objects[oid],self.image[oid],streams)
        for minimal in (False,True):
            with self.subTest(minimal_cf=minimal):
                dto,compiled=self.prepare(snapshots=snapshots,minimal_cf=minimal)
                self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-form')
                self.assertEqual(dto['changed_ids'],[self.ids['CommonForm']])
                self.assertEqual(dto['verification'][0]['relations'][self.ids['Catalog']],1)
                if minimal:
                    self.assertIn(self.ids['Catalog'],compiled['fragment_records'])
                    self.assertNotIn(self.hidden,compiled['fragment_records'])

    def test_root_reference_clear_preserves_unavailable_child_without_loading_it(self):
        root=self.materialize('Configuration');raw=root.read_text(encoding='utf-8-sig')
        import re
        target,count=re.subn(r'<DefaultLanguage>.*?</DefaultLanguage>','<DefaultLanguage/>',raw,count=1,flags=re.S)
        self.assertEqual(count,1);root.write_text(target,encoding='utf-8')
        dto,compiled=self.prepare()
        oid=self.ids['Configuration'];context=compiled['compilation_context']
        self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-metadata')
        self.assertEqual(compiled['changed_records'],[oid])
        self.assertNotIn(self.hidden,context['object_ids'])
        self.assertIn(oid,context['native_collections'])
        self.assertFalse(dto.get('committed',False))
        self.native_preserved=self.hidden_files

    def test_native_preservation_proof_is_recomputed_before_packet_preparation(self):
        root=self.materialize('Configuration');raw=root.read_text(encoding='utf-8-sig')
        import re
        root.write_text(re.sub(r'<DefaultLanguage>.*?</DefaultLanguage>','<DefaultLanguage/>',raw,count=1,flags=re.S),encoding='utf-8')
        _,compiled=self.prepare();review_path=Path(compiled['review_file']);review=json.loads(review_path.read_text(encoding='utf-8'))
        original=copy.deepcopy(review)
        for field in ('preserved_children','native_collections'):
            with self.subTest(field=field):
                changed=copy.deepcopy(original);changed['compilation_context'].pop(field)
                partial.json_file(review_path,changed)
                request=dict(self.last_request,review_sha256=repository_cache.digest(review_path.read_bytes()))
                with self.assertRaisesRegex(ValueError,'compilation context differs|collection proof differs'):
                    partial_preparation.prepare(request)

    def test_changed_source_between_compilation_and_binding_blocks_packet_publication(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
        form=self.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        raw=form.read_text(encoding='utf-8-sig')
        form.write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar',1),encoding='utf-8')
        output=self.work/'stale';output.mkdir()
        config=dict(cache_directory=str(self.cache.directory),platform=self.data['platform'],ibcmd=self.compiler,
                    python=sys.executable,url='tcp://127.0.0.1:1/fixture',repository='fixture')
        def read(request):
            with Path(self.basis['base_cf']).open('ab') as stream:
                stream.write(b'changed')
            return dict(repository_id=self.data['repository_id'],repository='fixture',platform=self.data['platform'],
                        repository_version=self.data['repository_version'],repository_version_after=self.data['repository_version'],
                        context=self.data['context'],snapshots=self.data['snapshots'])
        # A pinned NTFS file rejects the concurrent writer immediately.
        with self.assertRaises((PermissionError,ValueError)) as caught:
            agent_partial.prepare(dict(directory=str(self.working),output_directory=str(output)),config,self.basis,read)
        if isinstance(caught.exception,ValueError):
            self.assertIn('CF generation changed',str(caught.exception))
        else:
            self.assertEqual(Path(caught.exception.filename),Path(self.basis['base_cf']))
        self.assertFalse((output/'packet.bin').exists())
        self.assertFalse((output/'prepared.json').exists())

    def test_agent_preparation_requests_only_the_actual_compilation_context(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
        from crs_tools.changes import partial_form_files as forms
        root=self.materialize('Configuration');raw=root.read_text(encoding='utf-8-sig')
        import re
        root.write_text(re.sub(r'<DefaultLanguage>.*?</DefaultLanguage>','<DefaultLanguage/>',raw,count=1,flags=re.S),encoding='utf-8')
        output=self.work/'agent-prepared';output.mkdir()
        config=dict(cache_directory=str(self.cache.directory),platform=self.data['platform'],ibcmd=self.compiler,
                    python=sys.executable,url='tcp://127.0.0.1:1/fixture',repository='fixture')
        source=dict(repository_id=self.data['repository_id'],repository='fixture',platform=self.data['platform'],
            repository_version=self.data['repository_version'],repository_version_after=self.data['repository_version'],
            context=self.data['context'],snapshots=self.data['snapshots'])
        def read(request):
            self.assertEqual(request,dict(snapshot_ids=sorted([self.ids['Configuration'],self.ids['CommonForm']]),streams=[]))
            return dict(source,snapshots={key:source['snapshots'][key] for key in request['snapshot_ids']})
        reader=mock.Mock(side_effect=read)
        (self.cache.directory/repository_cache.cf_integrity.PROOF).unlink(missing_ok=True)
        with mock.patch.object(repository_cache.limits,'file_digest',wraps=repository_cache.limits.file_digest) as digest:
            basis=agent_partial.baseline(config)
            with mock.patch.object(forms.native_owner_paths, '_build_form_modules',wraps=forms.native_owner_paths._build_form_modules) as build:
                result=agent_partial.prepare(dict(directory=str(self.working),output_directory=str(output)),config,basis,reader)
                self.assertEqual(build.call_count,1)
            self.assertEqual(sum(Path(call.args[0])==Path(basis['base_cf']) for call in digest.call_args_list),1)
            baseline.read(self.cache.directory)
            self.assertEqual(sum(Path(call.args[0])==Path(basis['base_cf']) for call in digest.call_args_list),2)
        reader.assert_called_once()
        self.assertTrue(result['has_changes']);self.assertFalse(result['captured'] or result['committed'])
        artifact=commit_artifacts.artifact(output)
        self.assertEqual(artifact['packet']['changed_ids'],[self.ids['Configuration']])


class OpaqueRootDependencyTests(unittest.TestCase):
    def test_opaque_deletion_checks_a_retained_body_without_a_declared_edge(self):
        from test_repository_cache import CHILD,OTHER,ROOT,context,docs
        retained={ROOT:docs(ROOT,native.ZERO),CHILD:docs(CHILD,ROOT)}
        _,rows,objects=repository_cache.inventory(context(retained))
        state=dict(root_id=ROOT,objects=rows)
        raw={ROOT:b'{0}',CHILD:('{0,'+OTHER+'}').encode()}
        reader=lambda names:{name:raw[name] for name in names}
        with self.assertRaisesRegex(ValueError,'native content references deleted metadata'):
            partial_dependencies.check_inline_deletions(Path('base.cf'),dict(objects={},files={}),state,rows,objects,
                {},{},set(),{OTHER},Path('frozen'),read_source=reader,verify_all_bodies=True)

    def test_root_reference_delta_rejects_a_retired_identity_in_the_result(self):
        from crs_tools.changes.partial_resource_files import root_reference_delta
        from test_repository_cache import CHILD,OTHER,ROOT
        key=ROOT+'.8';proof={key:[CHILD]}
        self.assertEqual(root_reference_delta(proof,{key:({CHILD},{OTHER})},retired={CHILD}),
                         {key:dict(before=[CHILD],after=[OTHER])})
        with self.assertRaisesRegex(ValueError,'Retired metadata identity remains'):
            root_reference_delta(proof,{key:({CHILD},{CHILD,OTHER})},retired={CHILD})
        self.assertEqual(root_reference_delta(proof,{key:({CHILD,OTHER},{CHILD,OTHER})},retired=set()),
                         {key:dict(before=[],after=[])})

    def test_final_deletion_scan_indexes_cf_once_and_checks_late_batches(self):
        from test_repository_cache import OTHER,ROOT,context,docs

        children=[str(uuid.UUID(int=index+1)) for index in range(129)]
        retained={ROOT:docs(ROOT,native.ZERO),**{oid:docs(oid,ROOT) for oid in children}}
        _,rows,objects=repository_cache.inventory(context(retained))
        state=dict(root_id=ROOT,objects=rows)
        image={'root':native.text_bytes([[native.atom(2),native.atom(ROOT)]]),
               'version':b'{1}',**{oid:b'{0}' for oid in retained}}
        image[children[-1]]=('{0,'+OTHER+'}').encode()
        image['versions']=repository_cache.service_versions(image,rows)
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'source.cf'
            cf_records.write_cf(path,image)
            with mock.patch.object(cf_records,'open_cf_records',wraps=cf_records.open_cf_records) as opened:
                with self.assertRaisesRegex(ValueError,'native content references deleted metadata: '+children[-1]):
                    partial_dependencies.check_inline_deletions(path,dict(objects={},files={}),state,rows,objects,
                        {},{},set(),{OTHER},Path(temporary),verify_all_bodies=True)
                opened.assert_called_once_with(path,file_backed=True)

    def test_partial_deletion_checks_retained_cf_types_without_graph_edges(self):
        from test_repository_cache import CHILD,OTHER,ROOT,context,docs

        retained={ROOT:docs(ROOT,native.ZERO),CHILD:docs(CHILD,ROOT)}
        _,rows,objects=repository_cache.inventory(context(retained))
        state=dict(root_id=ROOT,objects=rows)
        text=('{"Pattern",{"S"},"'+OTHER+'",'+OTHER+'}').encode()
        typed=('{"Pattern",{"#","'+OTHER+'"}}').encode()
        image={'root':native.text_bytes([[native.atom(2),native.atom(ROOT)]]),
               'version':b'{1}',ROOT:text,CHILD:typed}
        image['versions']=repository_cache.service_versions(image,rows)
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'source.cf'
            cf_records.write_cf(path,image)

            def verify(after, current=rows):
                partial_dependencies.check_inline_deletions(path,dict(objects={},files={}),state,current,objects,
                    after,{},set(),{OTHER},Path(temporary),deleted_types={OTHER})

            with mock.patch.object(cf_records,'open_cf_records',wraps=cf_records.open_cf_records) as opened:
                with self.assertRaisesRegex(ValueError,'body type references deleted metadata: '+CHILD+' .*'+OTHER):
                    verify({})
                opened.assert_called_once_with(path,file_backed=True)
            verify({CHILD:text})
            with self.assertRaisesRegex(ValueError,'Retained deletion source changed.*'+CHILD):
                verify({},dict(rows,**{CHILD:dict(rows[CHILD],local='stale')}))

    def test_deletion_checks_new_structured_stream_from_final_bytes(self):
        from test_repository_cache import CHILD,ROOT,context,docs

        _,rows,objects=repository_cache.inventory(context({ROOT:docs(ROOT,native.ZERO)}))
        state=dict(root_id=ROOT,objects=rows)
        stream=ROOT+'.8'
        after={ROOT:b'{0}',stream:('{1,0,1,{0,{0,'+CHILD+'},20,{0,{0,{"B",1},0}}},0,0}').encode()}
        read=mock.Mock(side_effect=AssertionError('The final new stream is available in the result'))
        with self.assertRaisesRegex(ValueError,'native content references deleted metadata: '+ROOT):
            partial_dependencies.check_inline_deletions(None,dict(objects={},files={}),state,rows,objects,
                after,{}, {ROOT},{CHILD},Path('.'),read_source=read,final_streams={ROOT:{stream}})
        read.assert_not_called()

    def test_structural_root_resources_verify_only_requested_snapshot_streams(self):
        from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS
        from crs_tools.build.partial_structure_preparation import opaque_root_links
        from test_repository_cache import CHILD,OTHER,ROOT,OLD,docs,snapshot
        stream=OTHER+'.8';untouched=OTHER+'.9';root_body=b'{0}'
        descriptor=docs(ROOT,native.ZERO,streams={stream:OLD,untouched:OLD})
        descriptor[0][13]=[native.atom(1),native.atom(OTHER)]
        before={ROOT:root_body,stream:b'{1,0,0,0,0}'}
        after={ROOT:root_body,stream:('{1,0,1,{0,{0,'+CHILD+'},20,{0,{0,{"B",1},0}}},0,0}').encode()}
        frame=types.SimpleNamespace(metadata=descriptor[0])

        def bind(streams):
            saved=snapshot(ROOT,descriptor,root_body,streams)
            return opaque_root_links(ROOT,frame,saved,before,after,{stream},'8.5.1.1529')

        with mock.patch('crs_tools.metadata.native_configuration_reader.contained_objects',return_value={ROOT_FEATURE_CLASS:OTHER}):
            self.assertEqual(bind({stream:before[stream]}),{stream:(set(),{CHILD})})
            for streams in ({},{stream:after[stream]}):
                with self.subTest(streams=streams),self.assertRaisesRegex(ValueError,'matching current snapshot payloads'):
                    bind(streams)

    def test_new_root_resource_link_can_use_the_same_packet_creation(self):
        from test_repository_cache import CHILD,OTHER,ROOT,OLD,context,docs
        root=docs(ROOT,native.ZERO,streams={ROOT+'.8':OLD})
        _,rows,objects=repository_cache.inventory(context({ROOT:root,CHILD:docs(CHILD,ROOT)}))
        state=dict(objects=rows)
        projected={ROOT:objects[ROOT],OTHER:docs(OTHER,ROOT)}

        def final_links(target):
            return partial_dependencies.reconcile_opaque_resource_links({},state,objects,rows,ROOT,b'{0}',
                {ROOT+'.8':(set(),{target})},Path('base.cf'),Path('frozen'),projected=projected)

        relation,dependencies=final_links(OTHER)
        self.assertEqual(native.metadata_relations(relation),{OTHER:0})
        self.assertEqual(dependencies,{OTHER})
        with self.assertRaisesRegex(ValueError,'references a removed object'):
            final_links(CHILD)

    def test_deletion_checks_retained_feature_stream_without_root_xml(self):
        from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS
        from test_repository_cache import CHILD,OTHER,ROOT,OLD,context,docs
        stream=OTHER+'.8'
        descriptor=docs(ROOT,native.ZERO,streams={stream:OLD})
        descriptor[0][13]=[native.atom(1),native.atom(OTHER)]
        _,rows,objects=repository_cache.inventory(context({ROOT:descriptor}))
        coverage=dict(objects={ROOT:dict(definition=None)},files={})
        state=dict(root_id=ROOT,platform='8.5.1.1529',objects=rows)
        image={ROOT:b'{0}',stream:('{1,0,1,{0,{0,'+CHILD+'},20,{0,{0,{"B",1},0}}},0,0}').encode()}
        read=mock.Mock(side_effect=lambda names:{name:image[name] for name in names})

        def check():
            partial_dependencies.check_inline_deletions(
                Path('base.cf'),coverage,state,rows,objects,{}, {},set(),{CHILD},Path('frozen'),read_source=read)

        with mock.patch('crs_tools.metadata.native_configuration_reader.contained_objects',return_value={ROOT_FEATURE_CLASS:OTHER}):
            with self.assertRaisesRegex(ValueError,'Final partial native content references deleted metadata: '+ROOT):
                check()
            self.assertEqual(read.call_args_list,[mock.call({ROOT}),mock.call({stream})])
            image[stream]=b'{1,0,0,0,0}'
            check()

    def reconcile(self,streams,old,new,flag=0,stale=False,**readers):
        from test_repository_cache import CHILD,OTHER,ROOT,OLD,context,docs
        root=docs(ROOT,native.ZERO,streams=streams)
        root[0][14]=[native.atom(1),native.atom(CHILD),native.atom(flag)]
        root_id,rows,objects=repository_cache.inventory(context({
            ROOT:root,CHILD:docs(CHILD,ROOT),OTHER:docs(OTHER,ROOT)}))
        source=copy.deepcopy(rows)
        if stale:source[OTHER]['local']=str(uuid.uuid4())
        roots={ROOT+'.8':(old,new)}
        result,used=partial_dependencies.reconcile_opaque_resource_links({},dict(objects=source),objects,rows,root_id,
            b'{0}',roots,Path('base.cf'),Path('frozen'),**readers)
        return native.metadata_relations(result),used

    def test_addition_uses_current_context_and_preserves_strong_edges(self):
        from test_repository_cache import CHILD,OTHER,ROOT,OLD
        streams={ROOT+'.8':OLD}
        self.assertEqual(self.reconcile(streams,{CHILD},{OTHER},flag=1),({CHILD:1,OTHER:0},{OTHER}))
        with self.assertRaisesRegex(ValueError,'differs from current native context'):
            self.reconcile(streams,{CHILD},{OTHER},flag=1,stale=True)
        with self.assertRaisesRegex(ValueError,'Unknown configuration resource dependency'):
            self.reconcile(streams,{CHILD},{str(uuid.uuid4())},flag=1)

    def test_weak_edge_is_kept_if_a_companion_uses_it_and_blocked_if_unverifiable(self):
        from test_repository_cache import CHILD,ROOT,OLD
        companion=ROOT+'.f'
        streams={ROOT+'.8':OLD,companion:OLD,ROOT+'.unknown':OLD}
        raw=('{2,0,0,0,'+CHILD+',1,300,1000,0,0}').encode()
        reads=mock.Mock(return_value={companion:raw})
        with mock.patch.object(cf_records,'read_records',side_effect=AssertionError('Addressed read must not open a CF')):
            self.assertEqual(self.reconcile(streams,{CHILD},set(),read_source=reads),({CHILD:0},set()))
            reads.assert_called_once_with({companion})
        with mock.patch.object(cf_records,'read_records',return_value={companion:b'{2,0}'}):
            with self.assertRaisesRegex(ValueError,'Cannot verify removed configuration dependency through native stream'):
                self.reconcile(streams,{CHILD},set())

    def test_weak_edge_can_move_from_a_deleted_resource_to_an_edited_one(self):
        from test_repository_cache import CHILD,ROOT,OLD,context,docs

        deleted=ROOT+'.8';edited=ROOT+'.f'
        root=docs(ROOT,native.ZERO,streams={deleted:OLD,edited:OLD})
        root[0][14]=[native.atom(1),native.atom(CHILD),native.atom(0)]
        root_id,rows,objects=repository_cache.inventory(context({ROOT:root,CHILD:docs(CHILD,ROOT)}))
        read=mock.Mock(side_effect=AssertionError('The updated resource already proves the retained dependency'))
        relation,used=partial_dependencies.reconcile_opaque_resource_links({},dict(objects=rows),objects,rows,root_id,
            b'{0}',{deleted:({CHILD},set()),edited:(set(),{CHILD})},None,None,read_source=read)
        self.assertEqual(native.metadata_relations(relation),{CHILD:0})
        self.assertEqual(used,set())
        read.assert_not_called()


class NativeGraphClosureTests(unittest.TestCase):
    """Dependency adapter against saved native bodies, separate from overlay."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)

    def reconcile(self,source_records,target_records,left,right,oid,hidden=(),initial_relations=None,stale=()):
        a=native.atom;objects={};state={};entries={};files={};decls={};frames={}
        bindings=xml_namespaces.namespace_bindings((Path(__file__).parent/'fixtures/ibcmd_document/baseline/Configuration.xml').read_text(encoding='utf-8-sig'))
        namespaces=' '.join(('xmlns:'+key if key else 'xmlns')+'="'+value+'"' for key,value in bindings.items())
        def whole(text):return ('<MetaDataObject '+namespaces+'>'+text+'</MetaDataObject>').encode('utf-8')
        classes={key:bound_class_id(row,source_records) for key,row in source_records.items()}
        for key,record in source_records.items():
            groups={}
            for child,row in source_records.items():
                if row['parent_id']==key:groups.setdefault(classes[child],[]).append(child)
            features=compiled_graph.features(record);version=str(uuid.uuid4())
            m=[a(5),a(key),a(classes[key]),a(record['parent_id']),a(native.ZERO),a(1),a(1),a(version),a(version),a(record['name'],True),a(0),[a(0)],
                [a(len(groups))]+[[a(cls),a(len(children))]+[a(child) for child in children] for cls,children in groups.items()],
                [a(len(features))]+[a(value) for value in features],
                [a(sum(map(len,groups.values()))+(record['parent_id']!=native.ZERO))]
                +[a(child) for children in groups.values() for child in children]+([a(record['parent_id'])] if record['parent_id']!=native.ZERO else [])
                +[a(1) for _ in range(sum(map(len,groups.values()))+(record['parent_id']!=native.ZERO))],a('',True),a(0)]
            objects[key]=[m,[a(0)],[a(0)]]
            state[key]=dict(class_id=classes[key],parent_id=record['parent_id'],local=version,original=version,externals={})
            definition=None;outputs=[]
            if key not in hidden:
                path=record.get('path',key+'.xml');raw=whole(record['xml'])
                file=self.work/'basis/xml'/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(raw)
                files[path]=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[key])
                definition=dict(path=path,kind=record['kind'],name=record['name']);outputs=[path]
            entries[key]=dict(owner_id=key,outputs=outputs)
            decls[key]=dict(definition=definition,class_id=classes[key],parent_id=record['parent_id'])
        if initial_relations:
            relation=native.metadata_relations(objects[oid][0][14]);relation.update(initial_relations)
            objects[oid][0][14]=[a(len(relation))]+[a(value) for value in relation]+[a(flag) for flag in relation.values()]
        target=target_records[oid];name=decls[oid]['definition']['path'];raw=whole(target['xml'])
        directory=self.work/'compiled';path=directory/'submitted'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        submitted={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[oid])}
        root=next(key for key,row in source_records.items() if row['parent_id']==native.ZERO)
        for image in (left,right):
            image.update(root=('{2,'+root+'}').encode(),version=b'{1,0}')
            image['versions']=repository_cache.service_versions(image,state)
        source=self.work/'source.cf';cf_records.write_cf(source,left);cf_records.write_cf(directory/'compiled.cf',right)
        frames[oid]=types.SimpleNamespace(metadata=objects[oid][0])
        rows=copy.deepcopy(state)
        for key in stale:
            rows[key]['local']=str(uuid.uuid4());objects[key][0][8]=a(rows[key]['local'])
        original=cf_records.read_records
        def bounded(path,names,**options):
            self.assertFalse(set(hidden)&set(names),'Unavailable native body was decoded')
            return original(path,names,**options)
        with mock.patch.object(cf_records,'read_records',side_effect=bounded):
            result,deps=partial_dependencies.reconcile(dict(compilation_directory=str(directory)),
                dict(object_ids=[oid],platform='8.5.1.1529',submitted_files=submitted),dict(objects=decls,entries=entries,files=files),
                dict(objects=state,root_id=root),objects,rows,frames,{oid:{oid}},source,self.work/'basis')
        return native.metadata_relations(result[oid]),objects,deps

    def test_native_root_reference_removal_keeps_unknown_child_without_loading_it(self):
        encoded=json.loads((Path(__file__).parent/'fixtures/compiled_configuration_references.json').read_text())
        fixture=json.loads(zlib.decompress(base64.b64decode(encoded['zlib'])))
        stages=fixture['stages'];oid=fixture['object_id']
        inventories=[{row['id']:dict(row,node=ET.fromstring(row['xml'])) for row in stages[key]['records']} for key in ('before','after')]
        hidden=next(key for key,row in inventories[0].items() if row['parent_id']==oid and row['kind']!='Language')
        left={key:raw.encode() for key,raw in stages['before']['image'].items() if '.' not in key}
        right=dict(left);right[oid]=stages['after']['image'][oid].encode()
        result,objects,_=self.reconcile(*inventories,left,right,oid,{hidden})
        self.assertEqual(result,{key:1 for key,docs in objects.items() if native.val(docs[0][3])==oid})
        self.assertIn(hidden,result)

    def catalog_reference_case(self,old,new,*,stale=False):
        encoded=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text())
        saved=json.loads(zlib.decompress(base64.b64decode(encoded['zlib'])))
        source=saved['stages'][old];target=saved['stages'][new]
        metadata=native.Parser(saved['stages']['self-reference']['metadata']).documents()[0]
        oid=native.val(metadata[1]);parent=native.val(metadata[3]);q=export.Q
        def record(stage):
            node=ET.fromstring(stage['owner_xml'])[0]
            return dict(id=oid,kind='Catalog',parent_id=parent,name=node.findtext(q+'Properties/'+q+'Name'),node=node,xml=ET.tostring(node,encoding='unicode'))
        root=ET.Element(q+'Configuration',uuid=parent)
        inventories={parent:dict(id=parent,kind='Configuration',parent_id=native.ZERO,name='OpaqueRoot',node=root,xml=ET.tostring(root,encoding='unicode')),oid:record(source)}
        hidden={parent};left={parent:b'opaque unrepresented root',oid:source['owner'].encode()}
        groups=native_object_reader.stored_collections(native.Parser(source['owner']).documents(),'Catalog')
        for children in groups.values():
            for child in children:
                node=ET.Element(q+'Form',uuid=child)
                inventories[child]=dict(id=child,kind='Form',parent_id=oid,name='OpaqueForm',node=node,xml=ET.tostring(node,encoding='unicode'))
                left[child]=b'opaque unrepresented form';hidden.add(child)
        doc_path=Path(__file__).parent/'fixtures/ibcmd_document/baseline/Documents/CRSAPI_TestDocument.xml'
        raw=doc_path.read_text(encoding='utf-8-sig');node=ET.fromstring(raw)[0];doc=node.get('uuid')
        inventories[doc]=dict(id=doc,kind='Document',parent_id=parent,name=node.findtext(q+'Properties/'+q+'Name'),node=node,xml=ET.tostring(node,encoding='unicode'))
        native_fixture=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text(encoding='utf-8'))
        path=self.work/'native-source.cf';path.write_bytes(base64.b64decode(native_fixture['source_cf']))
        left[doc]=cf_records.read_records(path,{doc})[doc]
        other=dict(inventories);other[oid]=record(target);right=dict(left);right[oid]=target['owner'].encode()
        preserved=native.metadata_relations(metadata[14]);old_relation=dict(preserved)
        if old=='reference':old_relation[doc]=0
        result,objects,deps=self.reconcile(inventories,other,left,right,oid,hidden,old_relation,{doc} if stale else ())
        expected=dict(preserved,**{native.val(objects[oid][0][3]):1,**{child:1 for children in groups.values() for child in children}})
        if new=='reference':expected[doc]=0
        if new=='self-reference':self.assertEqual(result,native.metadata_relations(metadata[14]))
        return result,expected,deps,doc,oid

    def test_native_attribute_type_adds_and_removes_document_dependency(self):
        for old,new in [('before','reference'),('reference','before')]:
            with self.subTest(old=old,new=new),tempfile.TemporaryDirectory() as temporary:
                self.work=Path(temporary)
                result,expected,deps,doc,_=self.catalog_reference_case(old,new)
                self.assertEqual(result,expected);self.assertIn(doc,deps)

    def test_native_self_reference_does_not_create_a_self_edge(self):
        result,expected,_,_,oid=self.catalog_reference_case('before','self-reference')
        self.assertEqual(result,expected);self.assertNotIn(oid,result)

    def test_referenced_owner_version_must_match_the_cached_source(self):
        with self.assertRaisesRegex(ValueError,'Referenced object version differs'):
            self.catalog_reference_case('before','reference',stale=True)


if __name__=='__main__':unittest.main()
