"""Whole-file references to named predefined values follow changed item UUIDs."""
import json,os,unittest,uuid
from pathlib import Path
from unittest import mock
import test_object_graph_lifecycle as fixtures
import test_partial_resources as partial_fixture
import compiled_graph,native_metadata as native,object_bootstrap,object_resources,partial_baseline,partial_preparation,repository_baseline,xml_namespaces
import predefined_rebinding,packet_builder,repository_cache
from test_partial_structure_preparation import packet_objects


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PredefinedRebindingTests(unittest.TestCase):
    def setUp(self):
        self.graph=fixtures.ObjectGraphLifecycleTests();self.graph.setUp();self.addCleanup(self.graph.doCleanups)
        self.life=self.graph.life

    def replace_value(self):
        self.graph.predefined_cycle();self.life.promote_locally(self.life.prepare())
        return self.replace_current_value()

    def replace_current_value(self):
        owner=self.graph.created['CycleB'];consumer=self.graph.created['CycleA']
        primary=self.graph.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml'
        raw=primary.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q='{http://v8.1c.ru/8.3/xcf/predef}';new=str(uuid.uuid4())
        item=next(node for node in tree.iter(q+'Item') if node.get('id')==self.graph.predefined_id)
        item.set('id',new);primary.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return owner,consumer,self.graph.predefined_id,new

    def assert_default(self,result,consumer,old,new):
        body=packet_objects(result)[consumer][1]
        values=compiled_graph.atoms(native.Parser(body.decode('utf-8-sig')).documents())
        self.assertIn(new,values);self.assertNotIn(old,values)

    def test_changed_predefined_uuid_rebinds_an_unchanged_whole_default_value(self):
        owner,consumer,old,new=self.replace_value()
        view=object_bootstrap.Context(self.life.request,self.life.oid,None,None,self.life.case.work/'complete-predefined-source',self.life.model.fetch)
        view.declaration(owner);object_resources.read_source(view,owner,{owner+'.1c'});view.declaration(consumer)
        path=view.data['objects'][consumer]['definition']['path'];before=(view.frozen/path).read_bytes()
        self.graph.paths['CycleA'].write_bytes(before);self.life.case.sources['snapshots']=list(view.encoded.values())
        result=self.life.prepare();self.assert_default(result,consumer,old,new)
        self.assertEqual(result['target_files']['Catalogs/CycleA.xml'],before)
        ref='Catalog.CycleB.'+self.graph.predefined_name
        self.assertEqual(result['review']['retargeted_values']['bodies'][consumer],[ref])
        self.assertEqual(result['review']['retargeted_values']['changes'][ref]['after'],new)
        self.native_preserved={'Catalogs/CycleA.xml':before}

    def test_unsubmitted_consumer_cannot_retain_the_old_predefined_uuid(self):
        self.replace_value();self.graph.paths['CycleA'].unlink()
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling predefined reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values'):self.life.prepare()

    def partial_working(self,owner,consumer,*,omit_consumer=False):
        self.case=partial_fixture.PartialResourceFamilyTests();self.case.life=self.life
        self.case.initialize(owner)
        for name in partial_baseline.scan(self.life.working):
            if name=='Configuration.xml':continue
            if omit_consumer and name=='Catalogs/CycleA.xml':continue
            target=self.case.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((self.life.working/name).read_bytes())
        name=self.case.coverage['objects'][consumer]['definition']['path']
        if not omit_consumer:(self.case.working/name).write_bytes((Path(self.case.basis['baseline_directory'])/name).read_bytes())

    def test_partial_unsubmitted_consumer_cannot_retain_the_old_predefined_uuid(self):
        owner,consumer,_,_=self.replace_value();self.partial_working(owner,consumer,omit_consumer=True)
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling predefined reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values'):self.case.prepare(stored=True)

    def test_partial_changed_predefined_uuid_rebinds_the_unchanged_default_value(self):
        owner,consumer,old,new=self.replace_value();self.partial_working(owner,consumer)
        compiled=repository_baseline.run(dict(mode='compile_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
            executable=self.life.request['executable'],output_directory=str(self.life.case.work/'predefined-partial')))
        result=partial_preparation.prepare(dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],repository_id=self.case.state['repository_id'],repository='fixture',platform=self.case.state['platform'],
            repository_version=self.case.state['repository_version'],repository_version_after=self.case.state['repository_version'],context=self.case.ctx,snapshots=self.case.snapshots))
        self.assert_default(result,consumer,old,new)
        review=Path(compiled['review_file']);saved=review.read_bytes();altered=json.loads(saved);altered.pop('retargeted_values')
        review.write_text(json.dumps(altered),encoding='utf-8')
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(review.parent),review_sha256=repository_cache.digest(review.read_bytes()),
            repository_id=self.case.state['repository_id'],repository='fixture',platform=self.case.state['platform'],repository_version=self.case.state['repository_version'],
            repository_version_after=self.case.state['repository_version'],context=self.case.ctx,snapshots=self.case.snapshots)
        with self.assertRaisesRegex(ValueError,'predefined reference proof changed'):partial_preparation.prepare(request)
        review.write_bytes(saved)
        self.case.advance(result,compiled)


class ScopedValueReaderTests(unittest.TestCase):
    def value_changes(self,source,target):
        owner,typ=[str(uuid.uuid4()) for _ in range(2)]
        raw=('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable">'
            '<Catalog uuid="'+owner+'"><InternalInfo><xr:GeneratedType name="CatalogRef.A"><xr:TypeId>'+typ+'</xr:TypeId>'
            '</xr:GeneratedType></InternalInfo><Properties><Name>A</Name></Properties></Catalog></MetaDataObject>').encode()
        records=object_resources.xml_records({'Catalogs/A.xml':raw})
        target_xml=('<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef">'+''.join(
            '<Item id="'+value+'"><Name>'+name+'</Name></Item>' for name,value in target.items())+'</PredefinedData>').encode()
        with mock.patch.object(predefined_rebinding.native_predefined_reader,'read',return_value=source):
            return predefined_rebinding.changes(records,records,{owner+'.1c':{}},{'Catalogs/A/Ext/Predefined.xml':target_xml},lambda names:{owner+'.1c':b'source'})

    def test_renaming_a_value_without_changing_its_uuid_does_not_retire_it(self):
        value=str(uuid.uuid4())
        self.assertEqual(self.value_changes({'Before':value},{'After':value}),{})

    def test_swapping_named_values_rebinds_whole_inputs_without_retiring_live_ids(self):
        a,b=[str(uuid.uuid4()) for _ in range(2)]
        changes=self.value_changes({'First':a,'Second':b},{'First':b,'Second':a})
        self.assertEqual(changes['Catalog.A.First']['after'],b)
        self.assertEqual(changes['Catalog.A.Second']['after'],a)
        self.assertTrue(all(not row['retired'] for row in changes.values()))

    def test_native_matching_requires_both_type_and_value_and_unquoted_atoms(self):
        typ,other,value=[str(uuid.uuid4()) for _ in range(3)]
        values={'Catalog.A.Seed':dict(type_id=typ,before=value)}
        parse=lambda text:native.Parser(text).documents()
        self.assertEqual(predefined_rebinding.references(parse('{0,'+typ+','+value+'}'),values),['Catalog.A.Seed'])
        for text in ('{0,'+other+','+value+'}','{0,"'+typ+'",'+value+'}','{1,'+typ+','+value+'}','{0,'+value+'}'):
            self.assertEqual(predefined_rebinding.references(parse(text),values),[])

    def test_same_value_uuid_in_another_type_is_not_a_dangling_reference(self):
        typ,other,value,owner,consumer=[str(uuid.uuid4()) for _ in range(5)]
        values=dict(changes={'Catalog.A.Seed':dict(owner_id=owner,type_id=typ,before=value,retired=True)})
        docs=native.Parser('{0,0,0,0,0,0,0,0,0,0,0,0,0,0,{1,'+owner+',0}}').documents()
        row=dict(version=1);state=dict(objects={consumer:row})
        predefined_rebinding.check_retained(values,{consumer:docs},{consumer:('{0,'+other+','+value+'}').encode()},
            lambda _:self.fail('Unexpected source read'),rows={consumer:row},state=state)
        with self.assertRaisesRegex(ValueError,'references retired predefined values'):
            predefined_rebinding.check_retained(values,{consumer:docs},{consumer:('{0,'+typ+','+value+'}').encode()})


if __name__=='__main__':unittest.main()
