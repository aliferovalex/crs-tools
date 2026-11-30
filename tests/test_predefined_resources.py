"""Whole managed forms retain named predefined references across item replacement."""
import base64,json,os,re,unittest,uuid,zlib
from pathlib import Path
from xml.etree import ElementTree as E
from unittest import mock

import test_predefined_rebinding as fixtures
import compiled_graph,metadata_identifiers,metadata_structure,native_metadata as native
import native_form_reader,object_bootstrap,object_resources,packet_builder,xml_namespaces,predefined_rebinding
import configuration_commit,ibcmd_backend,repository_baseline,repository_cache
from test_partial_structure_preparation import packet_objects

@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PredefinedResourceTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.PredefinedRebindingTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.graph=self.base.graph;self.life=self.base.life

    def form_source(self,*,parameter_array=False):
        self.graph.predefined_cycle();self.form_files()
        if parameter_array:
            value=self.graph.predefined_id
            reference='Catalog.CycleB.'+self.graph.predefined_name
            template=(
                '<ChoiceParameters><app:item name="Filter.Values">'
                '<app:value xsi:type="FormChoiceListDesTimeValue"><Presentation/>'
                '<Value xsi:type="v8:FixedArray">'
                '<v8:Value xsi:type="FormChoiceListDesTimeValue"><Presentation/>'
                '<Value xsi:type="xr:DesignTimeRef">'+reference+'</Value></v8:Value>'
                '<v8:Value xsi:type="FormChoiceListDesTimeValue"><Presentation/>'
                '<Value xsi:type="xs:string">'+value+'</Value></v8:Value>'
                '</Value></app:value></app:item></ChoiceParameters>'
            )
            layout=self.layout.read_text(encoding='utf-8-sig')
            layout,count=re.subn(r'<ChoiceList>.*?</ChoiceList>',template,layout,flags=re.S)
            self.assertEqual(count,1)
            self.layout.write_text(layout,encoding='utf-8')
        self.life.promote_locally(self.life.prepare())

    def form_files(self):
        life=self.life;q=life.model.inline.q
        common=next(key for key,docs in life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm'))
        source=life.case.work/('target-'+common)/'CommonForms/CRSAPI_StartPage.xml'
        raw=source.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        self.form_id=str(uuid.uuid4());tree[0].tag=q+'Form';tree[0].set('uuid',self.form_id)
        props=tree[0].find(q+'Properties');props.find(q+'Name').text='PredefinedForm'
        for node in list(props):
            if node.tag.removeprefix(q) in ('UseStandardCommands','ExtendedPresentation','Explanation'):props.remove(node)
        definition=self.graph.paths['CycleA'].with_suffix('')/'Forms/PredefinedForm.xml';definition.parent.mkdir(parents=True)
        definition.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.layout=definition.with_suffix('')/'Ext/Form.xml';self.layout.parent.mkdir(parents=True)
        layout=json.loads((Path(__file__).parent/'fixtures/predefined_form_choice.json').read_text(encoding='utf-8'))['form_xml']
        self.layout.write_text(layout,encoding='utf-8')
        owner=self.graph.paths['CycleA'];raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects');E.SubElement(children,q+'Form').text='PredefinedForm'
        order=[row['xml_name'] for row in metadata_structure.profile('Catalog')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_unchanged_form_choice_rebinds_to_the_new_predefined_uuid(self):
        self.form_source();owner,consumer,old,new=self.base.replace_current_value()
        view=object_bootstrap.Context(self.life.request,self.life.oid,None,None,self.life.case.work/'form-predefined-source',self.life.model.fetch)
        view.declaration(owner);object_resources.read_source(view,owner,{owner+'.1c'})
        view.declaration(self.form_id);object_resources.read_source(view,self.form_id,{self.form_id+'.0'})
        path=view.data['objects'][self.form_id]['definition']['path'][:-4]+'/Ext/Form.xml';before=(view.frozen/path).read_bytes()
        self.layout.write_bytes(before);self.life.case.sources['snapshots']=list(view.encoded.values())
        result=self.life.prepare();stream=packet_objects(result)[self.form_id][2][self.form_id+'.0']
        atoms=compiled_graph.atoms(native_form_reader.bundle(stream));self.assertIn(new,atoms);self.assertNotIn(old,atoms)
        self.assertEqual(result['target_files'][path],before);self.native_preserved={path:before}

    def test_complete_xml_rebuilds_unchanged_form_and_default_after_predefined_identity_changes(self):
        self.form_source()
        owner,consumer=(self.graph.created[label] for label in ('CycleB','CycleA'))
        source=self.life.case.sources
        platform=self.life.request['platform']
        executable=self.life.request['executable']
        root,rows,_=repository_cache.inventory(source['context'])
        image=dict(self.life.model.image)
        image['versions']=repository_cache.service_versions(image,rows)
        cache=repository_cache.Cache(self.life.case.work/'complete-values-cache')
        state=dict(repository_id=source['repository_id'],repository_version=source['repository_version'],
                   platform=platform,root_id=root,objects=rows)
        saved=cache.publish(image,state)
        target=self.life.case.work/'complete-values-working'
        basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(cache.directory),
            generation=saved['generation'],executable=executable,working_directory=str(target)))
        path=target/'Catalogs/CycleB/Ext/Predefined.xml';raw=path.read_bytes()
        values=predefined_rebinding.xml_values(raw)
        old=self.graph.predefined_id
        alternate=next(value for _,value in values.values() if value!=old)
        stream=self.form_id+'.0'

        def request_for(label):
            request=dict(context=source['context'],repository_id=state['repository_id'],repository='fixture',
                platform=platform,repository_version=state['repository_version'],repository_version_after=state['repository_version'],
                directory=str(target),baseline_directory=basis['baseline_directory'],
                compiler=dict(backend='ibcmd',executable=executable,base_cf=saved['base_cf']))
            plan,_=configuration_commit.prepare(request)
            self.assertEqual([row['object_id'] for row in plan['operations']],[owner])
            storage=cache.source(dict(request,snapshot_ids=[],storage_output=str(target.parent/(label+'.bin'))))
            return dict(request,target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'],
                        storage_file=storage['storage_file'],cached_version_source=True)

        for replacement,swapped in ((str(uuid.uuid4()),False),(alternate,True)):
            with self.subTest(swapped=swapped):
                edited=raw.replace(replacement.encode(),b'__replacement__') if swapped else raw
                path.write_bytes(edited.replace(old.encode(),replacement.encode()).replace(b'__replacement__',old.encode()))
                request=request_for(replacement)
                with ibcmd_backend.Compiler(request) as compiler:
                    sent=packet_objects(configuration_commit.compile_configuration(request,compiler))
                    self.assertEqual(set(sent),{owner,consumer,self.form_id})
                    self.assertEqual(set(sent[owner][2]),{owner+'.1c'})
                    self.assertEqual(set(sent[self.form_id][2]),{stream})
                    self.assertIn(replacement.encode(),sent[consumer][1])
                    self.assertNotIn(old.encode(),sent[consumer][1])
                    self.assertIn(replacement.encode(),sent[self.form_id][2][stream])
                    self.assertNotIn(old.encode(),sent[self.form_id][2][stream])
                    self.assertEqual({name for name in image.keys()|compiler.after.keys()
                        if image.get(name)!=compiler.after.get(name)}-repository_cache.SERVICE,{owner+'.1c',consumer,stream})
        path.unlink()
        request=request_for('removed-values')
        with ibcmd_backend.Compiler(request) as compiler, \
             mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values|unknown predefined item'):
                configuration_commit.compile_configuration(request,compiler)

    def omit_form(self,directory):
        prefix='Catalogs/CycleA/Forms/PredefinedForm'
        for name in (prefix+'.xml',prefix+'/Ext/Form.xml'):
            path=Path(directory)/name
            if path.is_file():path.unlink()

    def assert_stream(self,result,old,new):
        stream=packet_objects(result)[self.form_id][2][self.form_id+'.0']
        atoms=compiled_graph.atoms(native_form_reader.bundle(stream));self.assertIn(new,atoms);self.assertNotIn(old,atoms)
        self.assertEqual(result['review']['retargeted_values']['streams'][self.form_id+'.0'],['Catalog.CycleB.'+self.graph.predefined_name])

    def test_unsubmitted_form_choice_cannot_keep_a_retired_predefined_value(self):
        self.form_source();self.base.replace_current_value();self.omit_form(self.life.working)
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Unsubmitted form reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values: '+self.form_id):self.life.prepare()

    def test_partial_unchanged_form_choice_rebinds_and_promotes(self):
        self.form_source();owner,consumer,old,new=self.base.replace_current_value()
        self.base.partial_working(owner,consumer);self.case=self.base.case
        path=self.layout.relative_to(self.life.working).as_posix();before=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
        (self.case.working/path).write_bytes(before)
        result,compiled=self.case.prepare(stored=True);self.assert_stream(result,old,new)
        self.assertEqual((Path(compiled['review_file']).parent/'submitted'/path).read_bytes(),before)
        self.case.advance(result,compiled);self.native_preserved={path:before}

    def test_partial_unsubmitted_form_choice_cannot_keep_a_retired_predefined_value(self):
        self.form_source();owner,consumer,_,_=self.base.replace_current_value()
        self.base.partial_working(owner,consumer);self.case=self.base.case;self.omit_form(self.case.working)
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Unsubmitted form reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values: '+self.form_id):self.case.prepare(stored=True)

    def test_partial_choice_parameter_array_rebinds_reference_and_preserves_uuid_literal(self):
        self.form_source(parameter_array=True)
        owner,consumer,old,new=self.base.replace_current_value()
        self.base.partial_working(owner,consumer);self.case=self.base.case
        name=self.layout.relative_to(self.life.working).as_posix()
        original=(Path(self.case.basis['baseline_directory'])/name).read_bytes()
        (self.case.working/name).write_bytes(original)
        result,compiled=self.case.prepare(stored=True)

        stream=self.form_id+'.0'
        candidate=packet_objects(result)[self.form_id][2][stream]
        tree=E.parse(self.graph.paths['CycleB'])
        type_id=next(item.findtext(compiled_graph.XR+'TypeId') for item in tree.iter(compiled_graph.XR+'GeneratedType')
                     if item.get('name')=='CatalogRef.CycleB')
        values={'old':dict(type_id=type_id,before=old),'new':dict(type_id=type_id,before=new)}
        self.assertEqual(predefined_rebinding.form_references(candidate,values),['new'])
        self.assertIn(('"'+old+'"').encode(),candidate)
        self.assertEqual((Path(compiled['review_file']).parent/'submitted'/name).read_bytes(),original)
        self.case.advance(result,compiled)

    def test_unsubmitted_choice_parameter_array_cannot_keep_a_retired_reference(self):
        self.form_source(parameter_array=True)
        owner,consumer,_,_=self.base.replace_current_value()
        self.base.partial_working(owner,consumer);self.case=self.base.case
        self.omit_form(self.case.working)
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Retired array member reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values: '+self.form_id):
                self.case.prepare(stored=True)


class NativeFormValueReaderTests(unittest.TestCase):
    def setUp(self):
        self.fixture=json.loads((Path(__file__).parent/'fixtures/predefined_form_choice.json').read_text(encoding='utf-8'))
        self.image={key:zlib.decompress(base64.b64decode(raw)) for key,raw in self.fixture['streams'].items()}
        self.key=self.fixture['form_id']+'.0'
        self.values={self.fixture['reference']:dict(owner_id=self.fixture['owner_id'],type_id=self.fixture['type_id'],before=self.fixture['value_id'],after=str(uuid.uuid4()),retired=True)}

    def test_native_platform_form_choice_is_a_typed_pair(self):
        self.assertEqual(predefined_rebinding.form_references(self.image[self.key],self.values),[self.fixture['reference']])
        self.assertEqual(predefined_rebinding.references(native_form_reader.bundle(self.image[self.key]),self.values),[])

    def test_other_reference_type_with_the_same_value_uuid_is_not_retired(self):
        self.values[self.fixture['reference']]['type_id']=str(uuid.uuid4())
        self.assertEqual(predefined_rebinding.form_references(self.image[self.key],self.values),[])

    def test_reference_like_bsl_text_is_not_a_native_form_value(self):
        typ=self.fixture['type_id'];value=self.fixture['value_id']
        text=native.text_bytes([[native.atom(4),[native.atom(59)],native.atom('{0,'+typ+','+value+'}',True)]])
        self.assertEqual(predefined_rebinding.form_references(text,self.values),[])

    def test_literal_flag_does_not_become_a_design_time_reference(self):
        tag=metadata_identifiers.value_type_id('FormChoiceValue');typ=self.fixture['type_id'];value=self.fixture['value_id']
        raw=('{4,{59,{"#",'+tag+',{0,1,{"S","'+value+'"},'+typ+','+value+',{1,0}}}},""}').encode()
        self.assertEqual(predefined_rebinding.form_references(raw,self.values),[])

    def test_known_choice_value_layouts_and_unknown_revisions(self):
        tag=metadata_identifiers.value_type_id('FormChoiceValue');typ=self.fixture['type_id'];value=self.fixture['value_id']
        for row in ('{0,0,{"U"},'+typ+','+value+',{1,0}}','{1,0,{"U"},'+typ+','+value+',{1,0},{0}}'):
            raw=('{4,{59,{"#",'+tag+','+row+'}},""}').encode()
            self.assertEqual(predefined_rebinding.form_references(raw,self.values),[self.fixture['reference']])
        with self.assertRaisesRegex(ValueError,'Unsupported native form choice value'):
            predefined_rebinding.form_references(('{4,{59,{"#",'+tag+',{2,0}}},""}').encode(),self.values)


if __name__=='__main__':unittest.main()
