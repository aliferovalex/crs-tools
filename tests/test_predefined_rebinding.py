"""Whole-file references to named predefined values follow changed item UUIDs."""
import json,os,unittest,uuid
from pathlib import Path
from unittest import mock
import test_object_graph_lifecycle as fixtures
import test_partial_resources as partial_fixture
from crs_tools.metadata import native_identity
from crs_tools.formats import native_metadata as native
from crs_tools.changes import object_bootstrap, object_resources
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_preparation
from crs_tools.workspace import repository_baseline
from crs_tools.formats import xml_namespaces
from crs_tools.changes import predefined_rebinding
from crs_tools.changes import packet_builder
from crs_tools.cache import repository_cache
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
        values=native_identity.atoms(native.Parser(body.decode('utf-8-sig')).documents())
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

    def test_addressed_replacement_reads_unsubmitted_consumer_declaration(self):
        provider,consumer,old,new=self.replace_value()
        declaration=self.graph.paths['CycleA']
        declaration.unlink()
        self.life.calls.clear()
        result=self.life.prepare()
        self.assert_default(result,consumer,old,new)
        packet=packet_objects(result)
        self.assertCountEqual(result['changed_ids'],(provider,consumer))
        self.assertEqual(set(packet[provider][2]),{provider+'.1c'})
        self.assertEqual(packet[consumer][2],{})
        name='Catalogs/CycleA.xml'
        self.assertEqual(result['target_files'][name],result['source_files'][name])
        self.assertFalse(declaration.exists())
        self.assertEqual(result['review']['retargeted_values']['bodies'][consumer],
                         ['Catalog.CycleB.'+self.graph.predefined_name])
        self.assertTrue(any(consumer in owners for owners,_ in self.life.calls))
        self.assertFalse(any(row['owner_id']==consumer for _,streams in self.life.calls for row in streams))

        resource=self.graph.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml'
        raw=resource.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        tree.remove(next(item for item in tree if item.get('id')==new))
        resource.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling predefined reference reached packet')):
            with self.assertRaisesRegex(ValueError,'references retired predefined values'):self.life.prepare()

        declaration.write_bytes(result['source_files'][name])
        self.graph.default_value('Catalog.CycleB.EmptyRef')
        cleared=self.life.prepare()
        self.assertCountEqual(cleared['changed_ids'],(provider,consumer))
        body=packet_objects(cleared)[consumer][1]
        self.assertNotIn(old,native_identity.atoms(native.Parser(body.decode('utf-8-sig')).documents()))

    def partial_working(self,owner,consumer,*,omit_consumer=False):
        self.case=partial_fixture.PartialResourceFamilyTests();self.case.life=self.life
        self.case.initialize(owner)
        for name in partial_baseline.scan(self.life.working):
            if name=='Configuration.xml':continue
            if omit_consumer and name=='Catalogs/CycleA.xml':continue
            target=self.case.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((self.life.working/name).read_bytes())
        name=self.case.coverage['objects'][consumer]['definition']['path']
        if not omit_consumer:(self.case.working/name).write_bytes((Path(self.case.basis['baseline_directory'])/name).read_bytes())

    def test_partial_replacement_infers_unmaterialized_consumer_declaration(self):
        from crs_tools.formats import cf_records

        provider,consumer,old,new=self.replace_value()
        self.partial_working(provider,consumer,omit_consumer=True)
        settings=dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                      executable=self.life.request['executable'])
        name='Catalogs/CycleA.xml'
        provider_stream=provider+'.1c'
        plan=repository_baseline.run(dict(settings,mode='plan_partial',object_ids=[provider]))
        self.assertCountEqual(plan['object_ids'],(provider,consumer))
        self.assertIn(consumer,plan['snapshot_ids'])
        self.assertNotIn(consumer,plan['external_snapshot_ids'])
        self.assertIn(dict(name=consumer,owner_id=consumer,path=name,option='--metadata-xml'),plan['routed_records'])
        compiled=repository_baseline.run(dict(settings,mode='compile_partial',object_ids=[provider],
            output_directory=str(self.life.case.work/'inferred-predefined-partial')))
        self.assertCountEqual(compiled['changed_records'],(provider_stream,consumer))
        self.assertFalse((self.case.working/name).exists())
        before,_=cf_records.record_fingerprints(self.case.cache.load_state()[1])
        after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(set(before),set(after))
        self.assertEqual({key for key,raw in before.items() if after[key]!=raw},{consumer,provider_stream,'versions'})
        review=Path(compiled['review_file'])
        self.assertEqual((review.parent/'submitted'/name).read_bytes(),
                         (Path(self.case.basis['baseline_directory'])/name).read_bytes())
        request=dict(cache_directory=settings['cache_directory'],compilation_directory=str(review.parent),
                     review_sha256=compiled['review_sha256'],repository_id=self.case.state['repository_id'],repository='fixture',
                     platform=self.case.state['platform'],repository_version=self.case.state['repository_version'],
                     repository_version_after=self.case.state['repository_version'],context=self.case.ctx,snapshots=self.case.snapshots)
        result=partial_preparation.prepare(request)
        self.assertCountEqual(result['changed_ids'],(provider,consumer))
        self.assert_default(result,consumer,old,new)

        saved=review.read_bytes()
        altered=json.loads(saved)
        altered.pop('predefined_body_retargets')
        review.write_text(json.dumps(altered),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'review differs'):
            partial_preparation.prepare(dict(request,review_sha256=repository_cache.digest(review.read_bytes())))
        review.write_bytes(saved)

        path=self.case.working/'Catalogs/CycleB/Ext/Predefined.xml'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        tree.remove(next(item for item in tree if item.get('id')==new))
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'references retired predefined values'):
            repository_baseline.run(dict(settings,mode='plan_partial'))

        self.graph.default_value('Catalog.CycleB.EmptyRef')
        (self.case.working/name).write_bytes(self.graph.paths['CycleA'].read_bytes())
        cleared=repository_baseline.run(dict(settings,mode='compile_partial',
            output_directory=str(self.life.case.work/'cleared-predefined-partial')))
        result=partial_preparation.prepare(dict(request,compilation_directory=str(Path(cleared['review_file']).parent),
                                               review_sha256=cleared['review_sha256']))
        self.assertCountEqual(result['changed_ids'],(provider,consumer))
        body=packet_objects(result)[consumer][1]
        self.assertNotIn(old,native_identity.atoms(native.Parser(body.decode('utf-8-sig')).documents()))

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

    def test_retired_subkonto_uses_its_native_provider_scope(self):
        from crs_tools.changes import extension_image

        fixture=Path(__file__).with_name('fixtures')/'cfe_account_predefined_851'/'with-items.cfe'
        provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        account='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        retired=dict(owner_id=provider,type_id='871bcd04-21a5-49bb-b202-e1a13cc136eb',
                     before='201f7092-93eb-45c8-b012-f9b29fa5f357',retired=True)
        values=dict(changes={'ChartOfCharacteristicTypes.Provider.First':retired})
        options=dict(created={account:'ChartOfAccounts'},platform='8.5.1.1529')
        with extension_image.open_records(fixture,extension_image.read(fixture)) as records:
            with self.assertRaisesRegex(ValueError,'references retired predefined values: '+account):
                predefined_rebinding.check_retained(values,{},records,**options)
            retired['owner_id']='ed17a769-7159-5234-b058-dc74cb3b5e28'
            predefined_rebinding.check_retained(values,{},records,**options)


if __name__=='__main__':unittest.main()
