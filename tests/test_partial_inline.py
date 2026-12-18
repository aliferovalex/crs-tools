"""Inline structural changes reuse stock XML compilation and repository graph rules."""
import base64,copy,json,os,re,sys,unittest,uuid,zlib
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.metadata import compiled_graph
from crs_tools.repository import external_data
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.exports import configuration_export
from crs_tools.changes import partial_dependencies
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
import test_partial_form_modules as forms_fixture
from crs_tools.repository import metadata_context
from test_repository_cache import context,snapshot


def catalog_attribute(identity):
    q=configuration_export.Q
    data=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text())
    stage=json.loads(zlib.decompress(base64.b64decode(data['zlib'])))['stages']['before']
    node=ET.fromstring(stage['owner_xml']).find('.//'+q+'Attribute')
    node.set('uuid',identity)
    node.find(q+'Properties/'+q+'Name').text='InlineA'
    return node


def tabular_section(kind, owner_name):
    data=json.loads((Path(__file__).parent/'fixtures/native_tabular_standard.json').read_text(encoding='utf-8'))
    data=json.loads(zlib.decompress(base64.b64decode(data['zlib'])))
    row=next(row for row in data['cases'] if row['kind']==kind and row['phase']=='default')
    q='{http://v8.1c.ru/8.3/MDClasses}'
    root=ET.fromstring(row['xml']);source=root[0].findtext(q+'Properties/'+q+'Name')
    section=root.find('.//'+q+'TabularSection')
    identities={value:str(uuid.uuid4()) for value in (
        [node.get('uuid') for node in section.iter() if node.get('uuid')]
        +[node.text for node in section.iter() if node.tag in (compiled_graph.XR+'TypeId',compiled_graph.XR+'ValueId')])}
    for node in section.iter():
        if node.get('uuid'):
            node.set('uuid',identities[node.get('uuid')])
        if node.tag in (compiled_graph.XR+'TypeId',compiled_graph.XR+'ValueId'):
            node.text=identities[node.text]
        if node.tag==compiled_graph.XR+'GeneratedType':
            node.set('name',node.get('name').replace(source,owner_name))
    return section


def append_catalog_table(path):
    from crs_tools.formats import xml_namespaces

    q='{http://v8.1c.ru/8.3/MDClasses}'
    raw=path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(raw)
    name=tree[0].findtext(q+'Properties/'+q+'Name')
    section=tabular_section('Catalog',name)
    tree[0].find(q+'ChildObjects').append(section)
    path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
    return name,section.findtext(q+'Properties/'+q+'Name')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialInlineTests(unittest.TestCase):
    def setUp(self):
        self.model=forms_fixture.OptionalPartialFormModuleTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.case;self.path=self.case.materialize('Catalog')
        self.oid=self.case.ids['Catalog'];self.model.oid=self.oid;self.feature=str(uuid.uuid4())
        self.q='{http://v8.1c.ru/8.3/MDClasses}'
        node=ET.fromstring(self.path.read_bytes())[0]
        self.original_features=set(compiled_graph.features(dict(id=self.oid,node=node)))
        self.owner_name=node.findtext(self.q+'Properties/'+self.q+'Name')
        # The saved packet fixture captured only the original three changed
        # owners. A declaration-only compiler context also pins language/etc.
        for oid,docs in metadata_context.context_objects(self.case.data['context']).items():
            if oid not in self.case.data['snapshots']:
                self.case.data['snapshots'][oid]=snapshot(oid,docs,self.case.image[oid],{})

    def add_attribute(self,identity=None):
        self.insert(catalog_attribute(identity or self.feature))

    def insert(self,node):
        with mock.patch.dict(ET._namespace_map,{'http://v8.1c.ru/8.3/MDClasses':'','http://v8.1c.ru/8.1/data/core':'v8','http://v8.1c.ru/8.3/xcf/readable':'xr'}):
            snippet=ET.tostring(node,encoding='unicode')
        text=self.path.read_text(encoding='utf-8-sig');index=text.find('<ChildObjects>')
        if index>=0:
            index+=len('<ChildObjects>');text=text[:index]+snippet+text[index:]
        else:
            text,count=re.subn(r'<ChildObjects\s*/>',lambda m:'<ChildObjects>'+snippet+'</ChildObjects>',text,count=1)
            self.assertEqual(count,1)
        self.path.write_text(text,encoding='utf-8')

    def add_tabular(self):
        section=tabular_section('Catalog',self.owner_name)
        self.insert(section);return {node.get('uuid') for node in section.iter() if node.get('uuid')}

    def plan(self):return baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))

    def packet_features(self,dto):
        packet=base64.b64decode(dto['data']);envelope=native.inflate(packet[len(native.SERIALIZER):])
        graph,pos=native.read_record(envelope,0);storage,_=native.read_record(envelope,pos+4)
        values,manifest=external_data.records(storage)
        docs=native.Parser(values[native.val(manifest[3])].decode('utf-8-sig')).documents()
        graph=native.Parser(graph.decode('utf-8-sig')).documents()[0]
        result=[native.val(value) for value in docs[0][13][1:]]
        self.assertEqual(native.render(graph[1][1][1:]),native.render(docs[0][13]))
        return result

    def test_add_rename_delete_promote_and_reprepare_through_the_same_entry(self):
        definition=self.path.relative_to(self.case.working).as_posix()
        sparse={name for name,row in self.case.coverage['files'].items() if row['owner_ids']==[self.oid] and name!=definition}
        self.assertTrue(sparse)
        for name in sparse:
            (self.case.working/name).unlink(missing_ok=True)
        self.add_attribute();dto,compiled=self.case.prepare()
        self.assertEqual(set(self.packet_features(dto)),self.original_features|{self.feature});self.assertEqual(set(dto['verification'][0]['features']),self.original_features|{self.feature})
        self.assertEqual(compiled['inline_changes'][self.oid]['added'],[self.feature])
        result=self.model.advance(dto,compiled);self.assertTrue(result['updated']);self.assertFalse(self.plan()['has_changes'])
        self.path.write_text(self.path.read_text(encoding='utf-8').replace('>InlineA<','>InlineB<'),encoding='utf-8')
        dto,compiled=self.case.prepare();self.assertEqual(set(self.packet_features(dto)),self.original_features|{self.feature})
        self.assertEqual(compiled['inline_changes'][self.oid]['renamed'],[self.feature])
        self.model.advance(dto,compiled);self.assertFalse(self.plan()['has_changes'])
        text=self.path.read_text(encoding='utf-8');text,count=re.subn(r'<((?:\w+:)?Attribute)\b[^>]*uuid="'+self.feature+r'".*?</\1>', '',text,count=1,flags=re.S)
        self.assertEqual(count,1);self.path.write_text(text,encoding='utf-8')
        dto,compiled=self.case.prepare();self.assertEqual(set(self.packet_features(dto)),self.original_features)
        self.assertEqual(compiled['inline_changes'][self.oid]['removed'],[self.feature])
        self.model.advance(dto,compiled);self.assertFalse(self.plan()['has_changes'])
        self.assertFalse(any((self.case.working/name).exists() for name in sparse))

    def test_partial_cf_preserves_root_owner_when_adding_inline_attribute(self):
        objects=metadata_context.context_objects(self.case.data['context'])
        row=objects[self.oid]
        root=native.val(row[0][3])
        row[0][4]=native.atom(root)
        self.case.data['context']=context(objects)
        streams={native.val(key):self.case.image[native.val(key)] for key in row[0][11][1::2]}
        self.case.data['snapshots'][self.oid]=snapshot(self.oid,row,self.case.image[self.oid],streams)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)
        self.case.initialize()
        self.path=self.case.materialize('Catalog')

        self.add_attribute()
        dto,compiled=self.case.prepare()
        self.assertEqual(compiled['kind'],'partial-compilation')
        self.assertEqual(dto['changed_ids'],[self.oid])
        self.assertEqual(set(self.packet_features(dto)),self.original_features|{self.feature})
        self.assertEqual(dto['descriptions'][0]['owner_id'],root)
        self.assertEqual(dto['verification'][0]['owner_id'],root)
        self.assertEqual(dto['verification'][0]['parent_id'],root)

    def test_new_inline_uuid_collision_is_rejected(self):
        self.add_attribute(self.case.ids['CommonForm'])
        with self.assertRaisesRegex(ValueError,'collid|represent selected owner|Duplicate native asset owner'):self.case.prepare()

    def test_stored_owner_rename_requires_matching_whole_parent(self):
        self.add_attribute();text=self.path.read_text(encoding='utf-8')
        self.path.write_text(text.replace('<Name>'+self.owner_name+'</Name>','<Name>RenamedCatalog</Name>'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'whole partial parent|whole parent registration'):self.plan()

    def test_tabular_section_addition_and_deletion_use_compiled_generated_types(self):
        from crs_tools.changes import compiled_dependencies
        from crs_tools.formats import xml_namespaces

        added=self.add_tabular();dto,compiled=self.case.prepare()
        self.assertEqual(set(self.packet_features(dto)),self.original_features|added)
        self.assertEqual(set(compiled['inline_changes'][self.oid]['added']),added)
        self.model.advance(dto,compiled);self.assertFalse(self.plan()['has_changes'])

        raw=self.path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(self.q+'ChildObjects')
        section,=(node for node in children.findall(self.q+'TabularSection') if node.get('uuid') in added)
        types=compiled_dependencies.generated_owners(dict(id=self.oid,node=tree[0]))
        retired=set().union(*(types.get(oid,set()) for oid in added))
        self.assertTrue(retired)
        children.remove(section)
        self.path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(partial_dependencies,'check_inline_deletions',wraps=partial_dependencies.check_inline_deletions) as check:
            dto,compiled=self.case.prepare()
            self.assertEqual(check.call_args.kwargs['deleted_types'],retired)
        self.assertEqual(set(self.packet_features(dto)),self.original_features)
        self.assertEqual(set(compiled['inline_changes'][self.oid]['removed']),added)
        self.model.advance(dto,compiled);self.assertFalse(self.plan()['has_changes'])

    def test_feature_readback_must_match_even_when_native_body_is_correct(self):
        self.add_attribute();dto,compiled=self.case.prepare();proof=dto['verification'][0]
        docs=metadata_context.context_objects(self.case.data['context'])[self.oid]
        image=cf_records.read_records(compiled['compiled_cf'],{self.oid}|set(self.case.cache.load_state()[0]['objects'][self.oid]['externals']))
        streams={name:raw for name,raw in image.items() if name!=self.oid}
        def check():commit_artifacts.verify_contents(native.decode_storage(snapshot(self.oid,docs,image[self.oid],streams)),self.oid,proof)
        with self.assertRaisesRegex(ValueError,'differ'):check()
        docs[0][13]=[native.atom(len(proof['features']))]+[native.atom(value) for value in proof['features']];check()
        docs[0][13].append(native.atom(proof['features'][0]));docs[0][13][0]=native.atom(len(proof['features'])+1)
        with self.assertRaisesRegex(ValueError,'differ'):check()

    def test_common_agent_prepare_seals_feature_proof_and_representation_refresh(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
        self.add_attribute();output=self.case.work/'agent-prepared';output.mkdir()
        config=dict(cache_directory=str(self.case.cache.directory),platform=self.case.data['platform'],ibcmd=self.case.compiler,
                    python=sys.executable,url='tcp://127.0.0.1:1/fixture',repository='fixture')
        source=dict(repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
            repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],
            context=self.case.data['context'],snapshots=self.case.data['snapshots'])
        reader=mock.Mock(return_value=source)
        result=agent_partial.prepare(dict(directory=str(self.case.working),output_directory=str(output)),config,self.case.basis,reader)
        self.assertTrue(result['has_changes']);self.assertFalse(result['captured'] or result['committed'])
        self.assertEqual(reader.call_args.args[0],dict(snapshot_ids=sorted([self.oid,self.case.ids['Configuration'],self.case.ids['Language']]),streams=[]))
        artifact=commit_artifacts.artifact(output)
        self.assertTrue(artifact['baseline_update']['refresh_representations'])
        self.assertIn(self.feature,artifact['packet']['verification'][0]['features'])


class RetainedInlineReferenceTests(unittest.TestCase):
    def setUp(self):
        import test_compiled_deletion_dependencies as fixtures
        fixtures.CompiledDeletionDependenciesTests.setUpClass();fixture=fixtures.CompiledDeletionDependenciesTests()
        case,source,target,request,objects=fixture.setup_case();self.oid=fixture.fixture['form_id'];self.key=self.oid+'.0'
        self.docs=copy.deepcopy(objects[self.oid]);version=str(uuid.uuid4())
        self.docs[0][11]=[native.atom(1),native.atom(self.key,True),native.atom(version)]
        self.objects={self.oid:self.docs};self.data=dict(objects={self.oid:dict(definition=None)})
        row=dict(local=version,externals={self.key:version});self.state=dict(root_id=native.val(self.docs[0][3]),objects={self.oid:row});self.rows=copy.deepcopy(self.state['objects'])
        from crs_tools.changes import external_dependencies
        present=external_dependencies.stream_ids('CommonForm',source.image[self.oid],target.image[self.key])
        self.removed=set(source.facts(case['id']).generated)&present;self.assertTrue(self.removed)
        self.body=source.image[self.oid];self.before=source.image[self.key];self.target=target.image[self.key]

    def check(self,raw):
        image={self.oid:self.body,self.key:raw}
        partial_dependencies.check_inline_deletions(None,self.data,self.state,self.rows,self.objects,{}, {},{},self.removed,Path('.'),
            read_source=lambda names:{name:image[name] for name in names})

    def test_retained_native_form_reference_rejects_deletion_and_clearing_allows_it(self):
        with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.check(self.target)
        self.check(self.before)

    def test_changed_retained_form_requires_refresh_before_reading_old_native_data(self):
        self.rows[self.oid]['local']=str(uuid.uuid4())
        with mock.patch.object(cf_records,'open_cf_records',side_effect=AssertionError('Stale CF must not be read')):
            with self.assertRaisesRegex(ValueError,'refresh partial basis'):
                partial_dependencies.check_inline_deletions(Path('unused.cf'),self.data,self.state,self.rows,self.objects,{}, {},{},self.removed,Path('.'))


if __name__=='__main__':unittest.main()
