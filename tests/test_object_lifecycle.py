"""Stored creation/deletion from addressed native snapshots and whole owners."""
import base64,copy,json,os,re,sys,unittest,uuid
from unittest import mock
import subprocess
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.build import addressed_content, addressed_selection
from crs_tools.build import object_commit, object_lifecycle
from crs_tools.exports import partial_baseline as partial
from crs_tools.metadata import metadata_structure
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
import test_object_bootstrap as fixtures
from crs_tools.changes import object_resources
from test_partial_structure_preparation import packet_objects,source_docs
from test_repository_cache import context,snapshot


def record_compiler_changes(commands):
    execute = ibcmd_backend.Compiler.execute

    def run(driver, *args):
        # Scoped source reads and inverse verification also invoke the compiler.
        if args[:2] != ('cf', 'export'):
            commands.append(args[:2])
        return execute(driver, *args)

    return mock.patch.object(ibcmd_backend.Compiler, 'execute', run)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.ObjectBootstrapTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.model;self.oid=self.model.oid;self.working=self.case.directory
        # Only whole parent metadata is submitted. Its old BSL and other
        # streams stay in the repository and must not be fetched implicitly.
        for name in partial.scan(self.working):
            if name!=self.model.name:(self.working/name).unlink()
        self.case.sources['snapshots']=[];self.request=self.case.request;self.calls=self.model.calls

    def add_form(self,name='AddressedForm',*,owner=None):
        source_id=next(key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        source=self.case.work/('target-'+source_id)/'CommonForms/CRSAPI_StartPage.xml'
        text=source.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);q=self.model.inline.q
        oid=str(uuid.uuid4());tree[0].tag=q+'Form';tree[0].set('uuid',oid);props=tree[0].find(q+'Properties')
        props.find(q+'Name').text=name
        for node in list(props):
            if node.tag.removeprefix(q) in ('UseStandardCommands','ExtendedPresentation','Explanation'):props.remove(node)
        owner=owner if owner is not None else self.working/self.model.name
        target=owner.with_suffix('')/'Forms'/(name+'.xml');target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        form=target.with_suffix('')/'Ext/Form.xml';form.parent.mkdir(parents=True)
        form.write_bytes(source.with_suffix('').joinpath('Ext/Form.xml').read_bytes())
        raw=owner.read_text(encoding='utf-8-sig');root,scope=xml_namespaces.parse(raw)
        children=root[0].find(q+'ChildObjects')
        if children is None:children=E.SubElement(root[0],q+'ChildObjects')
        E.SubElement(children,q+'Form').text=name
        owner_kind=root[0].tag.removeprefix(q)
        order=[row['xml_name'] for row in metadata_structure.profile(owner_kind)['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        owner.write_text(xml_namespaces.render(root,raw,scope),encoding='utf-8')
        return oid,target

    def prepare(self):return object_commit.prepare(self.request,fetcher=self.model.fetch)

    def test_root_owned_catalog_accepts_new_stored_child(self):
        from crs_tools.repository import metadata_context

        catalog=self.oid;root=native.val(self.case.objects[catalog][0][3])
        self.model.set_repository_owner(root)
        form,path=self.add_form()
        dto=self.prepare();sent=packet_objects(dto)
        self.assertEqual(dto['new_ids'],[form]);self.assertEqual(dto['changed_ids'],[catalog])
        self.assertEqual(set(sent),{catalog,form})
        owner=sent[catalog][0][0];created=sent[form][0][0]
        self.assertEqual(native.val(owner[4]),root)
        self.assertIn(form,dict(metadata_context.children(owner)))
        self.assertEqual(native.metadata_relations(owner[14])[form],1)
        self.assertEqual(native.val(created[3]),catalog)
        self.assertIn(form+'.0',sent[form][2])
        self.promote_locally(dto)
        retained=self.case.objects[form][0]
        retained[4]=native.atom(root);retained[10]=native.atom(100)
        self.case.fixture['context']=self.case.sources['context']=context(self.case.objects)
        for file in [path,*path.with_suffix('').rglob('*')]:
            if file.is_file():file.unlink()
        self.calls.clear()
        appended,_=self.add_form('SecondAddressedForm')
        dto=self.prepare()
        self.assertEqual(set(packet_objects(dto)),{catalog,appended})
        self.assertEqual(dto['review']['position_ids'],[])
        self.assertEqual(next(row['pos'] for row in dto['requested'] if row['id']==form),100)
        self.assertFalse(any(row['owner_id']==form for _,streams in self.calls for row in streams))

        parent=self.working/self.model.name
        raw=parent.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q=self.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        first,second=children.findall(q+'Form')
        children.remove(second);children.insert(list(children).index(first),second)
        parent.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Relocating metadata with a bound repository owner'):
            self.prepare()

    def test_reorders_root_owned_forms_without_touching_streams(self):
        from crs_tools.repository import metadata_context
        from crs_tools.changes import object_bootstrap
        from crs_tools.exports import object_xml_changes
        from crs_tools.changes import serialization_context

        first,a=self.add_form();second,b=self.add_form('SecondAddressedForm')
        self.promote_locally(self.prepare())
        catalog=self.oid;root=native.val(self.case.objects[catalog][0][3])
        for oid in (catalog,first,second):
            self.case.objects[oid][0][4]=native.atom(root)
        related=next(key for key,docs in self.case.objects.items()
            if native.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        owner=self.case.objects[catalog][0]
        original_links=native.metadata_relations(owner[14]);original_links[related]=1
        owner[14]=[native.atom(len(original_links)),*[native.atom(key) for key in original_links],
            *[native.atom(flag) for flag in original_links.values()]]
        self.case.fixture['context']=self.case.sources['context']=context(self.case.objects)
        for path in (a,b):
            for file in [path,*path.with_suffix('').rglob('*')]:
                if file.is_file():file.unlink()
        parent=self.working/self.model.name
        raw=parent.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q=self.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        old,new=children.findall(q+'Form')
        children.remove(new);children.insert(list(children).index(old),new)
        parent.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        declaration=object_bootstrap.Context.declaration
        def unavailable(context,key):
            if key==related:raise object_xml_changes.ExportUnavailable('Fixture cannot export the related declaration')
            return declaration(context,key)
        with mock.patch.object(object_bootstrap.Context,'declaration',unavailable):
            dto=self.prepare()
            constant=next(key for key,docs in self.case.objects.items()
                if native.val(docs[0][2])==metadata_identifiers.class_id('Constant'))
            view=object_bootstrap.Context(self.request,catalog,None,None,self.case.work/'mixed-reorder-source',self.model.fetch)
            view.declaration(catalog)
            records={catalog:object_lifecycle.lifecycle.record(view.data,catalog,view.frozen)}
            self.assertEqual(object_lifecycle.dependent_reorders(view,{catalog:{}},records,records,
                {'whole':set()},{},{related}),{catalog})
            view.declaration(constant)
            name=view.data['objects'][constant]['definition']['path']
            text=(view.frozen/name).read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            tree[0].find(q+'Properties/'+q+'Comment').text='Independent constant comment'
            target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
            mixed_dto=self.prepare();mixed_packet=packet_objects(mixed_dto)
            self.assertEqual(set(mixed_packet),{catalog,first,second,constant})
            self.assertEqual(native.metadata_relations(mixed_packet[catalog][0][0][14]),original_links)
            self.assertIn(b'Independent constant comment',mixed_packet[constant][1])
            target.unlink()
            edited=parent.read_text(encoding='utf-8-sig')
            mixed,scopes=xml_namespaces.parse(edited)
            mixed[0].find(q+'Properties/'+q+'Comment').text='Change alongside reorder'
            parent.write_text(xml_namespaces.render(mixed,edited,scopes),encoding='utf-8')
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'Fixture cannot export'):
                self.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{catalog,first,second})
        self.assertEqual(set(dto['review']['position_ids']),{first,second})
        self.assertEqual([oid for oid,_ in metadata_context.children(sent[catalog][0][0])],[second,first])
        self.assertEqual(native.metadata_relations(sent[catalog][0][0][14]),original_links)
        for position,oid in enumerate((second,first)):
            docs,body,streams=sent[oid];header=docs[0]
            self.assertEqual(int(native.val(header[10])),position)
            self.assertEqual((native.val(header[3]),native.val(header[4])),(catalog,root))
            self.assertEqual(body,self.model.image[oid]);self.assertFalse(streams)
            retained=serialization_context.external_versions(source_docs(docs)[0][11])
            self.assertEqual(retained,serialization_context.external_versions(self.case.objects[oid][0][11]))

    def test_addressed_metadata_overlay_preserves_verified_root_owner(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import serialization_context

        oid=self.oid;rows=self.case.objects;metadata=rows[oid][0]
        root=native.val(metadata[3])
        self.assertEqual(native.val(rows[root][0][3]),native.ZERO)
        path=self.working/self.model.name
        text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'Comment').text='Root owner overlay'
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for owner in (str(uuid.uuid4()),root):
            metadata[4]=native.atom(owner)
            self.case.fixture['context']=self.case.sources['context']=context(rows)
            self.case.sources['description']['owner_id']=owner
            if owner!=root:
                with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
                    self.prepare()
                continue
            result=self.prepare()

        self.assertEqual(result['changed_ids'],[oid])
        self.assertEqual(result['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertEqual(result['source_descriptions'][0]['owner_id'],root)
        self.assertEqual(result['descriptions'][0]['owner_id'],root)
        docs,body,payloads=packet_objects(result)[oid]
        self.assertEqual((native.val(docs[0][3]),native.val(docs[0][4])),(root,root))
        self.assertFalse(payloads)
        versions=serialization_context.external_versions(metadata[11])
        streams={name:self.model.image[name] for name in versions}
        reported=source_docs(docs);proof,=result['verification']
        commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,reported,body,streams)),oid,proof)
        for index in (3,4):
            wrong=copy.deepcopy(reported);wrong[0][index]=native.atom(native.ZERO)
            with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,wrong,body,streams)),oid,proof)

    def promote_locally(self,dto):
        for key in dto['removed_ids']:
            row=self.case.objects.pop(key)[0]
            for name in (key,*[native.val(value) for value in row[11][1::2]]):self.model.image.pop(name,None)
        for key,(docs,body,streams) in packet_objects(dto).items():
            self.case.objects[key]=source_docs(docs);self.model.image[key]=body;self.model.image.update(streams)
        self.case.fixture['context']=context(self.case.objects)
        source=self.case.sources;source.update(context=self.case.fixture['context'],repository_version=str(uuid.uuid4()),snapshots=[])
        m=self.case.objects[self.oid][0]
        source['description'].update(id=self.oid,class_id=native.val(m[2]),parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])))
        self.request['expected_version']=source['description']['version']

    def root_source(self):
        from crs_tools.changes import object_bootstrap
        self.oid=next(key for key,row in self.case.objects.items() if native.val(row[0][3])==native.ZERO)
        m=self.case.objects[self.oid][0]
        self.case.sources=dict(self.case.sources,description=dict(id=self.oid,class_id=native.val(m[2]),parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        self.request=dict(self.request,object_id=self.oid,sources=self.case.sources,expected_version=int(native.val(m[5])))
        for name in partial.scan(self.working):(self.working/name).unlink()
        context_view=object_bootstrap.Context(self.request,self.oid,None,None,self.case.work/('root-source-'+uuid.uuid4().hex),self.model.fetch)
        context_view.declaration(self.oid);self.root_view=context_view;raw=(context_view.frozen/'Configuration.xml').read_bytes()
        path=self.working/'Configuration.xml';path.write_bytes(raw)
        return path

    def opaque_root_source(self):
        self.root_source().unlink()
        self.make_root_opaque()

    def root_interface_probe(self, mode):
        from crs_tools.metadata import native_configuration_reader as reader
        from crs_tools.changes import object_bootstrap

        root=self.oid;platform=self.request['platform']
        docs=native.Parser(self.model.image[root].decode('utf-8-sig')).documents()
        props=reader.configuration_properties(docs,platform)
        self.assertEqual([native.val(props[i]) for i in (0,38,62)],['76','3','3'])
        props[62]=native.atom(mode)
        self.model.image[root]=native.text_bytes(docs)
        return object_bootstrap.Context(self.request,root,None,None,self.case.work/('probe-'+uuid.uuid4().hex),self.model.fetch)

    def make_root_opaque(self):
        from crs_tools.exports import object_xml_changes

        probe=self.root_interface_probe(5)
        with self.assertRaisesRegex(object_xml_changes.ExportUnavailable, 'interface_compatibility_pair'):
            probe.declaration(self.oid)
        self.assertFalse((probe.frozen/'Configuration.xml').exists())
        self.calls.clear()

    def read_interface(self,probe):
        from crs_tools.exports import object_xml_changes
        return object_xml_changes.export(Path(self.request['executable']),self.request['platform'],
            probe.sources(),self.oid,probe.folder/'read',declaration_only=True,current_read=True)

    def test_unknown_root_interface_is_not_projected(self):
        from crs_tools.exports import object_xml_changes
        self.root_source()
        probe=self.root_interface_probe(99)
        probe.prerequisites(self.oid)
        with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,
                r'interface_compatibility_pair|legacy_option_none: .*CF export did not produce Configuration.xml'):
            self.read_interface(probe)

    def test_scoped_root_restores_designer_interface_and_keeps_native_snapshot(self):
        from crs_tools.exports import root_prefix_projection as projection

        original=self.root_source().read_bytes()
        field,=re.findall(rb'<(?:\w+:)?InterfaceCompatibilityMode>Taxi</(?:\w+:)?InterfaceCompatibilityMode>',original)
        self.assertTrue(field)
        probe=self.root_interface_probe(5)
        image=dict(self.model.image)
        probe.prerequisites(self.oid)
        actual=self.read_interface(probe)['Configuration.xml']
        self.assertEqual(actual,original.replace(field,field.replace(b'>Taxi<',b'>Version8_5<')))
        self.assertEqual(self.model.image,image)
        self.assertEqual(probe.rows[self.oid]['externals'],self.root_view.rows[self.oid]['externals'])
        self.assertIsNone(projection.project_interface(image[self.oid],self.oid,'8.3.27.1936'))
        self.assertIsNone(projection.project_interface(image[self.oid],str(uuid.uuid4()),self.request['platform']))
        for replacement in (b'',field+field,field.replace(b'Taxi',b'Other')):
            with self.subTest(field=replacement),self.assertRaisesRegex(ValueError,'InterfaceCompatibilityMode'):
                projection.restore_property(original.replace(field,replacement),self.oid,
                                            projection.INTERFACE_MODE,'Taxi','Version8_5')

    def add_catalog(self):
        root=self.root_source()
        return self.add_root_member(root,self.case.original[self.model.name],'AddressedCatalog')

    def add_root_member(self,root,raw,name):
        from crs_tools.metadata.metadata_structure import folder
        source=raw.decode('utf-8-sig');q=self.model.inline.q
        tree,scopes=xml_namespaces.parse(source);old=tree[0].findtext(q+'Properties/'+q+'Name')
        kind=tree[0].tag.removeprefix(q)
        identities={node.get('uuid') for node in tree[0].iter() if node.get('uuid')}
        xr='{http://v8.1c.ru/8.3/xcf/readable}'
        for node in tree[0].iter(xr+'GeneratedType'):identities.update(child.text for child in node)
        for value in sorted(identities):source=source.replace(value,str(uuid.uuid4()))
        source=source.replace(old,name);tree,scopes=xml_namespaces.parse(source);oid=tree[0].get('uuid')
        path=self.working/folder(kind)/(name+'.xml');path.parent.mkdir(parents=True,exist_ok=True);path.write_text(source,encoding='utf-8')
        text=root.read_text(encoding='utf-8-sig');node,scope=xml_namespaces.parse(text)
        children=node[0].find(q+'ChildObjects');E.SubElement(children,q+kind).text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda child:order.index(child.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(node,text,scope),encoding='utf-8')
        return oid,path

    def test_create_owned_form_without_source_cf_or_parent_modules(self):
        oid,path=self.add_form();dto=self.prepare()
        self.assertEqual(dto['new_ids'],[oid]);self.assertEqual(dto['changed_ids'],[self.oid])
        self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertFalse(dto['review']['complete_cf_required']);self.assertTrue(dto['version_code_resolved'])
        self.assertTrue(all(not streams for _,streams in self.calls))
        sent=packet_objects(dto);self.assertEqual(set(sent),{self.oid,oid});self.assertIn(oid+'.0',sent[oid][2])

    def test_orphan_form_without_whole_parent_registration_is_rejected(self):
        oid,_=self.add_form();owner=self.working/self.model.name
        raw=owner.read_text(encoding='utf-8-sig');root,scopes=xml_namespaces.parse(raw);q=self.model.inline.q
        children=root[0].find(q+'ChildObjects');children[:]=[node for node in children if node.tag!=q+'Form']
        owner.write_text(xml_namespaces.render(root,raw,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Orphan|registered|changed stored'):self.prepare()

    def test_create_catalog_from_whole_root_without_a_complete_source_cf(self):
        oid,path=self.add_catalog();dto=self.prepare()
        self.assertEqual(dto['new_ids'],[oid]);self.assertIn(self.oid,dto['changed_ids'])
        self.assertFalse(dto['review']['complete_cf_required']);self.assertTrue(dto['version_code_resolved'])
        self.assertTrue(all(name not in dto['changed_ids'] for name in self.case.objects if name!=self.oid))

    def test_addressed_catalog_append_preserves_distinct_root_owned_position(self):
        retained=self.oid
        header=self.case.objects[retained][0]
        position=int(native.val(header[10]))+100
        header[10]=native.atom(position)
        self.model.set_repository_owner(native.val(header[3]))
        self.case.sources['snapshots']=[]
        created,_=self.add_catalog()
        root=self.working/'Configuration.xml'
        text=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        children=tree[0].find(self.model.inline.q+'ChildObjects')
        catalogs=children.findall(self.model.inline.q+'Catalog')
        self.assertEqual([row.text for row in catalogs],[native.val(header[9]),'AddressedCatalog'])
        dto=self.prepare()
        self.assertEqual(set(packet_objects(dto)),{self.oid,created})
        self.assertEqual(dto['review']['position_ids'],[])
        self.assertEqual(next(row['pos'] for row in dto['requested'] if row['id']==retained),position)

        old,new=catalogs
        children.remove(new);children.insert(list(children).index(old),new)
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Relocating metadata with a bound repository owner'):
            self.prepare()

    def test_addressed_root_reorders_ordinal_catalogs_and_preserves_root_links(self):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_collections

        first=self.oid
        second,path=self.add_catalog();self.promote_locally(self.prepare())
        root=self.oid;source=self.model.image[root];path.unlink()
        for ordinal,key in enumerate((first,second)):
            header=self.case.objects[key][0]
            self.assertEqual(int(native.val(header[10])),ordinal)
            header[4]=native.atom(root)
        self.case.fixture['context']=self.case.sources['context']=context(self.case.objects)
        path=self.working/'Configuration.xml';raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q=self.model.inline.q;children=tree[0].find(q+'ChildObjects')
        left,right=children.findall(q+'Catalog')
        children.remove(right);children.insert(list(children).index(left),right)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        result=self.prepare();sent=packet_objects(result)
        self.assertEqual(set(sent),{root,first,second})
        self.assertEqual(set(result['review']['position_ids']),{first,second})
        original=self.case.objects[root][0];target,body,streams=sent[root]
        self.assertEqual(native.render(target[0][14]),native.render(original[14]))
        self.assertFalse(streams)
        cls=metadata_identifiers.class_id('Catalog')
        expected=dict(metadata_context.children(original))
        native_collections.reorder(source,body,root,'Configuration',self.request['platform'],
            expected,{cls:([first,second],[second,first])},reviewing=True)
        for ordinal,key in enumerate((second,first)):
            docs,body,streams=sent[key];header=docs[0]
            self.assertEqual((native.val(header[4]),int(native.val(header[10]))),(root,ordinal))
            self.assertEqual(body,self.model.image[key]);self.assertFalse(streams)

    def test_root_property_edit_without_collection_changes_or_complete_cf(self):
        root=self.root_source();text=root.read_text(encoding='utf-8-sig');q=self.model.inline.q
        tree,scopes=xml_namespaces.parse(text);tree[0].find(q+'Properties/'+q+'Comment').text='Addressed root property'
        tree[0].find(q+'Properties/'+q+'Version').text='9.8.7'
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.calls.clear()
        with mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('Unrelated declarations must not be compiled')), \
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('A complete CF must not be read')):
            dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[self.oid])
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertTrue(dto['version_code_resolved'])
        self.assertEqual(dto['version_code'],'9.8.7')
        self.assertIn('Addressed root property',dto['review']['diff'])
        self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        allowed={self.oid}|{key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Language')}
        self.assertLessEqual({key for ids,_ in self.calls for key in ids},allowed)
        self.assertTrue(all(not streams for _,streams in self.calls))
        self.assertLessEqual(set(dto['review']['compilation_context']['body_ids']),allowed)
        self.assertEqual(dto['review']['compilation_context']['object_ids'],[self.oid])

    def write_standalone_settings(self,raw):
        from crs_tools.changes import standalone_exchange as exchange

        plan_id,=tuple(oid for oid,docs in self.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('ExchangePlan'))
        name='ExchangePlan.'+native.val(self.case.objects[plan_id][0][9])
        tree,scopes=xml_namespaces.parse(raw)
        for previous in tree.findall(exchange.SETTINGS):tree.remove(previous)
        settings=E.SubElement(tree,exchange.SETTINGS)
        E.SubElement(settings,exchange.SELECTOR).text=name
        for key,value in zip(exchange.OPTION_NAMES,('false','600','1500','30')):
            E.SubElement(settings,exchange.Q+key).text=value
        path=self.working/exchange.PATH;path.parent.mkdir(exist_ok=True)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return plan_id,path

    def test_addressed_standalone_updates_whole_settings_without_a_root_module(self):
        from crs_tools.metadata.native_resource_references import standalone_layout
        from crs_tools.changes import standalone_exchange as exchange

        self.root_source();root=self.oid
        key,=(name for name in self.root_view.rows[root]['externals'] if name.endswith('.f'))
        self.assertFalse(any(name.endswith('.7') for name in self.root_view.rows[root]['externals']))
        object_resources.read_source(self.root_view,root,{key})
        raw=(self.root_view.frozen/exchange.PATH).read_text(encoding='utf-8-sig')
        plan_id,path=self.write_standalone_settings(raw)
        self.calls.clear()
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[root]);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertFalse(dto['review']['complete_cf_required'])
        self.assertEqual(dto['review']['standalone_exchange']['selector'],plan_id)
        self.assertFalse(any(row['name'].endswith('.7') for _,streams in self.calls for row in streams))
        sent=packet_objects(dto);self.assertEqual(sent[root][1],self.model.image[root])
        self.assertEqual(set(sent[root][2]),{key})
        self.assertEqual(exchange.native_settings(standalone_layout(sent[root][2][key])),[plan_id,'0','600','1500','0','30'])
        self.assertEqual(dto['target_files'][exchange.PATH],path.read_bytes())
        self.promote_locally(dto)
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            self.assertFalse(self.prepare()['has_changes'])

    def test_public_root_read_restores_standalone_and_can_prepare_its_files(self):
        from crs_tools.repository import external_data
        from crs_tools.formats.native_storage_file import FileStorage
        from crs_tools.exports import object_xml_changes
        from crs_tools.build import repository_xml_view
        from crs_tools.changes import standalone_exchange as exchange
        from test_repository_cache import snapshot_descriptor

        self.root_source()
        root=self.oid
        key,=(name for name in self.root_view.rows[root]['externals'] if name.endswith('.f'))
        object_resources.read_source(self.root_view,root,{key})
        original=(self.root_view.frozen/exchange.PATH).read_text(encoding='utf-8-sig')
        plan_id,path=self.write_standalone_settings(original)
        text=path.read_text(encoding='utf-8-sig');tree,scopes,selector,_=exchange.settings(text.encode())
        qualified=selector.text
        priority=E.Element(exchange.Q+'PriorityItem')
        E.SubElement(priority,exchange.Q+'Metadata').text=qualified
        E.SubElement(priority,exchange.Q+'Priority').text='LocalServer'
        tree.insert(len(tree)-1,priority)
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.promote_locally(self.prepare())

        image=self.model.image;objects=self.case.objects
        descriptions={oid:dict(snapshot_descriptor(oid,docs),name=native.val(docs[0][9]),deleted=False)
                      for oid,docs in objects.items()}
        root_streams={native.val(name):image[native.val(name)] for name in objects[root][0][11][1::2]}
        initial=snapshot(root,objects[root],image[root],root_streams)
        platform=self.request['platform']
        context_plan=object_xml_changes.read_context(dict(object_id=root,snapshot=initial,platform=platform))
        self.assertIn(plan_id,context_plan['references'])
        self.assertIn(plan_id,context_plan['dependencies'])
        def read(work, *, omitted=()):
            work.mkdir()
            repository=mock.Mock(work=work)
            repository.session.platform=platform
            repository.session.version.return_value=self.case.sources['repository_version']
            repository.descriptions.side_effect=lambda keys,**_: {
                oid:descriptions[oid] for oid in sorted(keys) if oid in descriptions and oid not in omitted}

            def read_snapshot(description,version,*,with_streams,stream_names=()):
                oid=description['id']
                self.assertTrue(not with_streams or oid==root)
                streams={name:image[name] for name in stream_names}
                encoded=initial if with_streams else snapshot(oid,objects[oid],image[oid],streams)
                path=work/(oid+'.bin')
                path.write_bytes(base64.b64decode(encoded))
                return external_data.VersionIndex(FileStorage(path))

            repository.read_snapshot.side_effect=read_snapshot
            view=repository_xml_view.RepositoryXMLView(repository,dict(object_id=root,scoped=True))
            return view.read(self.request['executable'])

        result=read(self.case.work/'complete-root-read')
        self.assertEqual(result['representation']['status'],'available')
        files={row['path']:base64.b64decode(row['data']) for row in result['representation']['files']}
        self.assertEqual(set(files),{'Configuration.xml','Ext/HomePageWorkArea.xml',exchange.PATH})
        tree,_,selector,options=exchange.settings(files[exchange.PATH])
        self.assertEqual(selector.text,qualified)
        self.assertEqual(options,['0','600','1500','0','30'])
        self.assertEqual([item.findtext(exchange.Q+'Metadata') for item in tree.findall(exchange.Q+'PriorityItem')].count(qualified),1)
        for name,raw in files.items():(self.working/name).write_bytes(raw)
        self.assertFalse(self.prepare()['has_changes'])

        result=read(self.case.work/'partial-root-read',omitted={plan_id})
        self.assertEqual(result['representation']['status'],'unavailable')
        self.assertIn(key,{row['name'] for row in result['native']['after']['externals']})

    def test_large_root_read_uses_graph_for_names_and_fetches_only_required_bodies(self):
        from crs_tools.repository import external_data
        from crs_tools.formats.native_storage_file import FileStorage
        from crs_tools.metadata import native_collections
        from crs_tools.exports import object_xml_changes
        from crs_tools.build import repository_xml_view
        from crs_tools.runtime import resource_limits
        from crs_tools.changes import standalone_exchange as exchange
        from test_repository_cache import docs, snapshot_descriptor

        self.root_source()
        root=self.oid;platform=self.request['platform'];image=self.model.image
        objects=dict(self.case.objects);body=image[root]
        catalog=metadata_identifiers.class_id('Catalog')
        text,groups,entries=native_collections.groups(body,root,'Configuration',platform)
        names={str(uuid.uuid5(uuid.UUID(root),f'large-read-{i}')):f'GraphCatalog{i}' for i in range(260)}
        members=[*groups[catalog],*names]
        entry=entries[catalog]
        body=splice(body,text,[(entry.start,entry.end,'{'+','.join((catalog,str(len(members)),*members))+'}')])
        for position,(oid,name) in enumerate(names.items(),start=len(groups[catalog])):
            objects[oid]=docs(oid,root)
            objects[oid][0][9]=native.atom(name,True)
            objects[oid][0][10]=native.atom(position)
        objects[root]=copy.deepcopy(objects[root])
        child_map=objects[root][0][12]
        for group in child_map[1:]:
            if native.val(group[0])==catalog:
                group[:]=[native.atom(catalog),native.atom(len(members)),*map(native.atom,members)]
                break
        else:
            child_map.append([native.atom(catalog),native.atom(len(members)),*map(native.atom,members)])
            child_map[0]=native.atom(len(child_map)-1)
        root_streams={native.val(name):image[native.val(name)] for name in objects[root][0][11][1::2]}
        initial=snapshot(root,objects[root],body,root_streams)
        graph=context(objects)
        plan=object_xml_changes.read_context(dict(object_id=root,platform=platform,snapshot=initial,context=graph))
        required=set(plan['body_ids'])
        declaration=snapshot(root,objects[root],body)
        declaration_plan=object_xml_changes.read_context(dict(object_id=root,platform=platform,snapshot=declaration,context=graph))
        declaration_required=set(declaration_plan['body_ids'])
        self.assertTrue(required)
        self.assertTrue(required<set(self.case.objects))
        self.assertTrue(required.isdisjoint(names))
        nodes={}
        for oid in {root}|required|declaration_required:
            m=objects[oid][0]
            nodes[oid]=dict(snapshot_descriptor(oid,objects[oid]),name=native.val(m[9]),deleted=False)
        before=self.case.sources['repository_version']
        required_budget=len(required)+1
        variants=((before,required_budget,False,False),(before,1,False,False),(str(uuid.uuid4()),1,False,False),
                  (before,required_budget,True,False),(before,len(declaration_required)+1,False,True))
        for index,(graph_version,budget,changed_name,declaration_only) in enumerate(variants):
            with self.subTest(graph_version=graph_version,budget=budget,changed_name=changed_name,declaration_only=declaration_only):
                reported=copy.deepcopy(nodes)
                if changed_name:reported[min(required)]['name']='DifferentName'
                folder=self.case.work/('large-read-python-'+str(index));folder.mkdir()
                repository=mock.Mock(work=folder)
                repository.session.platform=platform
                repository.session.version.return_value=before
                repository.descriptions.side_effect=lambda keys: {key:reported[key] for key in sorted(keys)}

                def read_graph(version):
                    if version!=graph_version:raise ValueError('Repository changed during addressed context read')
                    return graph

                def read_snapshot(description,version,*,with_streams,stream_names=()):
                    key=description['id']
                    self.assertEqual(version,before)
                    self.assertEqual(with_streams,key==root and not declaration_only)
                    self.assertFalse(with_streams and stream_names)
                    streams={name:image[name] for name in stream_names}
                    encoded=initial if with_streams else snapshot(key,objects[key],body if key==root else image[key],streams)
                    path=folder/(key+'.bin')
                    path.write_bytes(base64.b64decode(encoded))
                    return external_data.VersionIndex(FileStorage(path))

                repository.context_graph.side_effect=read_graph
                repository.read_snapshot.side_effect=read_snapshot
                params=dict(object_id=root,scoped=True,declaration_only=declaration_only)
                with resource_limits.scope(dict(read_context_bodies=budget)):
                    if graph_version!=before or changed_name:
                        message=('Repository changed during addressed context read' if graph_version!=before
                                 else 'Addressed context description changed')
                        with self.assertRaisesRegex(ValueError,message):
                            repository_xml_view.RepositoryXMLView(repository,params)
                        repository.context_graph.assert_called_once_with(before)
                        self.assertEqual(repository.read_snapshot.call_count,1)
                        continue
                    view=repository_xml_view.RepositoryXMLView(repository,params)
                    result=view.read(self.request['executable'])

                repository.context_graph.assert_called_once_with(before)
                repository.check_version.assert_called_once_with(before)
                plan_bodies=declaration_required if declaration_only else required
                looked_up=[call.args[0] for call in repository.descriptions.call_args_list]
                fetched=[call.args[0]['id'] for call in repository.read_snapshot.call_args_list]
                if budget==1:
                    self.assertEqual(looked_up,[{root}])
                    self.assertEqual(fetched,[root])
                    self.assertEqual(result['representation']['status'],'unavailable')
                    self.assertIn('read_context_bodies',result['representation']['reason'])
                    self.assertTrue(result['native']['after']['externals'])
                    continue
                self.assertEqual(looked_up,[{root},plan_bodies])
                self.assertEqual(fetched,[root,*sorted(plan_bodies)])
                self.assertEqual(result['representation']['status'],'available',result['representation'])
                files={row['path']:row['text'] for row in result['representation']['files']}
                if declaration_only:
                    self.assertNotIn('native',result)
                    self.assertEqual(set(files),{'Configuration.xml'})
                else:
                    self.assertIn(exchange.PATH,files)
                    for row in result['representation']['files']:
                        path=self.working/row['path'];path.parent.mkdir(parents=True,exist_ok=True)
                        path.write_bytes(base64.b64decode(row['data']))
                tree=E.fromstring(files['Configuration.xml']);q=self.model.inline.q
                self.assertEqual([row.text for row in tree[0].findall(q+'ChildObjects/'+q+'Catalog')][-len(names):],list(names.values()))

        self.case.objects.update(objects);image[root]=body;self.case.fixture['context']=graph
        self.case.sources['context']=graph
        self.assertFalse(self.prepare()['has_changes'])
        self.write_standalone_settings((self.working/exchange.PATH).read_text(encoding='utf-8-sig'))
        result=self.prepare()
        self.assertEqual(result['changed_ids'],[root])
        sent=packet_objects(result)
        self.assertEqual(sent[root][1],body)
        self.assertEqual(set(sent[root][2]),{key for key in root_streams if key.endswith('.f')})
        self.assertTrue(all(set(ids).isdisjoint(names) for ids,_ in self.calls))

    def test_addressed_standalone_creates_free_native_stream_without_requesting_it(self):
        from crs_tools.metadata.native_resource_references import standalone_layout
        from crs_tools.changes import standalone_exchange as exchange

        self.root_source();root=self.oid;metadata=self.case.objects[root][0]
        rows=metadata[11];key,=(native.val(name) for name in rows[1::2] if native.val(name).endswith('.f'))
        pairs=[(name,version) for name,version in zip(rows[1::2],rows[2::2]) if native.val(name)!=key]
        metadata[11]=[native.atom(len(pairs)),*(value for pair in pairs for value in pair)]
        self.model.image.pop(key)
        self.case.fixture['context']=context(self.case.objects)
        self.case.sources['context']=self.case.fixture['context']
        self.calls.clear()
        plan_id,_=self.write_standalone_settings('<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            dto=self.prepare()
        self.assertFalse(any(row['name']==key for _,streams in self.calls for row in streams))
        self.assertEqual(dto['changed_ids'],[root]);self.assertFalse(dto['review']['complete_cf_required'])
        sent=packet_objects(dto);self.assertEqual(set(sent[root][2]),{key})
        self.assertEqual(sent[root][1],self.model.image[root])
        self.assertEqual(exchange.native_settings(standalone_layout(sent[root][2][key])),[plan_id,'0','600','1500','0','30'])

    def test_addressed_root_resource_removal_pins_source_version_and_keeps_other_streams(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH as standalone

        self.root_source();root=self.oid
        versions=self.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        control=self.working/ROOT_RESOURCE_PLAN
        partial.json_file(control,dict(schema=1,remove={standalone:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'resource version changed'):
            self.prepare()
        wire_version=uuid.UUID(versions[key]).bytes_le.hex()+'00000000'
        partial.json_file(control,dict(schema=1,remove={standalone:wire_version}))
        object_resources.read_source(self.root_view,root,{key})
        target=self.working/standalone;target.parent.mkdir(exist_ok=True)
        original=(self.root_view.frozen/standalone).read_bytes()
        target.write_bytes(original+b'\r\n')
        with self.assertRaisesRegex(ValueError,'competing local changes'):
            self.prepare()
        target.write_bytes(original)

        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[root]);self.assertFalse(dto['removed_ids'])
        self.assertEqual(dto['review']['root_resource_removals'],{standalone:versions[key]})
        self.assertEqual(dto['review']['deleted_files'],[standalone])
        self.assertEqual(set(dto['target_files']),{'Configuration.xml'})
        docs,body,payloads=packet_objects(dto)[root]
        self.assertEqual(body,self.model.image[root]);self.assertFalse(payloads)
        self.assertEqual({native.val(name) for name in docs[0][11][1::2]},versions.keys()-{key})
        self.assertTrue(all(row['action']==0 for row in dto['externals']))
        self.promote_locally(dto)
        target.unlink()
        self.assertFalse(self.prepare()['has_changes'])

    def test_addressed_root_resource_removal_uses_the_addressed_declaration(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH as standalone
        from crs_tools.changes import xml_compare

        root_file=self.root_source();root=self.oid;declaration=root_file.read_bytes();root_file.unlink()
        versions=self.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        control=self.working/ROOT_RESOURCE_PLAN
        partial.json_file(control,dict(schema=1,remove={standalone:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'resource version changed'):self.prepare()
        partial.json_file(control,dict(schema=1,remove={standalone:versions[key]}))

        object_resources.read_source(self.root_view,root,{key})
        own_file=self.working/standalone;own_file.parent.mkdir(exist_ok=True)
        original=(self.root_view.frozen/standalone).read_bytes()
        own_file.write_bytes(original+b'\r\n')
        with self.assertRaisesRegex(ValueError,'competing local changes'):self.prepare()
        own_file.unlink()

        inputs=partial.scan(self.working);self.assertEqual(set(inputs),{ROOT_RESOURCE_PLAN})
        original_plan=control.read_bytes();execute=ibcmd_backend.Compiler.execute
        def rework_plan(driver,*args,**kwargs):
            result=execute(driver,*args,**kwargs)
            if args[:2]==('cf','bootstrap') and Path(args[3]).name=='compiled.cf':
                control.write_bytes(original_plan+b'\n')
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',rework_plan):
            with self.assertRaisesRegex(ValueError,'inputs changed during preparation'):self.prepare()
        control.write_bytes(original_plan)
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            dto=self.prepare()
        self.assertEqual(partial.scan(self.working),inputs)
        self.assertEqual(dto['changed_ids'],[root]);self.assertFalse(dto['removed_ids'])
        self.assertEqual(dto['review']['root_resource_removals'],{standalone:versions[key]})
        self.assertEqual(dto['review']['deleted_files'],[standalone])
        self.assertFalse(dto['review']['changed_files'])
        self.assertEqual(set(dto['target_files']),{'Configuration.xml'})
        self.assertTrue(xml_compare.file_equal('Configuration.xml',declaration,dto['target_files']['Configuration.xml']))
        docs,body,payloads=packet_objects(dto)[root]
        self.assertEqual(body,self.model.image[root]);self.assertFalse(payloads)
        self.assertEqual({native.val(name) for name in docs[0][11][1::2]},versions.keys()-{key})
        self.assertTrue(all(row['action']==0 for row in dto['externals']))
        self.promote_locally(dto)
        self.assertFalse(self.prepare()['has_changes'])
        self.assertEqual(partial.scan(self.working),inputs)

    def test_addressed_root_resource_removal_and_object_module_share_one_packet(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import packet_builder
        from crs_tools.changes import root_registration_edits
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.serialization_context import external_versions
        from crs_tools.changes.standalone_exchange import PATH as standalone

        catalog, module_key, module = self.metadata_module_group(root_edit=False, owner_edit=False, with_common=True)
        root_file = self.root_source()
        root = self.oid
        declaration = root_file.read_text(encoding='utf-8-sig')
        root_file.unlink()
        image = self.model.image
        root_versions = external_versions(self.case.objects[root][0][11])
        catalog_versions = external_versions(self.case.objects[catalog][0][11])
        root_key, = [name for name in root_versions if name.endswith('.f')]
        exact = {standalone: root_versions[root_key], module: catalog_versions[module_key]}
        control = self.working/ROOT_RESOURCE_PLAN
        partial.json_file(control, dict(schema=1, remove=exact))

        def verify(*, changed_root=False, deleted=()):
            frozen = partial.scan(self.working)
            with mock.patch.object(packet_builder, 'assemble', wraps=packet_builder.assemble) as assemble, \
                    mock.patch.object(cf_records, 'read_cf', side_effect=AssertionError('Complete source CF decoded')):
                dto = self.prepare()
            self.assertEqual(assemble.call_count, 1)
            self.assertEqual(partial.scan(self.working), frozen)
            self.assertEqual(set(dto['changed_ids']), {root, catalog})
            self.assertEqual(dto['removed_ids'], list(deleted))
            self.assertEqual(dto['review']['root_resource_removals'], {standalone: exact[standalone]})
            self.assertEqual(dto['review']['module_removals'], {module: exact[module]})
            self.assertLessEqual({standalone, module}, set(dto['review']['deleted_files']))
            sent = packet_objects(dto)
            self.assertEqual(set(sent), {root, catalog})
            for oid, versions, dropped in ((root, root_versions, root_key), (catalog, catalog_versions, module_key)):
                docs, body, payloads = sent[oid]
                self.assertEqual(body != image[oid], changed_root and oid == root)
                self.assertFalse(payloads)
                self.assertEqual(external_versions(source_docs(docs)[0][11]),
                                 {k: v for k, v in versions.items() if k != dropped})
            return dto

        verify()
        tree, scopes = xml_namespaces.parse(declaration)
        q = self.model.inline.q
        tree[0].find(q+'Properties/'+q+'Comment').text = 'Retire two explicitly versioned resources'
        root_file.write_text(xml_namespaces.render(tree, declaration, scopes), encoding='utf-8')
        dto = verify(changed_root=True)
        self.assertIn('Configuration.xml', dto['review']['changed_files'])
        root_file.unlink()

        self.make_root_opaque()
        verify()
        native_root = native.Parser(image[root].decode('utf-8-sig')).documents()
        groups = native_configuration_reader.stored_collections(native_root, root, self.request['platform'])
        members = groups[root_registration_edits.classes()['CommonModule']]
        common = self.common_module_id
        self.assertIn(common, members)
        partial.json_file(self.working/root_registration_edits.PLAN_FILE, dict(schema=1, collections={
            'CommonModule': dict(before=members, after=[oid for oid in members if oid != common])}))
        verify(changed_root=True, deleted=[common])

        for path in exact:
            with self.subTest(path=path):
                partial.json_file(control, dict(schema=1, remove={**exact, path: str(uuid.UUID(int=301))}))
                with self.assertRaisesRegex(ValueError, 'version changed since removal'):
                    self.prepare()
        partial.json_file(control, dict(schema=1, remove={**exact, 'Ext/Unknown.xml': exact[standalone]}))
        with self.assertRaisesRegex(ValueError, 'Invalid root resource removal plan'):
            self.prepare()
        partial.json_file(control, dict(schema=1, remove=exact))
        target = self.working/module
        target.write_bytes(b'// Conflicting input\n')
        with self.assertRaisesRegex(ValueError, 'competing BSL file'):
            self.prepare()
        target.unlink()
        root_target = self.working/standalone
        root_target.parent.mkdir(exist_ok=True)
        root_target.write_bytes(b'Conflicting whole resource')
        with self.assertRaisesRegex(ValueError, 'Root resource has competing local changes'):
            self.prepare()

    def test_addressed_root_resource_removal_keeps_the_opaque_root_and_versions(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH
        from crs_tools.exports import object_xml_changes

        self.opaque_root_source()
        root=self.oid;versions=self.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        control=self.working/ROOT_RESOURCE_PLAN
        partial.json_file(control,dict(schema=1,remove={PATH:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'resource version changed'):self.prepare()
        self.assertFalse(any(streams for _,streams in self.calls))
        partial.json_file(control,dict(schema=1,remove={PATH:versions[key]}))
        extra=self.working/'unrelated.bsl';extra.write_text('Local modification',encoding='utf-8')
        with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'interface_compatibility_pair'):
            self.prepare()
        extra.unlink()

        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[root]);self.assertEqual(dto['target_files'],{})
        self.assertEqual(dto['review']['deleted_files'],[PATH])
        self.assertEqual(dto['review']['root_resource_removals'],{PATH:versions[key]})
        self.assertTrue(dto['version_code_resolved'])
        docs,body,payloads=packet_objects(dto)[root]
        self.assertEqual(body,self.model.image[root]);self.assertFalse(payloads)
        self.assertEqual(native.metadata_relations(docs[0][14]),native.metadata_relations(self.case.objects[root][0][14]))
        self.assertEqual({row['name']:row['version'] for row in dto['externals']},
            {name:uuid.UUID(version).bytes_le.hex()+'00000000' for name,version in versions.items() if name!=key})
        self.promote_locally(dto)
        self.assertFalse(self.prepare()['has_changes'])

    def test_addressed_standalone_changes_on_opaque_root_without_a_module(self):
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.metadata.native_resource_references import standalone_layout

        self.root_source().unlink()
        root=self.oid
        versions=self.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        object_resources.read_source(self.root_view,root,{key})
        raw=(self.root_view.frozen/exchange.PATH).read_text(encoding='utf-8-sig')
        owner,path=self.write_standalone_settings(raw)
        self.make_root_opaque()
        dto=self.prepare()
        docs,body,streams=packet_objects(dto)[root]
        self.assertEqual(body,self.model.image[root]);self.assertEqual(set(streams),{key})
        self.assertEqual(exchange.native_settings(standalone_layout(streams[key])),[owner,'0','600','1500','0','30'])
        retained={row['name'] for row in dto['externals'] if row['action']==0}
        self.assertEqual(retained,versions.keys()-{key})
        self.assertEqual(dto['target_files'],{exchange.PATH:path.read_bytes()})
        self.promote_locally(dto)
        self.assertFalse(self.prepare()['has_changes'])

    def test_addressed_native_catalog_registration_and_standalone_settings(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import root_registration_edits as registrations
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.metadata.native_resource_references import standalone_layout

        created,_=self.add_catalog()
        root=self.oid
        body=self.model.image[root]
        groups=native_configuration_reader.stored_collections(native.Parser(body.decode('utf-8-sig')).documents(),
            root,self.request['platform'])
        before=groups[registrations.classes()['Catalog']]
        key,=(name for name in self.root_view.rows[root]['externals'] if name.endswith('.f'))
        object_resources.read_source(self.root_view,root,{key})
        plan_id,_=self.write_standalone_settings((self.root_view.frozen/exchange.PATH).read_text(encoding='utf-8-sig'))
        (self.working/'Configuration.xml').unlink()
        self.make_root_opaque()
        partial.json_file(self.working/registrations.PLAN_FILE,dict(schema=1,
            collections={'Catalog':dict(before=before,after=before+[created])}))
        dto=self.prepare()
        self.assertEqual(dto['new_ids'],[created])
        self.assertEqual(dto['review']['root_resource_changes'],[key])
        _,_,streams=packet_objects(dto)[root]
        self.assertEqual(set(streams),{key})
        self.assertEqual(exchange.native_settings(standalone_layout(streams[key])),[plan_id,'0','600','1500','0','30'])

    def test_mixed_root_resource_plan_checks_version_conflict_and_input_race(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH

        self.opaque_root_source()
        root=self.oid
        versions=self.root_view.rows[root]['externals']
        removed,=(key for key in versions if key.endswith('.f'))
        untouched,=(key for key in versions if key.endswith('.8'))
        control=self.working/ROOT_RESOURCE_PLAN
        module=self.working/'Ext/SessionModule.bsl'
        module.parent.mkdir()
        module.write_bytes(b'// New module in a mixed plan\n')
        partial.json_file(control,dict(schema=1,remove={PATH:str(uuid.uuid4())}))
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Stale plan reached compiler')):
            with self.assertRaisesRegex(ValueError,'resource version changed'):
                self.prepare()
        partial.json_file(control,dict(schema=1,remove={PATH:versions[removed]}))
        expected=control.read_bytes()
        competing=self.working/PATH
        competing.write_bytes(b'<StandaloneContent/>')
        with self.assertRaisesRegex(ValueError,'competing local changes'):
            self.prepare()
        competing.unlink()
        execute=ibcmd_backend.Compiler.execute
        def change_plan(compiler,*args):
            result=execute(compiler,*args)
            if args[:2]==('cf','bootstrap') and Path(args[3]).name=='root-resource-target.cf':
                control.write_bytes(expected+b'\n')
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',change_plan):
            with self.assertRaisesRegex(ValueError,'inputs changed during preparation'):
                self.prepare()
        control.write_bytes(expected)
        dto=self.prepare()
        native_streams={item['name']:item for item in dto['externals']}
        self.assertNotIn(removed,native_streams)
        self.assertEqual(native_streams[untouched]['action'],0)
        self.assertEqual(native_streams[untouched]['version'],uuid.UUID(versions[untouched]).bytes_le.hex()+'00000000')
        self.promote_locally(dto)
        self.assertFalse(self.prepare()['has_changes'])

    def test_addressed_opaque_root_picture_checks_entire_bundle(self):
        from test_object_resources import ObjectResourceTests

        self.opaque_root_source()
        root=self.oid
        name='Ext/Splash.xml'
        image='Ext/Splash/Picture.png'
        picture=self.working/image
        picture.parent.mkdir(parents=True)
        (self.working/name).write_bytes(b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '
            b'xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture>'
            b'<xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent></Picture></ExtPicture>')
        picture.write_bytes(ObjectResourceTests.png((255,0,0)))
        extra=picture.with_name('Unreferenced.png')
        extra.write_bytes(picture.read_bytes())
        with self.assertRaisesRegex(ValueError,'reverse export differs.*Unreferenced.png'):
            self.prepare()
        extra.unlink()
        initial=self.prepare()
        self.assertEqual(set(initial['target_files']),{name,image})
        _,body,streams=packet_objects(initial)[root]
        key,=streams.keys()
        self.assertTrue(key.endswith('.2'));self.assertEqual(body,self.model.image[root])
        self.promote_locally(initial)
        self.assertFalse(self.prepare()['has_changes'])
        old=picture.read_bytes()
        picture.write_bytes(ObjectResourceTests.png((0,255,0)))
        updated=self.prepare()
        self.assertEqual(updated['review']['changed_files'],[image])
        self.assertEqual(updated['source_files'][image],old)
        self.assertEqual(set(packet_objects(updated)[root][2]),{key})

    def test_addressed_root_module_checks_bsl_before_compilation(self):
        self.opaque_root_source()
        path=self.working/'Ext/SessionModule.bsl'
        path.parent.mkdir()
        path.write_bytes(b'// invalid\x00')
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Invalid BSL reached compiler')):
            with self.assertRaisesRegex(ValueError,'without NUL'):self.prepare()

    def root_home_page_and_form(self):
        forms,layouts,_=self.metadata_form_group(module_edit=False)
        root=self.oid
        key,=(name for name in self.root_view.rows[root]['externals'] if name.endswith('.8'))
        object_resources.read_source(self.root_view,root,{key})
        homepage='Ext/HomePageWorkArea.xml'
        path=self.working/homepage;path.parent.mkdir(exist_ok=True)
        raw=(self.root_view.frozen/homepage).read_bytes()
        self.assertIn(b'<Height>10</Height>',raw)
        path.write_bytes(raw.replace(b'<Height>10</Height>',b'<Height>24</Height>'))
        (self.working/'Configuration.xml').unlink()
        self.make_root_opaque()
        return forms[0],layouts[0],key,homepage

    def test_combined_root_and_form_requires_both_whole_exports(self):
        from crs_tools.changes import packet_builder
        from crs_tools.exports import scoped_cf_export

        _,_,_,homepage=self.root_home_page_and_form()
        export=scoped_cf_export.selected
        def lose_height(*args,**kwargs):
            result=export(*args,**kwargs)
            if homepage in result:
                result[homepage]=result[homepage].replace(b'<Height>24</Height>',b'<Height>10</Height>')
            return result
        with mock.patch.object(scoped_cf_export,'selected',lose_height), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('The partial proof reached packaging')):
            with self.assertRaisesRegex(ValueError,'reverse export differs.*HomePageWorkArea.xml'):self.prepare()

    def test_combined_explicit_root_removal_and_existing_object_body(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH

        owner=self.metadata_group(root_edit=False)
        root=self.oid
        (self.working/'Configuration.xml').unlink()
        self.make_root_opaque()
        versions=self.root_view.rows[root]['externals']
        key,=(name for name in versions if name.endswith('.f'))
        partial.json_file(self.working/ROOT_RESOURCE_PLAN,dict(schema=1,remove={PATH:versions[key]}))
        dto=self.prepare()
        contents=packet_objects(dto)
        self.assertEqual(set(contents),{root,owner})
        self.assertEqual(contents[root][1],self.model.image[root])
        self.assertNotEqual(contents[owner][1],self.model.image[owner])
        self.assertEqual(dto['review']['changed_files'],[self.model.name])
        self.assertEqual(dto['review']['deleted_files'],[PATH])
        self.assertEqual({native.val(value) for value in contents[root][0][0][11][1::2]},versions.keys()-{key})
        self.promote_locally(dto)
        self.assertFalse(self.prepare()['has_changes'])

    def test_metadata_overlay_falls_back_when_compiler_does_not_apply_the_whole_xml(self):
        owner=self.working/self.model.name;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        length=tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'CodeLength')
        length.text=str(int(length.text)+1);owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.prepare()
        self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertIn('CodeLength',dto['review']['diff']);self.assertEqual(dto['changed_ids'],[self.oid])

    def test_whole_metadata_overlay_rechecks_input_files_before_publication(self):
        root=self.root_source();text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'Comment').text='Atomic overlay'
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        overlay=addressed_content.overlay
        def change(*args,**kwargs):
            result=overlay(*args,**kwargs);root.write_bytes(root.read_bytes()+b'\n');return result
        with mock.patch.object(addressed_content,'overlay',side_effect=change):
            with self.assertRaisesRegex(ValueError,'target files changed'):self.prepare()

    def metadata_group(self,*,root_edit=True,owner_edit=True,bootstrap=False):
        root=self.root_source();owner=self.working/self.model.name;owner.parent.mkdir(parents=True,exist_ok=True)
        owner.write_bytes(self.case.original[self.model.name]);q=self.model.inline.q
        for path,edit in ((root,root_edit),(owner,owner_edit)):
            if not edit:continue
            raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);props=tree[0].find(q+'Properties')
            if path==root:
                props.find(q+'Comment').text='Whole metadata group';props.find(q+'Version').text='9.8.7'
            elif bootstrap:
                length=props.find(q+'CodeLength');length.text=str(int(length.text)+1)
            else:props.find(q+'Comment').text='Whole metadata owner'
            path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return self.model.oid

    def test_multiple_metadata_files_share_one_overlay_and_one_packet(self):
        from crs_tools.changes import packet_builder
        owner=self.metadata_group();commands=[];self.calls.clear()
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble, \
                mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('No full declaration closure')):
            dto=self.prepare()
        self.assertEqual(commands,[('cf','overlay')]);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['changed_ids'],sorted([self.oid,owner]));self.assertEqual(set(packet_objects(dto)),{self.oid,owner})
        self.assertEqual(dto['version_code'],'9.8.7');self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        allowed={self.oid,owner}|{key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Language')}
        self.assertLessEqual({key for ids,_ in self.calls for key in ids},allowed);self.assertTrue(all(not streams for _,streams in self.calls))

    def test_unchanged_parent_is_not_included_in_metadata_group_changes(self):
        owner=self.metadata_group(root_edit=False);dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[owner]);self.assertEqual(set(packet_objects(dto)),{owner})
        self.assertEqual([row['id'] for row in dto['source_descriptions']],[owner])
        self.assertTrue(dto['version_code_resolved']);self.assertEqual(dto['review']['changed_files'],[self.model.name])

    def metadata_module_group(self,*,root_edit=True,owner_edit=True,empty=False,unchanged=False,with_common=False):
        # Establish a genuine existing ObjectModule using stock bootstrap.
        # Source command modules remain opaque preserved version pointers.
        name='Catalogs/CRSAPI_TestCatalog/Ext/ObjectModule.bsl'
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True)
        # TASK-123 is an explicit fixture template, not an application task.
        target.write_text('// Исходный тестовый модуль\n',encoding='utf-8')
        self.promote_locally(self.prepare())
        if with_common:
            from test_object_resources import ObjectResourceTests
            builder=ObjectResourceTests();builder.life=self
            common,definition=builder.add_object('CommonModule','AddressedBatch',[('Global','false'),('ClientManagedApplication','false'),
                ('Server','true'),('ExternalConnection','false'),('ClientOrdinaryApplication','false'),('ServerCall','false'),
                ('Privileged','false'),('ReturnValuesReuse','DontUse')])
            module=definition.with_suffix('')/'Ext/Module.bsl';module.parent.mkdir(parents=True)
            module.write_text('// Исходный общий тестовый модуль\n',encoding='utf-8')
            self.promote_locally(self.prepare())
        owner=self.metadata_group(root_edit=root_edit,owner_edit=owner_edit)
        key=owner+'.0'
        object_resources.read_source(self.root_view,owner,{key})
        raw=(self.root_view.frozen/name).read_bytes()
        # TASK-123 is an explicit fixture template, not an application task.
        marker='\n// Тест группы XML и модулей\n'
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(b'' if empty else raw if unchanged else raw+marker.encode('utf-8'))
        if with_common:
            self.root_view.declaration(common);common_name=self.root_view.data['objects'][common]['definition']['path']
            target=self.working/common_name;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((self.root_view.frozen/common_name).read_bytes())
            object_resources.read_source(self.root_view,common,{common+'.0'})
            module_name=common_name[:-4]+'/Ext/Module.bsl';target=self.working/module_name;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((self.root_view.frozen/module_name).read_bytes()+marker.encode('utf-8'))
            self.common_module_id=common
        return owner,key,name

    def test_metadata_and_object_module_share_one_overlay_and_packet(self):
        from crs_tools.changes import packet_builder
        owner,key,name=self.metadata_module_group();commands=[];self.calls.clear()
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble, \
                mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('No unrelated declarations')):
            dto=self.prepare()
        self.assertEqual(commands,[('cf','overlay')]);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertEqual(dto['changed_ids'],sorted([self.oid,owner]));self.assertIn(name,dto['review']['changed_files'])
        self.assertEqual({stream['name'] for _,streams in self.calls for stream in streams},{key})
        actual={row['name']:row for row in dto['externals']}
        self.assertEqual({stream for stream,row in actual.items() if row['action']==1},{key})
        neighbor='d13eb0d8-488f-4abf-9ad1-ad4e8a6facb3.2'
        self.assertEqual(actual[neighbor]['action'],0)
        self.assertEqual(actual[neighbor]['version'],uuid.UUID(self.root_view.rows[owner]['externals'][neighbor]).bytes_le.hex()+'00000000')

    def test_module_only_edit_keeps_unchanged_metadata_bodies_and_parent(self):
        owner,key,name=self.metadata_module_group(root_edit=False,owner_edit=False);dto=self.prepare()
        self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertEqual(dto['changed_ids'],[owner]);self.assertEqual(dto['review']['changed_files'],[name])
        self.assertEqual(packet_objects(dto)[owner][1],self.model.image[owner])
        self.assertEqual({row['name'] for row in dto['externals'] if row['action']==1},{key})

    def test_modules_of_two_owners_share_one_overlay_without_cross_binding(self):
        from crs_tools.changes import packet_builder
        owner,key,_=self.metadata_module_group(root_edit=False,owner_edit=False,with_common=True)
        commands=[];self.calls.clear()
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            dto=self.prepare()
        common=self.common_module_id
        self.assertEqual(commands,[('cf','overlay')]);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['changed_ids'],sorted([owner,common]))
        changed={row['name']:row['object_id'] for row in dto['externals'] if row['action']==1}
        self.assertEqual(changed,{key:owner,common+'.0':common})
        self.assertEqual({stream['name'] for _,streams in self.calls for stream in streams},{key,common+'.0'})
        for oid,(_,body,_) in packet_objects(dto).items():self.assertEqual(body,self.model.image[oid])

    def test_metadata_module_group_can_clear_an_existing_module(self):
        owner,key,name=self.metadata_module_group(root_edit=False,owner_edit=False,empty=True);dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[owner]);self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertIn(name,dto['review']['omitted_empty_files'])
        self.assertEqual({row['name'] for row in dto['externals'] if row['action']==1},{key})

    def test_unchanged_metadata_module_group_does_not_compile(self):
        self.metadata_module_group(root_edit=False,owner_edit=False,unchanged=True)
        commands=[]
        with record_compiler_changes(commands):
            dto=self.prepare()
        self.assertEqual(commands,[])
        self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_metadata_module_group_rejects_invalid_bsl_before_compiling(self):
        from crs_tools.runtime import resource_limits
        _,_,name=self.metadata_module_group();path=self.working/name
        for raw,exception,pattern in ((b'\xff',UnicodeDecodeError,''),(b'\0',ValueError,'without NUL'),(b'12345',ValueError,'module_bytes')):
            path.write_bytes(raw)
            commands=[]
            with self.subTest(raw=raw),resource_limits.scope(dict(module_bytes=4)),record_compiler_changes(commands):
                with self.assertRaisesRegex(exception,pattern):self.prepare()
                self.assertEqual(commands,[])

    def test_metadata_module_group_rechecks_module_input_before_assembly(self):
        from crs_tools.changes import packet_builder
        _,_,name=self.metadata_module_group();overlay=addressed_content.overlay;path=self.working/name
        def changed(*args,**kwargs):
            result=overlay(*args,**kwargs);path.write_bytes(path.read_bytes()+b'\n');return result
        with mock.patch.object(addressed_content,'overlay',side_effect=changed), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Changed input must not be sealed')):
            with self.assertRaisesRegex(ValueError,'target files changed'):self.prepare()

    def test_metadata_module_group_rejects_source_epoch_change_during_module_read(self):
        from crs_tools.changes import packet_builder
        _,key,_=self.metadata_module_group();fetch=self.model.fetch
        def changed(ids,streams):
            result=fetch(ids,streams)
            if any(row['name']==key for row in streams):result['repository_version_after']=str(uuid.uuid4())
            return result
        with mock.patch.object(self.model,'fetch',side_effect=changed), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Mixed source epochs')):
            with self.assertRaisesRegex(ValueError,'Repository changed'):self.prepare()

    def test_metadata_module_overlay_cannot_change_non_text_companions(self):
        from crs_tools.changes import module_commit
        from crs_tools.changes import packet_builder
        _,key,_=self.metadata_module_group()
        original=self.model.image[key];read_companions=module_commit.module_companions
        def companions(raw):
            return dict(extra=b'unknown companion') if raw==original else read_companions(raw)
        with mock.patch.object(module_commit,'module_companions',side_effect=companions), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Corrupt module must not be sealed')):
            with self.assertRaisesRegex(ValueError,'non-text module companions'):self.prepare()

    def test_unsupported_metadata_property_recompiles_whole_module_group(self):
        from crs_tools.changes import packet_builder
        from crs_tools.exports import export_coverage
        from crs_tools.changes import xml_compare
        owner,key,name=self.metadata_module_group();path=self.working/self.model.name
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        length=tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'CodeLength')
        length.text=str(int(length.text)+1);path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:dto=self.prepare()
        self.assertEqual(assemble.call_count,1);self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertEqual(dto['changed_ids'],sorted([owner,self.oid]))
        self.assertTrue(xml_compare.file_equal(name,(self.working/name).read_bytes(),export_coverage._module(packet_objects(dto)[owner][2][key]).encode('utf-8')))

    def embedded_module_group(self):
        owner=self.metadata_group();name='Catalogs/CRSAPI_TestCatalog/Commands/CRSAPI_EmbeddedCommand/Ext/CommandModule.bsl'
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text('// Тест недоступного исходного модуля\n',encoding='utf-8')
        tree=E.fromstring((self.working/self.model.name).read_bytes());q=self.model.inline.q
        command=next(row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command' and row.findtext(q+'Properties/'+q+'Name')=='CRSAPI_EmbeddedCommand')
        return owner,command.get('uuid')+'.2',target

    def test_readable_inline_module_is_included_in_a_metadata_group_despite_exporter_omission(self):
        from crs_tools.changes import packet_builder
        from crs_tools.exports import export_coverage
        from crs_tools.changes import xml_compare
        owner,key,target=self.embedded_module_group()
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:dto=self.prepare()
        self.assertEqual(assemble.call_count,1);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[key])
        self.assertTrue(xml_compare.file_equal(target.as_posix(),target.read_bytes(),export_coverage._module(packet_objects(dto)[owner][2][key]).encode('utf-8')))

    def test_unexportable_embedded_module_is_not_silently_omitted(self):
        from crs_tools.changes import packet_builder
        from crs_tools.exports import export_coverage
        _,key,_=self.embedded_module_group();source=self.model.image[key];read=export_coverage._module
        def unreadable(raw):return None if raw==source else read(raw)
        with mock.patch.object(export_coverage,'_module',side_effect=unreadable), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet from incomplete export')):
            with self.assertRaisesRegex(ValueError,'omitted native asset'):self.prepare()

    def metadata_form_group(self,*,two_forms=False,layout_edit=True,module_edit=True):
        forms=[next(key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))]
        if two_forms:
            oid,_=self.add_form();self.promote_locally(self.prepare());forms.append(oid)
        self.root_source();modules=[];layouts=[]
        for oid in forms:
            self.root_view.resources(oid,codec='ManagedForm')
            name=self.root_view.data['objects'][oid]['definition']['path'];layout=name[:-4]+'/Ext/Form.xml'
            for path in (name,layout):
                target=self.working/path;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((self.root_view.frozen/path).read_bytes())
            if layout_edit:
                target=self.working/layout;raw=target.read_bytes();self.assertIn(b'<AutoCommandBar',raw)
                target.write_bytes(raw.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
            if module_edit:
                module=layout[:-4]+'/Module.bsl';target=self.working/module;target.parent.mkdir(parents=True,exist_ok=True)
                # Explicit task template in an isolated BSL test fixture.
                target.write_text('// Тест смешанной группы форм\n',encoding='utf-8')
                modules.append(module)
            layouts.append(layout)
        return forms,layouts,modules

    def test_metadata_and_managed_form_group_uses_one_overlay_and_packet(self):
        from crs_tools.changes import packet_builder
        forms,layouts,_=self.metadata_form_group(module_edit=False);commands=[];self.calls.clear()
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble, \
                mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('No full bootstrap for forms')):
            dto=self.prepare()
        self.assertEqual(commands,[('cf','overlay')]);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['changed_ids'],sorted(forms));self.assertEqual(dto['review']['changed_files'],layouts)
        self.assertEqual({row['name'] for _,streams in self.calls for row in streams},{oid+'.0' for oid in forms})

    def test_metadata_group_rebuilds_form_attribute_and_keeps_configuration_edit(self):
        from crs_tools.changes import packet_builder
        from test_settings_storage import set_property

        forms,layouts,_=self.metadata_form_group(layout_edit=False,module_edit=False)
        form,=forms
        relative,=layouts
        path=self.working/relative
        text=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        q='{http://v8.1c.ru/8.3/xcf/logform}'
        attributes=tree.find(q+'Attributes')
        if attributes is None:attributes=E.SubElement(tree,q+'Attributes')
        attribute=E.SubElement(attributes,q+'Attribute',name='GroupFlag',id='100')
        E.SubElement(E.SubElement(attribute,q+'Type'),'{'+xml_namespaces.CORE+'}Type').text='xs:boolean'
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        authored=xml_namespaces.render(tree,text,scopes).encode('utf-8')
        path.write_bytes(authored)
        set_property(self.working/'Configuration.xml','Comment','CRS form attribute and root comment')

        commands=[]
        with record_compiler_changes(commands),mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            dto=self.prepare()
        self.assertLess(commands.index(('cf','overlay')),commands.index(('cf','bootstrap')))
        self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertEqual(dto['changed_ids'],sorted([self.oid,form]))
        self.assertEqual(dto['target_files'][relative],authored)
        _,body,streams=packet_objects(dto)[form]
        self.assertEqual(body,self.model.image[form])
        self.assertEqual(set(streams),{form+'.0'})

    def test_two_forms_and_embedded_modules_share_one_overlay_and_indexed_load(self):
        from crs_tools.changes import packet_builder
        forms,layouts,modules=self.metadata_form_group(two_forms=True);commands=[];self.calls.clear()
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble, \
                mock.patch.object(addressed_selection.Selection,'closure',side_effect=AssertionError('No full bootstrap for forms')):
            dto=self.prepare()
        self.assertEqual(commands,[('cf','overlay'),('cf','load')]);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['changed_ids'],sorted(forms));self.assertEqual(dto['review']['changed_files'],sorted(layouts+modules))
        self.assertEqual({row['name'] for _,streams in self.calls for row in streams},{oid+'.0' for oid in forms})
        for oid,(_,body,streams) in packet_objects(dto).items():
            self.assertEqual(body,self.model.image[oid]);self.assertEqual(set(streams),{oid+'.0'})

    def test_form_group_module_only_edit_uses_indexed_load_without_overlay(self):
        forms,_,modules=self.metadata_form_group(layout_edit=False);commands=[]
        with record_compiler_changes(commands):dto=self.prepare()
        self.assertEqual(commands,[('cf','load')]);self.assertEqual(dto['changed_ids'],forms)
        self.assertEqual(dto['review']['changed_files'],modules)
        self.assertEqual(packet_objects(dto)[forms[0]][1],self.model.image[forms[0]])

    def test_unchanged_form_group_does_not_compile(self):
        self.metadata_form_group(layout_edit=False,module_edit=False)
        commands=[]
        with record_compiler_changes(commands):
            dto=self.prepare()
        self.assertEqual(commands,[])
        self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_form_group_metadata_only_change_preserves_layout_version(self):
        forms,_,_=self.metadata_form_group(layout_edit=False,module_edit=False);oid=forms[0]
        name=self.root_view.data['objects'][oid]['definition']['path'];path=self.working/name
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'Comment').text='Addressed form metadata'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto=self.prepare()
        self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata');self.assertEqual(dto['changed_ids'],forms)
        self.assertEqual(dto['review']['changed_files'],[name]);self.assertTrue(all(row['action']==0 for row in dto['externals']))

    def test_existing_form_module_can_be_explicitly_cleared_in_a_group(self):
        self.metadata_form_group(layout_edit=False);self.promote_locally(self.prepare())
        forms,layouts,_=self.metadata_form_group(layout_edit=False,module_edit=False)
        name=layouts[0][:-4]+'/Module.bsl';path=self.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'')
        dto=self.prepare();self.assertEqual(dto['review']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertEqual(dto['changed_ids'],forms);self.assertIn(name,dto['review']['omitted_empty_files'])

    def test_omitted_form_module_is_cleared_even_when_the_whole_layout_is_unchanged(self):
        self.metadata_form_group(layout_edit=False);self.promote_locally(self.prepare())
        forms,layouts,_=self.metadata_form_group(layout_edit=False,module_edit=False)
        module=layouts[0][:-4]+'/Module.bsl';dto=self.prepare()
        self.assertTrue(dto['has_changes']);self.assertEqual(dto['changed_ids'],forms)
        self.assertIn(module,dto['review']['deleted_files']);self.assertIn(module,dto['source_files'])
        self.assertNotIn(module,dto['target_files'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[forms[0]+'.0'])

    def test_omitted_form_bundle_preserves_its_module_when_only_metadata_changes(self):
        self.metadata_form_group(layout_edit=False);self.promote_locally(self.prepare())
        forms,layouts,_=self.metadata_form_group(layout_edit=False,module_edit=False)
        (self.working/layouts[0]).unlink();oid=forms[0]
        path=self.working/self.root_view.data['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'Comment').text='Metadata only; keep bundle'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto=self.prepare()
        self.assertEqual(dto['changed_ids'],forms)
        self.assertTrue(all(row['action']==0 for row in dto['externals']));self.assertFalse(dto['review']['deleted_files'])

    def test_omitted_standalone_module_is_preserved_without_reading_it(self):
        owner,key,name=self.metadata_module_group(root_edit=False)
        (self.working/name).unlink();self.calls.clear();dto=self.prepare()
        self.assertEqual(dto['changed_ids'],[owner]);self.assertTrue(all(row['action']==0 for row in dto['externals']))
        self.assertNotIn(key,{row['name'] for _,streams in self.calls for row in streams})

    def test_layout_edit_retains_an_explicit_unchanged_nonempty_form_module(self):
        from crs_tools.exports import export_coverage
        self.metadata_form_group(layout_edit=False);self.promote_locally(self.prepare())
        forms,layouts,_=self.metadata_form_group(module_edit=False)
        module=layouts[0][:-4]+'/Module.bsl';raw=(self.root_view.frozen/module).read_bytes()
        path=self.working/module;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        commands=[]
        with record_compiler_changes(commands):dto=self.prepare()
        self.assertEqual(commands,[('cf','overlay')]);self.assertEqual(dto['review']['changed_files'],layouts)
        for oid,(_,_,streams) in packet_objects(dto).items():
            self.assertEqual(export_coverage._form_module(streams[oid+'.0']),raw.decode('utf-8-sig'))

    def test_ignored_form_module_load_falls_back_for_the_whole_group(self):
        from crs_tools.changes import packet_builder
        forms,_,_=self.metadata_form_group();execute=ibcmd_backend.Compiler.execute
        def ignore_module(driver,*args):
            if args[:2]==('cf','load'):
                Path(args[3]).write_bytes(Path(args[args.index('--base')+1]).read_bytes());return
            return execute(driver,*args)
        with mock.patch.object(ibcmd_backend.Compiler,'execute',ignore_module), \
                mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            dto=self.prepare()
        self.assertEqual(dto['changed_ids'],forms);self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertIn(self.oid,dto['review']['preserved_body_ids'])

    def test_unchanged_parent_body_is_retained_during_child_metadata_bootstrap(self):
        owner,_,_=self.metadata_module_group(root_edit=False);path=self.working/self.model.name
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        length=tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'CodeLength')
        length.text=str(int(length.text)+1);path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.prepare();self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertEqual(dto['changed_ids'],[owner]);self.assertEqual(set(packet_objects(dto)),{owner})
        self.assertIn(self.oid,dto['review']['preserved_body_ids'])

    def test_metadata_group_noop_does_not_compile_or_build_a_packet(self):
        from crs_tools.changes import packet_builder
        self.metadata_group(root_edit=False,owner_edit=False)
        commands=[]
        with record_compiler_changes(commands), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet for noop')):
            dto=self.prepare()
        self.assertEqual(commands,[])
        self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_one_unsupported_overlay_property_recompiles_the_whole_group(self):
        from crs_tools.changes import packet_builder
        owner=self.metadata_group(bootstrap=True)
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:dto=self.prepare()
        self.assertEqual(assemble.call_count,1);self.assertEqual(dto['changed_ids'],sorted([self.oid,owner]))
        self.assertEqual(dto['version_code'],'9.8.7');self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertIn('CodeLength',dto['review']['diff'])

    def test_metadata_group_rejects_a_version_change_while_reading_another_owner(self):
        from crs_tools.changes import packet_builder
        owner=self.metadata_group();fetch=self.model.fetch
        def changed(ids,streams):
            result=fetch(ids,streams)
            if owner in ids:result['repository_version_after']=str(uuid.uuid4())
            return result
        with mock.patch.object(self.model,'fetch',side_effect=changed), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No partial group packet')):
            with self.assertRaisesRegex(ValueError,'Repository changed'):self.prepare()

    def test_metadata_group_rechecks_the_other_input_file_before_assembly(self):
        from crs_tools.changes import packet_builder
        self.metadata_group();owner=self.working/self.model.name;overlay=addressed_content.overlay
        def changed(*args,**kwargs):
            result=overlay(*args,**kwargs);owner.write_bytes(owner.read_bytes()+b'\n');return result
        with mock.patch.object(addressed_content,'overlay',side_effect=changed), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No partial group packet')):
            with self.assertRaisesRegex(ValueError,'target files changed'):self.prepare()

    def test_unchanged_whole_root_is_noop(self):
        self.root_source();dto=self.prepare()
        self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_unchanged_root_does_not_hide_unowned_input_files(self):
        self.root_source();(self.working/'unexpected.txt').write_bytes(b'not metadata')
        with self.assertRaisesRegex(ValueError,'New partial files'):self.prepare()

    def test_catalog_rename_keeps_uuid_and_unread_modules(self):
        root=self.root_source();name=self.case.original[self.model.name].decode('utf-8-sig');q=self.model.inline.q
        old=E.fromstring(name)[0].findtext(q+'Properties/'+q+'Name');new='AddressedRenamedCatalog'
        path=self.working/('Catalogs/'+new+'.xml');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(name.replace(old,new),encoding='utf-8')
        root.write_text(root.read_text(encoding='utf-8-sig').replace('>'+old+'<','>'+new+'<'),encoding='utf-8')
        dto=self.prepare();self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        sent=packet_objects(dto);self.assertIn(self.model.oid,sent)
        self.assertEqual(native.val(sent[self.model.oid][0][0][9]),new)
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==self.model.oid))

    def test_clean_obsolete_copy_does_not_duplicate_a_renamed_catalog(self):
        self.test_catalog_rename_keeps_uuid_and_unread_modules()
        old=self.working/self.model.name;old.write_bytes(self.case.original[self.model.name])
        dto=self.prepare();self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertNotIn(self.model.name,dto['target_files']);self.assertIn(self.model.name,dto['review']['deleted_files'])

    def rename_owner_with_form(self):
        # The historical metadata-only fixture omits descriptors. Model the
        # complete snapshot's native class/name descriptor before creating a
        # descendant whose protocol prefix must follow the owner's rename.
        m=self.case.objects[self.oid][0];m[15]=native.atom(native.val(m[2])+'.'+native.val(m[9]),True)
        self.case.fixture['context']=context(self.case.objects);self.case.sources['context']=self.case.fixture['context']
        form,_=self.add_form();created=self.prepare();self.promote_locally(created)
        root=self.root_source();q=self.model.inline.q
        old=E.fromstring(created['target_files'][self.model.name])[0].findtext(q+'Properties/'+q+'Name');new='AddressedRenamedOwner'
        for name,raw in created['target_files'].items():
            target=self.working/name.replace('/'+old,'/'+new,1);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(raw.decode('utf-8-sig').replace(old,new).encode('utf-8') if name.endswith('.xml') else raw)
        root.write_text(root.read_text(encoding='utf-8-sig').replace('>'+old+'<','>'+new+'<'),encoding='utf-8')
        return form,new

    def test_owner_rename_updates_descendant_descriptors_and_keeps_layout_version(self):
        form,name=self.rename_owner_with_form();dto=self.prepare();sent=packet_objects(dto)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertTrue({form,self.model.oid}<=set(dto['changed_ids']),
            (dto['changed_ids'],[(key,native.val(row[0][9]),native.val(row[0][15])) for key,row in self.case.objects.items() if key in (form,self.model.oid)]))
        self.assertIn(name,native.val(sent[form][0][0][15]))
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==form))
        self.assertIn(self.model.name,dto['source_files']);self.assertIn(self.model.name,dto['review']['deleted_files'])

    def test_root_owned_catalog_and_form_keep_binding_after_catalog_rename(self):
        from crs_tools.changes import commit_artifacts

        form,name=self.rename_owner_with_form()
        catalog=self.model.oid
        positions={}
        for oid in (catalog,form):
            header=self.case.objects[oid][0]
            positions[oid]=int(native.val(header[10]))+100
            header[4]=native.atom(self.oid);header[10]=native.atom(positions[oid])
        self.case.fixture['context']=self.case.sources['context']=context(self.case.objects)
        dto=self.prepare();sent=packet_objects(dto)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(set(dto['review']['relocated_ids']),{catalog,form})
        self.assertEqual(dto['review']['position_ids'],[])
        for oid,parent in ((catalog,self.oid),(form,catalog)):
            docs,body,payloads=sent[oid]
            self.assertIn(name,native.val(docs[0][15]))
            self.assertEqual((native.val(docs[0][3]),native.val(docs[0][4])),(parent,self.oid))
            self.assertEqual(int(native.val(docs[0][10])),positions[oid])
            self.assertFalse(payloads)
            source=self.case.objects[oid][0]
            self.assertEqual(native.val(docs[0][9]),name if oid==catalog else native.val(source[9]))
            streams={native.val(key):self.model.image[native.val(key)] for key in source[11][1::2]}
            proof=next(row for row in dto['verification'] if row['id']==oid)
            commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,source_docs(docs),body,streams)),oid,proof)

    def test_owned_form_rename_keeps_uuid_parent_and_native_stream_version(self):
        form,path=self.add_form();created=self.prepare();self.promote_locally(created)
        for name,raw in created['target_files'].items():
            if name==self.model.name:continue
            target=self.working/name.replace('/AddressedForm','/RenamedAddressedForm')
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(raw.replace(b'AddressedForm',b'RenamedAddressedForm') if name.endswith('.xml') else raw)
            (self.working/name).unlink()
        parent=self.working/self.model.name
        parent.write_text(parent.read_text(encoding='utf-8-sig').replace('>AddressedForm<','>RenamedAddressedForm<'),encoding='utf-8')
        dto=self.prepare();sent=packet_objects(dto);m=sent[form][0][0]
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertEqual(native.val(m[3]),self.oid)
        self.assertEqual(native.val(m[9]),'RenamedAddressedForm');self.assertTrue(native.val(m[15]).endswith('.RenamedAddressedForm'))
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==form))
        self.assertIn(path.relative_to(self.working).as_posix(),dto['review']['deleted_files'])

    def form_reference_request(self, *, main=False, explicit_layout=True, type_name=None):
        form=next(key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        m=self.case.objects[form][0];sources=dict(self.case.sources,description=dict(id=form,class_id=native.val(m[2]),
            parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        fetched=self.model.fetch([form,native.val(m[3]),self.oid],[dict(owner_id=form,name=native.val(key)) for key in m[11][1::2]])
        sources['snapshots']=list(fetched['snapshots'].values())
        directory=self.case.work/('target-'+form);path=directory/'CommonForms/CRSAPI_StartPage/Ext/Form.xml'
        text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        q='{http://v8.1c.ru/8.3/xcf/logform}';v8='{http://v8.1c.ru/8.1/data/core}'
        if explicit_layout:
            opening=E.Element(q+'WindowOpeningMode');opening.text='DontBlock';tree.insert(0,opening)
            group=E.Element(q+'Group');group.text='Vertical';tree.insert(1,group)
        attributes=tree.find(q+'Attributes')
        if attributes is None:attributes=E.SubElement(tree,q+'Attributes')
        attribute=E.SubElement(attributes,q+'Attribute',dict(name='AddressedReference',id='100'))
        kind=E.SubElement(attribute,q+'Type')
        category='CatalogObject' if main else 'CatalogRef'
        E.SubElement(kind,v8+'Type').text=type_name or 'cfg:'+category+'.'+native.val(self.case.objects[self.oid][0][9])
        if main:
            E.SubElement(attribute,q+'MainAttribute').text='true'
            option=E.Element(q+'UseForFoldersAndItems');option.text='Items';tree.insert(2,option)
        tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        if type_name=='xs:boolean':tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        return dict(self.request,object_id=form,expected_version=int(native.val(m[5])),sources=sources,directory=str(directory)),form

    def test_existing_form_reference_type_uses_shared_dependency_binding(self):
        request,form=self.form_reference_request();dto=object_commit.prepare(request,fetcher=self.model.fetch)
        self.assertEqual(dto['changed_ids'],[form]);proof=dto['verification'][0]
        self.assertIn(self.oid,proof['relations']);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[form+'.0'])

    def test_existing_prefixed_form_rebuild_preserves_omitted_layout_properties(self):
        request,form=self.form_reference_request(explicit_layout=False)
        dto=object_commit.prepare(request,fetcher=self.model.fetch)
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(dto['verification'][0]['relations'][self.oid],1)
        _,body,streams=packet_objects(dto)[form]
        self.assertEqual(body,self.model.image[form])
        self.assertEqual(set(streams),{form+'.0'})

    def test_existing_form_attribute_rebuilds_after_overlay_drops_the_field(self):
        from crs_tools.changes import packet_builder

        request,form=self.form_reference_request(explicit_layout=False,type_name='xs:boolean')
        relative='CommonForms/CRSAPI_StartPage/Ext/Form.xml'
        path=Path(request['directory'])/relative
        authored=path.read_bytes()
        commands=[]
        with record_compiler_changes(commands),mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            dto=object_commit.prepare(request,fetcher=self.model.fetch)
        self.assertEqual([command for command in commands if command==('cf','bootstrap')],[('cf','bootstrap')])
        self.assertLess(commands.index(('cf','overlay')),commands.index(('cf','bootstrap')))
        self.assertEqual(assemble.call_count,1)
        self.assertEqual(dto['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(dto['target_files'][relative],authored)
        self.assertEqual(path.read_bytes(),authored)
        _,body,streams=packet_objects(dto)[form]
        self.assertEqual(body,self.model.image[form])
        self.assertEqual(set(streams),{form+'.0'})

    def test_existing_form_overlay_keeps_other_reverse_mismatches_as_errors(self):
        request,_=self.form_reference_request(explicit_layout=False,type_name='xs:boolean')
        compare=addressed_content.matches_addressed_export

        def nonmatching_definition(path,*args,**kwargs):
            if path.endswith('/CRSAPI_StartPage.xml'):return False
            return compare(path,*args,**kwargs)

        with mock.patch.object(addressed_content,'matches_addressed_export',nonmatching_definition), \
                mock.patch.object(object_lifecycle,'prepare',side_effect=AssertionError('Unexpected addressed rebuild')):
            with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                object_commit.prepare(request,fetcher=self.model.fetch)

    def test_addressed_form_main_type_uses_the_referenced_object(self):
        request,form=self.form_reference_request(main=True)
        dto=object_commit.prepare(request,fetcher=self.model.fetch)
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(dto['verification'][0]['relations'][self.oid],1)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[form+'.0'])

    def test_unrelated_opaque_relation_is_retained_without_reading_its_body(self):
        form=next(key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        other=next(key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('ExchangePlan'))
        m=self.case.objects[form][0];relations=native.metadata_relations(m[14]);relations[other]=0
        m[14]=[native.atom(len(relations))]+[native.atom(key) for key in relations]+[native.atom(flag) for flag in relations.values()]
        self.case.fixture['context']=context(self.case.objects);self.case.sources['context']=self.case.fixture['context']
        request,form=self.form_reference_request();dto=object_commit.prepare(request,fetcher=self.model.fetch)
        self.assertEqual(dto['verification'][0]['relations'][other],0)
        self.assertTrue(all(other not in ids for ids,_ in self.calls))

    def existing_form_reference(self):
        request,form=self.form_reference_request();dto=object_commit.prepare(request,fetcher=self.model.fetch)
        catalog=self.oid;self.oid=form;self.request=request;self.case.sources=request['sources'];self.working=Path(request['directory'])
        self.promote_locally(dto)
        return catalog,self.working/'CommonForms/CRSAPI_StartPage/Ext/Form.xml'

    def test_removing_form_reference_drops_the_old_managed_relation(self):
        catalog,path=self.existing_form_reference();text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        kind=tree.find('.//{http://v8.1c.ru/8.1/data/core}Type');kind.text='xs:boolean'
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto=self.prepare();self.assertNotIn(catalog,dto['verification'][0]['relations'])

    def test_changing_form_reference_replaces_its_managed_relation(self):
        catalog,path=self.existing_form_reference();document=next(key for key,row in self.case.objects.items()
            if native.val(row[0][2])==metadata_identifiers.class_id('Document'))
        text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        kind=tree.find('.//{http://v8.1c.ru/8.1/data/core}Type');kind.text='cfg:DocumentRef.'+native.val(self.case.objects[document][0][9])
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto=self.prepare();relations=dto['verification'][0]['relations']
        self.assertIn(document,relations);self.assertNotIn(catalog,relations)

    def remove_form(self,path):
        owner=self.working/self.model.name;text=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);q=self.model.inline.q
        children=tree[0].find(q+'ChildObjects');children[:]=[node for node in children if node.tag!=q+'Form']
        owner.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for file in [path,*path.with_suffix('').rglob('*')]:
            if file.is_file():file.unlink()

    def test_delete_created_form_by_changing_only_parent_collection(self):
        oid,path=self.add_form();created=self.prepare();self.promote_locally(created)
        self.remove_form(path)
        dto=self.prepare();self.assertEqual(dto['removed_ids'],[oid]);self.assertEqual(set(packet_objects(dto)),{self.oid})

    def test_delete_root_owned_form_updates_retained_root_owned_catalog(self):
        from crs_tools.repository import metadata_context

        form,path=self.add_form();self.promote_locally(self.prepare())
        owner=self.oid
        root=native.val(self.case.objects[owner][0][3])
        self.remove_form(path)
        def set_service_owner(service_owner):
            self.case.objects[form][0][4]=native.atom(service_owner)
            self.model.set_repository_owner(root)
            self.case.sources['snapshots']=[]
        set_service_owner(str(uuid.uuid4()))
        with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
            self.prepare()
        set_service_owner(root)
        dto=self.prepare()

        self.assertEqual(dto['removed_ids'],[form]);self.assertEqual(dto['changed_ids'],[owner])
        sent=packet_objects(dto);self.assertEqual(set(sent),{owner})
        docs=sent[owner][0]
        self.assertNotIn(form,dict(metadata_context.children(docs[0])))
        self.assertNotIn(form,native.metadata_relations(docs[0][14]))
        removed=next(row for row in dto['source_descriptions'] if row['id']==form)
        self.assertEqual((removed['parent_id'],removed['owner_id']),(owner,root))
        self.assertEqual(next(row['owner_id'] for row in dto['descriptions'] if row['id']==owner),root)

    def test_delete_created_catalog_keeps_other_root_objects(self):
        oid,path=self.add_catalog();created=self.prepare();self.promote_locally(created)
        root=self.working/'Configuration.xml';text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text);q=self.model.inline.q
        children=tree[0].find(q+'ChildObjects');children[:]=[node for node in children if not (node.tag==q+'Catalog' and node.text=='AddressedCatalog')]
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8');path.unlink()
        dto=self.prepare();self.assertEqual(dto['removed_ids'],[oid]);self.assertEqual(set(packet_objects(dto)),{self.oid})

    def test_root_creation_through_agent_uses_metadata_graph_and_body_only_sources(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object
        oid,_=self.add_catalog();calls=[];output=self.case.work/'prepared-root';output.mkdir()
        check=dict(description=self.case.sources['description'],repository_version=self.case.sources['repository_version'],repository_id=self.case.sources['repository_id'])
        def read(params):
            calls.append(params);self.assertIn('snapshot_ids',params)
            return self.model.fetch(params['snapshot_ids'],params['streams'])
        result=agent_object.prepare(dict(object_id=self.oid,expected_version=self.request['expected_version'],directory=str(self.working),output_directory=str(output)),
            dict(platform=self.request['platform'],ibcmd=self.request['executable'],url='tcp://127.0.0.1:1/fixture'),read,lambda _:check)
        from crs_tools.changes import commit_artifacts
        self.assertEqual(commit_artifacts.artifact(output)['packet']['new_ids'],[oid])
        self.assertTrue(result['addressed']);self.assertTrue(any(row['snapshot_ids']==[] for row in calls))

    def test_whole_root_overlay_is_sealed_by_the_common_agent_without_other_bodies(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object;from crs_tools.changes import commit_artifacts
        root=self.root_source();text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(self.model.inline.q+'Properties/'+self.model.inline.q+'Version').text='9.8.7'
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        calls=[];output=self.case.work/'prepared-overlay';output.mkdir()
        check=dict(description=self.case.sources['description'],repository_version=self.case.sources['repository_version'],repository_id=self.case.sources['repository_id'])
        allowed={self.oid}|{key for key,row in self.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Language')}
        def read(params):
            calls.append(params);self.assertIn('snapshot_ids',params)
            self.assertFalse(params['streams']);self.assertLessEqual(set(params['snapshot_ids']),allowed)
            return self.model.fetch(params['snapshot_ids'],params['streams'])
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('A complete CF must not be read')):
            result=agent_object.prepare(dict(object_id=self.oid,expected_version=self.request['expected_version'],directory=str(self.working),output_directory=str(output)),
                dict(platform=self.request['platform'],ibcmd=self.request['executable'],url='tcp://127.0.0.1:1/fixture'),read,lambda _:check)
        saved=commit_artifacts.artifact(output)
        self.assertEqual(saved['packet']['changed_ids'],[self.oid]);self.assertEqual(saved['packet']['version_code'],'9.8.7')
        self.assertTrue(saved['packet']['version_code_resolved'])
        self.assertEqual(result['plan']['compiler'],'ibcmd-overlay-addressed-metadata')
        self.assertFalse(result['captured'] or result['committed']);self.assertEqual(calls[0],dict(snapshot_ids=[],streams=[]))

    def test_metadata_group_with_an_unchanged_parent_is_sealed_and_readback_verified(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object;from crs_tools.changes import commit_artifacts
        owner=self.metadata_group(root_edit=False);output=self.case.work/'prepared-metadata-group';output.mkdir()
        check=dict(description=self.case.sources['description'],repository_version=self.case.sources['repository_version'],repository_id=self.case.sources['repository_id'])
        def read(params):
            self.assertIn('snapshot_ids',params);self.assertFalse(params['streams'])
            return self.model.fetch(params['snapshot_ids'],params['streams'])
        result=agent_object.prepare(dict(object_id=self.oid,expected_version=self.request['expected_version'],directory=str(self.working),output_directory=str(output)),
            dict(platform=self.request['platform'],ibcmd=self.request['executable'],url='tcp://127.0.0.1:1/fixture'),read,lambda _:check)
        saved=commit_artifacts.artifact(output)
        self.assertEqual(saved['packet']['changed_ids'],[owner]);self.assertEqual([row['id'] for row in saved['sources']],[owner])
        self.assertEqual(set(result['plan']['changed_files']),{self.model.name})
        self.assert_saved_readback(output,saved)

    def test_mixed_metadata_module_group_is_sealed_and_readback_verified(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object;from crs_tools.changes import commit_artifacts
        owner,key,name=self.metadata_module_group(root_edit=False,owner_edit=False)
        output=self.case.work/'prepared-mixed-group';output.mkdir();streams=[]
        check=dict(description=self.case.sources['description'],repository_version=self.case.sources['repository_version'],repository_id=self.case.sources['repository_id'])
        def read(params):
            streams.extend(row['name'] for row in params['streams'])
            return self.model.fetch(params['snapshot_ids'],params['streams'])
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            result=agent_object.prepare(dict(object_id=self.oid,expected_version=self.request['expected_version'],directory=str(self.working),output_directory=str(output)),
                dict(platform=self.request['platform'],ibcmd=self.request['executable'],url='tcp://127.0.0.1:1/fixture'),read,lambda _:check)
        saved=commit_artifacts.artifact(output)
        self.assertEqual(saved['packet']['changed_ids'],[owner]);self.assertEqual([row['id'] for row in saved['sources']],[owner])
        self.assertEqual(result['plan']['changed_files'],[name]);self.assertEqual(set(streams),{key})
        self.assertFalse(result['captured'] or result['committed']);self.assert_saved_readback(output,saved)

    def test_form_group_is_sealed_by_the_public_agent_and_readback_verified(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));from crs_tools.agent import objects as agent_object;from crs_tools.changes import commit_artifacts
        forms,layouts,modules=self.metadata_form_group(two_forms=True);output=self.case.work/'prepared-form-group';output.mkdir();streams=[]
        check=dict(description=self.case.sources['description'],repository_version=self.case.sources['repository_version'],repository_id=self.case.sources['repository_id'])
        def read(params):
            streams.extend(row['name'] for row in params['streams'])
            return self.model.fetch(params['snapshot_ids'],params['streams'])
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            result=agent_object.prepare(dict(object_id=self.oid,expected_version=self.request['expected_version'],directory=str(self.working),output_directory=str(output)),
                dict(platform=self.request['platform'],ibcmd=self.request['executable'],url='tcp://127.0.0.1:1/fixture'),read,lambda _:check)
        saved=commit_artifacts.artifact(output)
        self.assertEqual(saved['packet']['changed_ids'],sorted(forms));self.assertEqual({row['id'] for row in saved['sources']},set(forms))
        self.assertEqual(result['plan']['changed_files'],sorted(layouts+modules));self.assertEqual(set(streams),{oid+'.0' for oid in forms})
        self.assertFalse(result['captured'] or result['committed']);self.assert_saved_readback(output,saved)

    def assert_saved_readback(self,output,saved):
        from crs_tools.changes import commit_artifacts
        packet=dict(data=base64.b64encode((output/'packet.bin').read_bytes()).decode())
        for oid,(docs,body,streams) in packet_objects(packet).items():
            source=source_docs(docs)
            available={**self.model.image,**streams}
            all_streams={native.val(key):available[native.val(key)] for key in source[0][11][1::2]}
            proof=next(row for row in saved['packet']['verification'] if row['id']==oid)
            commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,source,body,all_streams)),oid,proof)

    def test_cannot_delete_a_catalog_with_retained_native_references(self):
        root=self.root_source();q=self.model.inline.q;text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        name=native.val(self.case.objects[self.model.oid][0][9]);children=tree[0].find(q+'ChildObjects')
        children[:]=[node for node in children if not (node.tag==q+'Catalog' and node.text==name)]
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for service_owner in (native.ZERO,self.oid):
            self.case.objects[self.model.oid][0][4]=native.atom(service_owner)
            self.case.fixture['context']=self.case.sources['context']=context(self.case.objects)
            with self.subTest(bound=service_owner!=native.ZERO),self.assertRaisesRegex(ValueError,'references deleted metadata'):
                self.prepare()

    def test_lifecycle_preserves_explicit_descriptor_crc_bytes(self):
        self.add_form();m=self.case.objects[self.oid][0]
        original=uuid.UUID(native.val(m[7])).bytes_le.hex()+'11223344';local=uuid.UUID(native.val(m[8])).bytes_le.hex()+'55667788'
        self.case.sources['description'].update(original=original,local=local)
        dto=self.prepare();row=next(row for row in dto['source_descriptions'] if row['id']==self.oid)
        self.assertEqual(row['original'],original);self.assertEqual(row['local'],local)

    def test_unchanged_explicit_root_asset_keeps_its_version_reference(self):
        self.add_catalog();paths,_=object_resources.source_map(self.root_view,self.oid)
        name='Ext/HomePageWorkArea.xml';key=paths[name]
        object_resources.read_source(self.root_view,self.oid,{key})
        path=self.working/name;path.parent.mkdir(parents=True);path.write_bytes((self.root_view.frozen/name).read_bytes())
        dto=self.prepare();stream=next(row for row in dto['externals'] if row['name']==key)
        self.assertEqual(stream['action'],0)

    def test_unknown_properties_of_requested_new_form_asset_reject_the_packet(self):
        from crs_tools.exports import object_xml_changes
        oid,_=self.add_form();execute=object_xml_changes.subprocess.run
        def opaque(args,**kwargs):
            result=execute(args,**kwargs)
            if 'mssql-dump-config' in args and any('.Form.AddressedForm' in str(value) for value in args):
                data=json.loads(result.stdout);coverage=data['tables'][0]['source_assets']
                coverage['opaque_property_count']=1;coverage['affected_assets']=[dict(source_row_id=oid+'.0',code='source_asset.property.unsupported')]
                return subprocess.CompletedProcess(args,result.returncode,json.dumps(data).encode(),result.stderr)
            return result
        with mock.patch.object(object_xml_changes.subprocess,'run',opaque):
            with self.assertRaisesRegex(ValueError,'unsupported properties'):self.prepare()


if __name__=='__main__':unittest.main()
