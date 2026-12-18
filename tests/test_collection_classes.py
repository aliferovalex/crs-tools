"""A changed child class does not compile unrelated native collections."""
import copy,json,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.metadata import native_collections
from crs_tools.formats import native_metadata as native
from crs_tools.changes import object_bootstrap
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
import test_object_lifecycle as addressed_fixture
import test_partial_dependencies as partial_fixture
import test_partial_structure_compilation as compiler_fixture
from test_partial_structure_preparation import packet_objects
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedClassTests(unittest.TestCase):
    def setUp(self):
        self.life=addressed_fixture.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)
        self.hidden=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==ids.class_id('Constant'))

    def prepare(self,*,allow_watchers=False):
        fetch=self.life.model.fetch;declaration=object_bootstrap.Context.declaration
        def bounded(keys,streams):
            if not allow_watchers:self.assertNotIn(self.hidden,keys,'Unchanged constant body was requested')
            return fetch(keys,streams)
        def needed(context,key):
            self.assertNotEqual(key,self.hidden,'Unchanged constant XML was requested')
            return declaration(context,key)
        with mock.patch.object(self.life.model,'fetch',side_effect=bounded),\
             mock.patch.object(object_bootstrap.Context,'declaration',needed),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=self.life.prepare()
        context=result['review']['compilation_context'];oid=self.life.oid
        self.assertNotIn(self.hidden,context['object_ids'])
        if not allow_watchers:self.assertNotIn(self.hidden,context['body_ids'])
        classes=context['preserved_classes'][oid]
        self.assertIn(ids.class_id('Constant'),classes);self.assertNotIn(ids.class_id('Catalog'),classes)
        children={key:native.val(row[0][2]) for key,row in self.life.case.objects.items() if native.val(row[0][3])==oid}
        body=packet_objects(result)[oid][1]
        proof=native_collections.verify(self.life.model.image[oid],body,oid,'Configuration',self.life.request['platform'],children,classes=classes)
        self.assertEqual(proof,context['native_collections'][oid])
        return result

    def test_create_catalog_without_reading_constant_body_or_declaration(self):
        new,_=self.life.add_catalog();result=self.prepare()
        self.assertEqual(result['new_ids'],[new]);self.assertEqual(result['changed_ids'],[self.life.oid])

    def test_delete_catalog_preserves_an_unrelated_constant_class(self):
        new,path=self.life.add_catalog();self.life.promote_locally(self.prepare())
        root=self.life.working/'Configuration.xml';raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q;children=tree[0].find(q+'ChildObjects')
        removed=[node for node in children if node.tag==q+'Catalog' and node.text=='AddressedCatalog'];self.assertEqual(len(removed),1)
        children.remove(removed[0]);root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        path.unlink();result=self.prepare(allow_watchers=True)
        self.assertEqual(result['removed_ids'],[new]);self.assertNotIn(self.hidden,result['changed_ids'])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialClassTests(unittest.TestCase):
    def setUp(self):
        self.case=partial_fixture.NativePartialDependencyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.fixture=compiler_fixture.PartialStoredCompilationTests();self.fixture.case=self.case
        self.fixture.root=self.case.materialize('Configuration')

    def prepare(self):
        read=cf_records.read_records
        def bounded(path,names,**kwargs):
            self.assertNotIn(self.case.hidden,set(names),'Unrepresented native body decoded')
            return read(path,names,**kwargs)
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')),\
             mock.patch.object(cf_records,'read_records',side_effect=bounded):
            compiled=self.fixture.compile();context=compiled['compilation_context']
            required=set(context['object_ids'])-set(compiled['new_ids'])|set(compiled['removed_ids'])
            objects=metadata_context.context_objects(self.case.data['context'])
            request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
                review_sha256=compiled['review_sha256'],repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
                repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],context=self.case.data['context'],
                snapshots={oid:snapshot(oid,objects[oid],self.case.image[oid],{}) for oid in required})
            self.request=request;result=partial_preparation.prepare(request)
        self.assertNotIn(self.case.hidden,context['object_ids'])
        self.assertIsNone(self.case.coverage['objects'][self.case.hidden]['definition'])
        before,_=cf_records.record_fingerprints(self.case.cache.load_state()[1]);after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(before[self.case.hidden],after[self.case.hidden])
        self.native_preserved=self.case.hidden_files
        return result,compiled

    def test_create_catalog_with_an_unavailable_constant_xml(self):
        new,_=self.fixture.clone('Catalog','ClassScopedCatalog');result,compiled=self.prepare()
        self.assertEqual(result['new_ids'],[new]);oid=self.case.ids['Configuration']
        classes=compiled['compilation_context']['preserved_classes'][oid]
        self.assertIn(ids.class_id('Constant'),classes);self.assertNotIn(ids.class_id('Catalog'),classes)

    def test_class_policy_and_native_proof_cannot_be_removed_from_rehashed_review(self):
        self.fixture.clone('Catalog','ClassScopedCatalog');_,compiled=self.prepare()
        path=Path(compiled['review_file']);original=json.loads(path.read_text(encoding='utf-8'))
        for field in ('preserved_classes','native_collections'):
            with self.subTest(field=field):
                review=copy.deepcopy(original);review['compilation_context'].pop(field)
                partial_baseline.json_file(path,review)
                request=dict(self.request,review_sha256=repository_cache.digest(path.read_bytes()))
                with self.assertRaisesRegex(ValueError,'compilation context changed|preservation proof changed'):
                    partial_preparation.prepare(request)


class RawWatcherTests(unittest.TestCase):
    def test_body_only_watcher_still_rejects_a_deleted_uuid_without_requesting_xml(self):
        from crs_tools.changes import partial_dependencies
        fixture=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text(encoding='utf-8'))
        objects=metadata_context.context_objects(fixture['context'])
        oid=next(key for key,docs in objects.items() if native.val(docs[0][2])==ids.class_id('Constant'))
        root=next(key for key,docs in objects.items() if native.val(docs[0][3])==native.ZERO)
        deleted=str(uuid.uuid4());row=dict(local=native.val(objects[oid][0][8]),externals={})
        state=dict(root_id=root,objects={oid:row});data=dict(files={},objects={oid:dict(class_id=ids.class_id('Constant'),parent_id=root,
            definition=dict(kind='Constant',name='Opaque',path='Constants/Opaque.xml'))})
        body=native.text_bytes([[native.atom(3),[native.atom(1),native.atom(0),native.atom(oid)],native.atom(native.val(objects[oid][0][9]),True),native.atom(deleted)]])
        reader=mock.Mock(return_value={oid:body});declaration=mock.Mock(side_effect=AssertionError('XML must not be fetched'))
        with self.assertRaisesRegex(ValueError,'native content references deleted'):
            partial_dependencies.check_inline_deletions(None,data,state,{oid:row},{oid:objects[oid]}, {}, {},{oid},{deleted},Path('.'),
                read_source=reader,ensure_declaration=declaration)
        reader.assert_called_once_with({oid});declaration.assert_not_called()
        reader.return_value={oid:body.replace(oid.encode(),str(uuid.uuid4()).encode())}
        with self.assertRaisesRegex(ValueError,'common identity'):
            partial_dependencies.check_inline_deletions(None,data,state,{oid:row},{oid:objects[oid]}, {}, {},{oid},{deleted},Path('.'),
                read_source=reader,ensure_declaration=declaration)


if __name__=='__main__':unittest.main()
