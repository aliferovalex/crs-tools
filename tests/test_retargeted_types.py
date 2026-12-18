"""Same readable type names must bind to replacement native type identities."""
import json,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import compiled_graph
from crs_tools.formats import cf_records
from crs_tools.changes import object_bootstrap
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
import test_template_resources as fixtures
import test_partial_resources as partial_fixture
from test_partial_structure_preparation import packet_objects


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ReplacedTypeTests(unittest.TestCase):
    def setUp(self):
        self.template=fixtures.TemplateResourceTests();self.template.setUp();self.addCleanup(self.template.doCleanups)
        self.life=self.template.life;self.resource=self.template.resource

    def catalog(self):
        catalog,_=self.life.add_catalog();self.life.promote_locally(self.life.prepare());return catalog

    def replacement(self,catalog):
        life=self.life;view=object_bootstrap.Context(life.request,life.oid,None,None,
            life.case.work/('replacement-source-'+uuid.uuid4().hex),life.model.fetch)
        view.declaration(catalog);definition=view.data['objects'][catalog]['definition'];source=(view.frozen/definition['path']).read_bytes()
        node,_=xml_namespaces.parse(source.decode('utf-8-sig'));record=dict(id=catalog,**definition,node=node[0])
        generated=compiled_graph.generated(record);raw=source.decode('utf-8-sig')
        identities={item.get('uuid') for item in node[0].iter() if item.get('uuid')}|set(generated)
        new=str(uuid.uuid4());replacements={value:(new if value==catalog else str(uuid.uuid4())) for value in identities}
        for old,value in replacements.items():raw=raw.replace(old,value)
        files={name:(life.working/name).read_bytes() for name in partial_baseline.scan(life.working)}
        life.root_source()
        for name,value in files.items():
            if name=='Configuration.xml':continue
            path=life.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(value)
        path=life.working/definition['path'];path.parent.mkdir(parents=True,exist_ok=True);path.write_text(raw,encoding='utf-8')
        return new,set(generated),files

    def prepare(self,catalog,owner,stream,generated,files):
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=self.life.prepare()
        new=result['new_ids'][0];self.assertEqual(result['removed_ids'],[catalog])
        self.assertTrue(set(result['review']['retargeted_streams'][stream])&generated)
        proof=next(row for row in result['verification'] if row['id']==owner)
        self.assertIn(new,proof['relations']);self.assertNotIn(catalog,proof['relations'])
        self.assertIn(stream,packet_objects(result)[owner][2])
        for name,value in files.items():self.assertEqual(result['target_files'][name],value)
        return result

    def test_same_named_catalog_rebinds_an_unchanged_whole_dcs_type(self):
        catalog=self.catalog();owner,_=self.template.source('DataCompositionSchema',fixtures.schema_xml(parameter_type='CatalogRef.AddressedCatalog'))
        new,generated,files=self.replacement(catalog);result=self.prepare(catalog,owner,owner+'.0',generated,files)
        self.assertEqual(result['new_ids'],[new])

    def test_same_named_catalog_rebinds_an_unchanged_whole_form_type(self):
        catalog=self.catalog();self.resource.select(catalog)
        _,layout=self.life.existing_form_reference();owner=self.life.oid
        new,generated,files=self.replacement(catalog);result=self.prepare(catalog,owner,owner+'.0',generated,files)
        self.assertEqual(result['new_ids'],[new])

    def partial_working(self,*,omit=None):
        self.case=partial_fixture.PartialResourceFamilyTests();self.case.life=self.life;self.case.resource=self.resource
        self.case.initialize(self.life.oid)
        for name in partial_baseline.scan(self.life.working):
            if omit and name.endswith(omit):continue
            path=self.case.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((self.life.working/name).read_bytes())

    def partial(self,catalog,owner,new,generated):
        self.partial_working()
        result,compiled=self.case.prepare(stored=True)
        self.assertEqual(result['new_ids'],[new]);self.assertEqual(result['removed_ids'],[catalog])
        stream=owner+'.0';self.assertTrue(set(compiled['retargeted_streams'][stream])&generated)
        self.assertIn(stream,compiled['changed_records']);self.assertIn(stream,packet_objects(result)[owner][2])
        proof=next(row for row in result['verification'] if row['id']==owner)
        self.assertIn(new,proof['relations']);self.assertNotIn(catalog,proof['relations'])
        self.case.advance(result,compiled)

    def test_partial_same_named_catalog_rebinds_the_whole_dcs_and_promotes(self):
        catalog=self.catalog();owner,_=self.template.source('DataCompositionSchema',fixtures.schema_xml(parameter_type='CatalogRef.AddressedCatalog'))
        new,generated,_=self.replacement(catalog);self.partial(catalog,owner,new,generated)

    def test_partial_same_named_catalog_rebinds_the_whole_form_and_promotes(self):
        catalog=self.catalog();self.resource.select(catalog);self.life.existing_form_reference();owner=self.life.oid
        new,generated,_=self.replacement(catalog);self.partial(catalog,owner,new,generated)

    def test_partial_agent_requests_the_newly_selected_dcs_source_stream(self):
        catalog=self.catalog();owner,_=self.template.source('DataCompositionSchema',fixtures.schema_xml(parameter_type='CatalogRef.AddressedCatalog'))
        new,generated,_=self.replacement(catalog);self.partial_working()
        result,reads,artifact=self.case.agent_prepare()
        self.assertIn(owner,reads['snapshot_ids']);self.assertIn(dict(owner_id=owner,name=owner+'.0'),reads['streams'])
        self.assertEqual(artifact['packet']['new_ids'],[new]);self.assertEqual(artifact['packet']['removed_ids'],[catalog])
        self.assertTrue(set(result['plan']['retargeted_streams'][owner+'.0'])&generated)

    def test_partial_replacement_does_not_retarget_an_unsubmitted_dcs(self):
        from crs_tools.changes import packet_builder
        catalog=self.catalog();self.template.source('DataCompositionSchema',fixtures.schema_xml(parameter_type='CatalogRef.AddressedCatalog'))
        self.replacement(catalog);self.partial_working(omit='/Ext/Template.xml')
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Unsubmitted reference reached a packet')):
            with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.case.prepare(stored=True)

    def subsystem_source(self):
        from xml.etree import ElementTree as E
        catalog=self.catalog();owner,path=self.resource.add_object('Subsystem','TypeSubsystem',[
            ('IncludeHelpInContents','false'),('IncludeInCommandInterface','true'),('UseOneCommand','false'),
            ('Explanation',None),('Picture',None),('Content',None)])
        tree=E.fromstring(path.read_bytes());q=self.life.model.inline.q
        item=E.SubElement(tree[0].find(q+'Properties/'+q+'Content'),compiled_graph.XR+'Item',
            {'{http://www.w3.org/2001/XMLSchema-instance}type':'xr:MDObjectRef'})
        item.text='Catalog.AddressedCatalog';tree.set('xmlns:xr',compiled_graph.XR[1:-1])
        path.write_text(E.tostring(tree,encoding='unicode'),encoding='utf-8')
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(owner,set())
        return catalog,owner

    def test_replacement_rebinds_an_unchanged_whole_subsystem_declaration(self):
        catalog,owner=self.subsystem_source();new,_,files=self.replacement(catalog)
        result=self.life.prepare();self.assertEqual(result['new_ids'],[new]);self.assertEqual(result['removed_ids'],[catalog])
        proof=next(row for row in result['verification'] if row['id']==owner)
        self.assertIn(new,proof['relations']);self.assertNotIn(catalog,proof['relations'])
        self.assertEqual(result['review']['retargeted_bodies'][owner],[catalog])
        for name,value in files.items():self.assertEqual(result['target_files'][name],value)

    def test_partial_replacement_rebinds_the_unchanged_whole_subsystem(self):
        catalog,owner=self.subsystem_source();new,_,_=self.replacement(catalog);self.partial_working()
        name=self.case.coverage['objects'][owner]['definition']['path']
        original=Path(self.case.basis['baseline_directory'])/name
        (self.case.working/name).write_bytes(original.read_bytes())
        result,compiled=self.case.prepare(stored=True)
        self.assertIn(owner,result['changed_ids']);self.assertIn(owner,compiled['changed_records'])
        proof=next(row for row in result['verification'] if row['id']==owner)
        self.assertIn(new,proof['relations']);self.assertNotIn(catalog,proof['relations'])
        self.assertEqual(compiled['retargeted_bodies'][owner],[catalog])
        review=Path(compiled['review_file']);saved=review.read_bytes();altered=json.loads(saved);altered.pop('retargeted_bodies')
        partial_baseline.json_file(review,altered)
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(review.parent),
            review_sha256=repository_cache.digest(review.read_bytes()),repository_id=self.case.state['repository_id'],repository='fixture',
            platform=self.case.state['platform'],repository_version=self.case.state['repository_version'],
            repository_version_after=self.case.state['repository_version'],context=self.case.ctx,snapshots=self.case.snapshots)
        try:
            with self.assertRaisesRegex(ValueError,'metadata reference proof changed'):partial_preparation.prepare(request)
        finally:review.write_bytes(saved)
        self.case.advance(result,compiled)

    def test_partial_replacement_retargets_subsystem_from_frozen_basis(self):
        catalog,owner=self.subsystem_source();new,_,_=self.replacement(catalog)
        self.partial_working(omit='/TypeSubsystem.xml')
        name=self.case.coverage['objects'][owner]['definition']['path']
        self.assertTrue((Path(self.case.basis['baseline_directory'])/name).is_file())
        self.assertFalse((self.case.working/name).exists())
        result,compiled=self.case.prepare(stored=True)
        self.assertIn(owner,result['changed_ids']);self.assertIn(owner,compiled['changed_records'])
        self.assertEqual(compiled['retargeted_bodies'][owner],[catalog])
        proof=next(row for row in result['verification'] if row['id']==owner)
        self.assertIn(new,proof['relations']);self.assertNotIn(catalog,proof['relations'])
        self.case.advance(result,compiled)
        self.assertFalse((self.case.working/name).exists())


if __name__=='__main__':unittest.main()
