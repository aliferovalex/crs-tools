"""Addressed structural compilation from snapshots, never a complete CF."""
import base64,copy,json,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.build import object_commit
from crs_tools.changes import bootstrap_context, object_bootstrap
from crs_tools.exports import configuration_export
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits
from crs_tools.formats import xml_namespaces
from crs_tools.metadata import metadata_structure
from xml.etree import ElementTree as E
import test_object_commit as fixtures
import test_partial_inline
from test_repository_cache import snapshot,context
from crs_tools.exports import object_xml_changes
from crs_tools.changes import serialization_context as contexts
from test_partial_structure_preparation import packet_objects,source_docs


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.ObjectCommitTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.oid=next(key for key,row in self.model.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.model.set_source(self.oid);self.model.sources['context']=self.model.fixture['context']
        selected={self.oid};parent=native.val(self.model.objects[self.oid][0][3])
        while parent!=native.ZERO:selected.add(parent);parent=native.val(self.model.objects[parent][0][3])
        self.model.sources['snapshots']=[encoded for encoded in self.model.sources['snapshots'] if native.val(native.Parser(native.read_record(native.decode_storage(encoded),12)[0].decode('utf-8-sig')).documents()[0][1]) in selected]
        self.image=cf_records.read_cf(self.model.work/'source.cf');self.calls=[]
        self.name=next(name for name in self.model.original if name.endswith('.xml') and '/Ext/' not in name)
        self.path=self.model.directory/self.name
        self.inline=test_partial_inline.PartialInlineTests();self.inline.case=self.model
        self.inline.path=self.path;self.inline.q=configuration_export.Q;self.inline.feature=str(uuid.uuid4())
        self.inline.owner_name=self.model.sources['description']['name']
        def insert(node):
            text=self.path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
            tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
            children=tree[0].find(self.inline.q+'ChildObjects')
            if children is None:children=E.SubElement(tree[0],self.inline.q+'ChildObjects')
            children.append(node);order=[row['xml_name'] for row in metadata_structure.profile('Catalog')['collections']]
            children[:]=sorted(children,key=lambda child:order.index(child.tag.removeprefix(self.inline.q)))
            self.path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.inline.insert=insert

    def fetch(self,ids,streams):
        self.calls.append((ids,streams))
        return dict(repository_id=self.model.sources['repository_id'],repository=self.model.sources['repository'],
            platform=self.model.fixture['platform'],
            repository_version=self.model.sources['repository_version'],repository_version_after=self.model.sources['repository_version'],
            context=self.model.fixture['context'],snapshots={oid:snapshot(oid,self.model.objects[oid],self.image[oid],
                {row['name']:self.image[row['name']] for row in streams if row['owner_id']==oid}) for oid in ids})

    def prepare(self):
        result=object_commit.prepare(self.model.request,fetcher=self.fetch)
        if result['has_changes']:
            docs,body,streams=packet_objects(result)[self.oid];saved=source_docs(docs)
            actual={name:streams.get(name,self.image[name]) for name in contexts.external_versions(saved[0][11])}
            commit_artifacts.verify_contents(native.decode_storage(snapshot(self.oid,saved,body,actual)),self.oid,result['verification'][0])
        return result

    def set_repository_owner(self,owner):
        docs=self.model.objects[self.oid]
        docs[0][4]=native.atom(owner)
        self.model.fixture['context']=self.model.sources['context']=context(self.model.objects)
        self.model.sources['description']['owner_id']=owner
        streams={name:self.image[name] for name in contexts.external_versions(docs[0][11])}
        self.model.sources['snapshots'][:1]=[snapshot(self.oid,docs,self.image[self.oid],streams)]

    def promote_locally(self,result):
        docs,body,streams=packet_objects(result)[self.oid];saved=source_docs(docs)
        self.image[self.oid]=body;self.image.update(streams);self.model.objects[self.oid]=saved
        self.model.fixture['context']=context(self.model.objects)
        source=self.model.sources;source.update(context=self.model.fixture['context'],repository_version=str(uuid.uuid4()))
        m=saved[0];source['description'].update(version=int(native.val(m[5])))
        source['snapshots']=[encoded for encoded in source['snapshots'] if native.val(native.Parser(native.read_record(native.decode_storage(encoded),12)[0].decode('utf-8-sig')).documents()[0][1])!=self.oid]
        source['snapshots'].insert(0,snapshot(self.oid,saved,body,{name:self.image[name] for name in contexts.external_versions(m[11])}))
        self.model.request['expected_version']=source['description']['version']
        self.model.original=object_xml_changes.export(Path(self.model.request['executable']),self.model.fixture['platform'],source,self.oid,
            self.model.work/('promoted-'+uuid.uuid4().hex),verify_form_owner=True)
        for name,raw in self.model.original.items():
            path=self.model.directory/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        return saved

    def test_add_attribute_compiles_without_base_cf_and_builds_one_packet(self):
        self.inline.add_attribute()
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            result=self.prepare()
        self.assertEqual(result['changed_ids'],[self.oid]);self.assertFalse(result['new_ids'] or result['removed_ids'])
        self.assertIn(self.inline.feature,result['verification'][0]['features'])
        self.assertEqual(result['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertTrue(result['version_code_resolved'])
        self.assertFalse(result['review']['complete_cf_required']);self.assertTrue(self.calls)
        self.assertTrue(all(not streams for _,streams in self.calls),'No root external payloads should be requested')
        self.assertFalse(any(row['action']==1 for row in result['externals']))

    def test_complete_and_lazy_sources_share_the_same_bootstrap_and_packet_contents(self):
        self.inline.add_attribute()
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            complete=self.prepare();saved=self.model.sources['snapshots'];self.model.sources['snapshots']=[]
            try:lazy=self.prepare()
            finally:self.model.sources['snapshots']=saved
        self.assertEqual(complete['review']['compiler'],lazy['review']['compiler'])
        self.assertEqual(complete['changed_ids'],lazy['changed_ids'])
        self.assertEqual(complete['verification'],lazy['verification'])
        self.assertEqual(packet_objects(complete)[self.oid][1:],packet_objects(lazy)[self.oid][1:])

    def test_add_tabular_section_uses_generated_identities_from_whole_xml(self):
        ids=self.inline.add_tabular();result=self.prepare()
        self.assertTrue(ids<=set(result['verification'][0]['features']))
        self.assertEqual(result['changed_ids'],[self.oid])

    def test_missing_context_requests_explicit_coherent_graph(self):
        self.inline.add_attribute();self.model.sources.pop('context')
        with self.assertRaises(bootstrap_context.ContextRequired):self.prepare()

    def reading_context(self,fetcher):
        request=dict(self.model.request,sources=dict(self.model.sources,snapshots=[]))
        return object_bootstrap.Context(request,self.oid,None,None,self.model.work/('read-'+uuid.uuid4().hex),fetcher)

    def test_addressed_dependency_layers_batch_known_bodies_by_limit(self):
        reader=self.reading_context(self.fetch)
        targets=set(sorted(reader.objects.keys()-{self.oid,reader.root})[:3])
        self.assertEqual(len(targets),3)

        def plan(body,key,kind,platform,*,relations,include_extension):
            self.assertFalse(include_extension)
            self.assertEqual(relations,native.metadata_relations(reader.objects[key][0][14]))
            return dict(references=targets if key==self.oid else {self.oid})

        with resource_limits.scope(dict(read_context_bodies=2)),mock.patch.object(object_bootstrap.object_view_context,'plan',plan):
            reader.prerequisites(self.oid)
        self.assertEqual([len(ids) for ids,_ in self.calls],[1,2,2])
        self.assertTrue(all(not streams for _,streams in self.calls))
        self.assertEqual(reader.source_dependencies[self.oid],targets)
        expected=targets|{self.oid,reader.root}
        self.assertEqual(reader.read(iter(expected)),{oid:self.image[oid] for oid in expected})
        self.assertEqual(len(self.calls),3)

    def test_stream_batches_split_only_between_owners_and_reuse_loaded_inputs(self):
        reader=self.reading_context(self.fetch)
        grouped=[(oid,sorted(row['externals'])) for oid,row in reader.rows.items()
                 if row['externals'] and row['externals'].keys()<=self.image.keys()]
        selected=dict(sorted(grouped)[:3])
        self.assertGreaterEqual(len(selected),2)
        keys=set(selected)
        names=keys|{key for streams in selected.values() for key in streams}
        expected={key:self.image[key] for key in names}
        self.assertEqual(reader.read(names),expected)
        requests=[dict(owner_id=oid,name=name) for oid,streams in selected.items() for name in streams]
        self.assertEqual(self.calls,[(sorted(keys),requests)])
        self.assertEqual(reader.read(names),expected)
        self.assertEqual(len(self.calls),1)
        self.calls.clear()
        def limited(ids,streams):
            if len(ids)>1:raise object_bootstrap.SnapshotBatchLimit('Too many owners')
            return self.fetch(ids,streams)
        limited_reader=self.reading_context(limited)
        self.assertEqual(limited_reader.read(names),expected)
        self.assertEqual(limited_reader.encoded,reader.encoded)
        self.assertEqual(self.calls,[([oid],[item for item in requests if item['owner_id']==oid])
                                     for oid in sorted(keys)])
        self.calls.clear()
        def missing(ids,streams):
            return self.fetch(ids,[])
        with self.assertRaisesRegex(ValueError,'streams are incomplete'):
            self.reading_context(missing).read(names)
        self.assertEqual(len(self.calls),1)

    def test_addressed_body_batches_split_only_after_the_read_budget(self):
        targets=sorted(self.model.objects)[:4]
        attempts=[]
        def bounded(ids,streams):
            attempts.append(list(ids))
            if len(ids)>2:raise object_bootstrap.SnapshotBatchLimit('Fixture bridge response too large')
            return self.fetch(ids,streams)
        reader=self.reading_context(bounded)
        self.assertEqual(reader.read(targets),{oid:self.image[oid] for oid in targets})
        self.assertEqual(attempts,[targets,targets[:2],targets[2:]])
        more=sorted(self.model.objects.keys()-set(targets))[:3]
        self.assertEqual(len(more),3)
        self.assertEqual(reader.read(more),{oid:self.image[oid] for oid in more})
        self.assertEqual(attempts[3:],[more[:2],more[2:]])

        def stale(ids,streams):
            return dict(self.fetch(ids,streams),repository_version_after=str(uuid.uuid4()))
        reader=self.reading_context(stale)
        self.calls.clear()
        with self.assertRaisesRegex(ValueError,'Repository changed'):
            reader.read(targets)
        self.assertEqual(self.calls,[(targets,[])])

        def swapped(ids,streams):
            result=self.fetch(ids,streams)
            result['snapshots'][ids[0]]=result['snapshots'][ids[1]]
            return result
        self.calls.clear()
        with self.assertRaisesRegex(ValueError,'snapshot body belongs to another object'):
            self.reading_context(swapped).read(targets)
        self.assertEqual(self.calls,[(targets,[])])

    def test_deletion_body_scan_uses_pinned_batches_without_retaining_snapshots(self):
        targets=sorted(self.model.objects)[:5]
        attempts=[]
        def bounded(ids,streams):
            attempts.append((list(ids),streams))
            if len(ids)>2:raise object_bootstrap.SnapshotBatchLimit('Fixture bridge response too large')
            return self.fetch(ids,streams)

        reader=self.reading_context(bounded)
        reader.read(targets[:1])
        self.assertEqual(dict(reader.iter_bodies(targets)),{key:self.image[key] for key in targets})
        self.assertEqual(attempts,[(targets[:1],[]),(targets[1:],[]),(targets[1:3],[]),(targets[3:],[])])
        self.assertEqual(set(reader.image),set(reader.frames))
        self.assertEqual(set(reader.frames),set(reader.encoded))
        self.assertEqual(set(reader.encoded),set(targets[:1]))
        self.assertEqual(reader.native_bytes,len(self.image[targets[0]]))

        def stale(ids,streams):
            return dict(self.fetch(ids,streams),repository_version_after=str(uuid.uuid4()))

        reader=self.reading_context(stale)
        with self.assertRaisesRegex(ValueError,'Repository changed'):
            dict(reader.iter_bodies(targets))
        self.assertFalse(reader.image or reader.frames or reader.encoded)

    def test_concurrent_context_read_is_rejected(self):
        self.inline.add_attribute()
        def stale(ids,streams):return dict(self.fetch(ids,streams),repository_version=str(uuid.uuid4()))
        with self.assertRaisesRegex(ValueError,'Repository changed'):
            object_commit.prepare(self.model.request,fetcher=stale)

    def test_add_rename_delete_attribute_and_reprepare_without_a_cache(self):
        self.inline.add_attribute();created=self.prepare();saved=self.promote_locally(created)
        text=self.path.read_text(encoding='utf-8-sig').replace('InlineA','RenamedInline')
        self.path.write_text(text,encoding='utf-8');renamed=self.prepare()
        self.assertIn(self.inline.feature,renamed['verification'][0]['features']);self.promote_locally(renamed)
        text=self.path.read_text(encoding='utf-8-sig');root,scopes=xml_namespaces.parse(text)
        children=root[0].find(self.inline.q+'ChildObjects');children[:]=[node for node in children if node.get('uuid')!=self.inline.feature]
        self.path.write_text(xml_namespaces.render(root,text,scopes),encoding='utf-8')
        removed=self.prepare();self.assertNotIn(self.inline.feature,removed['verification'][0]['features'])
        self.promote_locally(removed);self.assertFalse(self.prepare()['has_changes'])

    def test_agent_entry_fetches_graph_then_only_needed_bodies_and_seals_packet(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object
        self.inline.add_attribute();initial=dict(self.model.sources);initial.pop('context');calls=[]
        output=self.model.work/'agent-prepared';output.mkdir()
        def read(params):
            calls.append(params)
            if 'snapshot_ids' not in params:return initial
            return self.fetch(params['snapshot_ids'],params['streams'])
        params=dict(object_id=self.oid,expected_version=self.model.request['expected_version'],directory=str(self.model.directory),output_directory=str(output))
        config=dict(platform=self.model.fixture['platform'],ibcmd=self.model.request['executable'],url='tcp://127.0.0.1:1/fixture')
        result=agent_object.prepare(params,config,read,lambda _:initial)
        self.assertTrue(result['addressed'] and result['has_changes']);self.assertTrue((output/'prepared.json').is_file())
        self.assertTrue(any(row.get('snapshot_ids')==[] for row in calls));self.assertTrue(all(not row.get('streams') for row in calls))

    def test_new_reference_attribute_uses_preserved_generated_type_identity(self):
        self.check_reference_attribute()

    def test_root_owned_attribute_add_change_reference_and_delete(self):
        metadata=self.model.objects[self.oid][0]
        root=native.val(metadata[3])
        self.set_repository_owner(root)
        result=self.check_reference_attribute()
        self.assertEqual(result['changed_ids'],[self.oid])
        self.assertEqual(result['source_descriptions'][0]['owner_id'],root)
        self.assertEqual(result['descriptions'][0]['owner_id'],root)
        self.assertEqual(result['verification'][0]['parent_id'],root)
        self.assertEqual(result['verification'][0]['owner_id'],root)
        self.assertTrue(all(not streams for _,streams in self.calls))
        self.promote_locally(result)

        text=self.path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        children=tree[0].find(self.inline.q+'ChildObjects')
        children[:]=[node for node in children if node.get('uuid')!=self.inline.feature]
        self.path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        removed=self.prepare()
        self.assertNotIn(self.inline.feature,removed['verification'][0]['features'])
        self.assertEqual(removed['verification'][0]['owner_id'],root)
        self.assertEqual(removed['changed_ids'],[self.oid])

    def test_structural_update_rejects_unknown_repository_owner(self):
        self.set_repository_owner(str(uuid.uuid4()))
        self.inline.add_attribute()
        with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
            self.prepare()

    def check_reference_attribute(self):
        self.inline.add_attribute()
        text=self.path.read_text(encoding='utf-8-sig');root,scopes=xml_namespaces.parse(text)
        attribute=next(node for node in root.iter(self.inline.q+'Attribute') if node.get('uuid')==self.inline.feature)
        types=attribute.find(self.inline.q+'Properties/'+self.inline.q+'Type');types[:]=[]
        E.SubElement(types,'{http://v8.1c.ru/8.1/data/core}Type').text='cfg:CatalogRef.'+self.inline.owner_name
        fill=attribute.find(self.inline.q+'Properties/'+self.inline.q+'FillValue');fill.clear()
        fill.set('{http://www.w3.org/2001/XMLSchema-instance}nil','true')
        root.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        self.path.write_text(xml_namespaces.render(root,text,scopes),encoding='utf-8')
        result=self.prepare();self.assertIn(self.inline.feature,result['verification'][0]['features'])
        self.assertNotIn(self.oid,result['verification'][0]['relations'])
        self.promote_locally(result)
        document=next(key for key,row in self.model.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Document'))
        text=self.path.read_text(encoding='utf-8-sig');root,scopes=xml_namespaces.parse(text)
        attribute=next(node for node in root.iter(self.inline.q+'Attribute') if node.get('uuid')==self.inline.feature)
        field=attribute.find(self.inline.q+'Properties/'+self.inline.q+'Type/{http://v8.1c.ru/8.1/data/core}Type')
        field.text=field.text.partition(':')[0]+':DocumentRef.'+native.val(self.model.objects[document][0][9])
        self.path.write_text(xml_namespaces.render(root,text,scopes),encoding='utf-8');result=self.prepare()
        self.assertEqual(result['verification'][0]['relations'][document],0)
        self.assertIn(document,result['review']['compilation_context']['body_ids'])
        return result


if __name__=='__main__':unittest.main()
