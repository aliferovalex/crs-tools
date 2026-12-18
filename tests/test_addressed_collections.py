"""Addressed constructor edits retain unneeded native children without a CF."""
import os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_collections
from crs_tools.changes import object_bootstrap
from crs_tools.exports import object_xml_changes
from crs_tools.formats import xml_namespaces
import test_object_lifecycle as fixture
from test_partial_structure_preparation import packet_objects,source_docs
from test_repository_cache import snapshot


class FileOwnershipTests(unittest.TestCase):
    def test_stored_children_are_context_but_inline_modules_and_unknown_files_remain_visible(self):
        raw=('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><Catalog uuid="11111111-1111-4111-8111-111111111111">'
            '<Properties><Name>Items</Name></Properties><ChildObjects><Form>Main</Form><Template>Print</Template>'
            '<Command uuid="22222222-2222-4222-8222-222222222222"><Properties><Name>Go</Name></Properties></Command>'
            '</ChildObjects></Catalog></MetaDataObject>').encode()
        files={'Catalogs/Items.xml':raw,'Catalogs/Items/Forms/Main.xml':b'<Child/>',
            'Catalogs/Items/Forms/Main/Ext/Form.xml':b'<Form/>','Catalogs/Items/Templates/Print.xml':b'<Child/>',
            'Catalogs/Items/Templates/Print/Ext/Template.txt':b'template',
            'Catalogs/Items/Commands/Go/Ext/CommandModule.bsl':b'fixture',
            'Catalogs/Items/Forms/Main2.xml':b'<Other/>','Foreign.xml':b'<Other/>'}
        result=object_xml_changes.owned_files(files,'11111111-1111-4111-8111-111111111111')
        self.assertEqual(set(result),{'Catalogs/Items.xml','Catalogs/Items/Commands/Go/Ext/CommandModule.bsl',
            'Catalogs/Items/Forms/Main2.xml','Foreign.xml'})


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedCollectionTests(unittest.TestCase):
    def setUp(self):
        self.life=fixture.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)

    def referenced_form(self):
        life=self.life;form,form_path=life.add_form();q=life.model.inline.q
        owner=life.working/life.model.name;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        properties=tree[0].find(q+'Properties');name=properties.findtext(q+'Name')
        properties.find(q+'DefaultObjectForm').text='Catalog.'+name+'.Form.AddressedForm'
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        created=life.prepare();life.promote_locally(created)
        prefix=form_path.relative_to(life.working).with_suffix('').as_posix()
        self.native_preserved={name:raw for name,raw in created['target_files'].items() if name==prefix+'.xml' or name.startswith(prefix+'/')}
        for path in list(life.working.rglob('*')):
            if path.is_file() and path!=owner:path.unlink()
        return form,form_path,owner

    def test_referenced_unchanged_form_needs_its_declaration_but_not_its_layout(self):
        life=self.life;form,_,owner=self.referenced_form();q=life.model.inline.q
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(q+'Properties/'+q+'CodeLength').text='12'
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        fetch=life.model.fetch;life.calls.clear()
        def bounded(ids,streams):
            self.assertFalse(any(row['owner_id']==form for row in streams),'Unchanged referenced form layout was requested')
            return fetch(ids,streams)
        with mock.patch.object(life.model,'fetch',side_effect=bounded),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=life.prepare()
        self.assertIn(form,result['review']['compilation_context']['object_ids'])
        self.assertNotIn(form+'.0',result['review']['compilation_context']['stream_names'])
        self.assertEqual(result['changed_ids'],[life.oid])
        self.assertNotIn(form,packet_objects(result))

    def test_direct_bootstrap_reference_keeps_the_whole_source_form_without_its_layout(self):
        life=self.life;form,_,owner=self.referenced_form()
        objects=life.case.objects;image=life.model.image
        life.case.sources['descriptions']={key:dict(class_id=native.val(docs[0][2]),parent_id=native.val(docs[0][3]),name=native.val(docs[0][9])) for key,docs in objects.items()}
        life.case.sources['snapshots']=[snapshot(key,docs,image[key],
            {native.val(name):image[native.val(name)] for name in docs[0][11][1::2]} if key==life.oid else {}) for key,docs in objects.items()]
        original=object_xml_changes.owned_files(object_xml_changes.export(Path(life.request['executable']),life.request['platform'],life.case.sources,life.oid,
            life.case.work/'direct-reference-source',verify_form_owner=True),life.oid)
        for name,raw in original.items():
            path=life.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        life.model.inline.add_attribute();fetch=life.model.fetch;life.calls.clear()
        def bounded(ids,streams):
            self.assertFalse(any(row['owner_id']==form for row in streams),'Referenced form layout requested')
            return fetch(ids,streams)
        with mock.patch.object(life.model,'fetch',side_effect=bounded),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=life.prepare()
        self.assertEqual(result['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertIn(form,result['review']['compilation_context']['object_ids'])
        self.assertNotIn(form+'.0',result['review']['compilation_context']['stream_names'])
        self.assertEqual(result['changed_ids'],[life.oid]);self.assertNotIn(form,packet_objects(result))

    def add_second_form(self,*,prepend=False,replace=False):
        life=self.life;form,form_path,owner=self.referenced_form();q=life.model.inline.q
        source_path=form_path.relative_to(life.working).as_posix();raw=self.native_preserved[source_path].decode('utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);new=str(uuid.uuid4());tree[0].set('uuid',new)
        name='AddressedForm' if replace else 'AnotherForm'
        tree[0].find(q+'Properties/'+q+'Name').text=name
        target=form_path.with_name(name+'.xml');target.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        layout=target.with_suffix('')/'Ext/Form.xml';layout.parent.mkdir(parents=True,exist_ok=True)
        layout.write_bytes(self.native_preserved[source_path[:-4]+'/Ext/Form.xml'])
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        from xml.etree import ElementTree as E
        children=tree[0].find(q+'ChildObjects')
        if not replace:
            item=E.Element(q+'Form');item.text=name
            if prepend:children.insert(next(i for i,node in enumerate(children) if node.tag==q+'Form'),item)
            else:children.append(item)
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        fetch=life.model.fetch;life.calls.clear()
        def bounded(ids,streams):
            self.assertFalse(any(row['owner_id']==form for row in streams),'Retained form layout requested')
            self.assertNotIn(new,ids,'New form was read from the repository')
            return fetch(ids,streams)
        with mock.patch.object(life.model,'fetch',side_effect=bounded),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=life.prepare()
        self.assertEqual(result['new_ids'],[new]);self.assertEqual(set(result['changed_ids']),{life.oid,form} if prepend else {life.oid})
        self.assertEqual(result['removed_ids'],[form] if replace else [])
        self.assertNotIn(form+'.0',result['review']['compilation_context']['stream_names'])
        self.assertEqual(set(packet_objects(result)),{life.oid,new,form} if prepend else {life.oid,new})
        if replace:self.native_preserved={}
        return result

    def test_adding_a_form_does_not_read_the_existing_form_layout_in_the_same_collection(self):
        self.add_second_form()

    def test_prepend_form_updates_the_existing_form_position_without_its_layout(self):
        result=self.add_second_form(prepend=True);sent=packet_objects(result)
        existing=result['review']['position_ids'];self.assertEqual(len(existing),1)
        self.assertEqual(sent[existing[0]][1],self.life.model.image[existing[0]]);self.assertFalse(sent[existing[0]][2])
        self.assertEqual(int(native.val(sent[result['new_ids'][0]][0][0][10])),0)
        self.assertEqual(int(native.val(sent[existing[0]][0][0][10])),1)

    def test_addressed_move_replaces_retired_form_without_reading_retired_layout(self):
        life=self.life;created=self.add_second_form()
        kept,=created['new_ids']
        life.promote_locally(created)
        source=next(life.working.rglob('AnotherForm.xml'))
        dest=source.with_name('AddressedForm.xml')
        dest.write_bytes(source.read_bytes().replace(b'AnotherForm',b'AddressedForm'))
        source.unlink()
        layout=source.with_suffix('')/'Ext/Form.xml'
        target=dest.with_suffix('')/'Ext/Form.xml'
        target.parent.mkdir(exist_ok=True,parents=True)
        layout.rename(target)
        owner=life.working/life.model.name
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(life.model.inline.q+'ChildObjects')
        children.remove(next(node for node in children if node.text=='AnotherForm'))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        result=life.prepare();review=result['review']
        removed,=result['removed_ids']
        self.assertFalse(packet_objects(result)[kept][2])
        self.assertNotIn(removed+'.0',review['compilation_context']['stream_names'])
        name=dest.relative_to(life.working).as_posix()
        self.assertEqual(review['reoccupied_paths'],[name])
        self.assertIn('deleted file '+name+'\n',review['diff'])
        self.assertEqual(review['file_moves'][name]['previous_path'],source.relative_to(life.working).as_posix())
        self.assertFalse(review['file_moves'][target.relative_to(life.working).as_posix()]['content_changed'])

    def test_same_named_form_with_new_uuid_is_a_whole_replacement(self):
        result=self.add_second_form(replace=True);new=result['new_ids'][0]
        self.assertIn(new+'.0',packet_objects(result)[new][2])
        review=result['review']
        declaration,=(name for name in review['changed_files'] if name.endswith('/AddressedForm.xml'))
        self.assertEqual(review['replaced_paths'],[declaration])
        self.assertIn('deleted file '+declaration+'\n',review['diff'])
        self.assertIn('added file '+declaration+'\n',review['diff'])
        self.assertNotIn('deleted file '+declaration[:-4]+'/Ext/Form.xml',review['diff'])
        self.assertFalse(review['deleted_files'])
        proof=next(row for row in result['verification'] if row['id']==self.life.oid)
        self.assertNotIn(result['removed_ids'][0],proof['relations']);self.assertIn(new,proof['relations'])

    def common_form_replacement(self,*,submit_homepage=True):
        import test_object_resources as resources_fixture
        life=self.life;life.root_source();root=life.oid
        resource=resources_fixture.ObjectResourceTests();resource.life=life
        stream=next(key for key in life.root_view.rows[root]['externals'] if key.endswith('.8'))
        resource.source_resource(root,{stream})
        old=next(key for key,docs in life.case.objects.items() if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm'))
        source=life.case.work/('target-'+old);new=str(uuid.uuid4())
        for path in source.rglob('*'):
            if not path.is_file():continue
            target=life.working/path.relative_to(source);target.parent.mkdir(parents=True,exist_ok=True)
            value=path.read_bytes()
            if path.suffix=='.xml' and '/Ext/' not in path.as_posix():value=value.replace(old.encode(),new.encode())
            target.write_bytes(value)
        if not submit_homepage:(life.working/'Ext/HomePageWorkArea.xml').unlink()
        return new,old,stream

    def test_same_named_common_form_replacement_rebinds_the_explicit_unchanged_homepage(self):
        new,old,stream=self.common_form_replacement();life=self.life;root=life.oid
        result=life.prepare();self.assertEqual(result['new_ids'],[new]);self.assertEqual(result['removed_ids'],[old])
        self.assertEqual(result['review']['retargeted_streams'],{stream:[old]})
        proof=next(row for row in result['verification'] if row['id']==root)
        self.assertIn(new,proof['relations']);self.assertNotIn(old,proof['relations'])
        self.assertIn(stream,packet_objects(result)[root][2]);self.assertFalse(result['review']['complete_cf_required'])

    def test_replacement_cannot_retarget_an_unsubmitted_homepage(self):
        from crs_tools.changes import packet_builder
        self.common_form_replacement(submit_homepage=False)
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Dangling source reference reached packet assembly')):
            with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.life.prepare()

    def two_forms(self):
        created=self.add_second_form();self.life.promote_locally(created)
        self.native_preserved.update({name:raw for name,raw in created['target_files'].items() if '/Forms/' in name})
        self.forms={native.val(docs[0][9]):key for key,docs in self.life.case.objects.items()
            if native.val(docs[0][3])==self.life.oid and native.val(docs[0][2])==metadata_identifiers.class_id('CatalogForm')}
        owner=self.life.working/self.life.model.name
        for path in list(self.life.working.rglob('*')):
            if path.is_file() and path!=owner:path.unlink()
        return owner

    def position_packet(self,*,allow_watchers=False):
        fetch=self.life.model.fetch;resource=object_bootstrap.Context.resources;self.life.calls.clear()
        def bounded(ids,streams):
            if not allow_watchers:self.assertFalse(any(row['owner_id'] in self.forms.values() for row in streams),'Position-only form layout was requested')
            return fetch(ids,streams)
        def needed(context,key,**kwargs):
            self.assertNotIn(key,self.forms.values(),'Position-only form XML resource was compiled')
            return resource(context,key,**kwargs)
        with mock.patch.object(self.life.model,'fetch',side_effect=bounded),\
             mock.patch.object(object_bootstrap.Context,'resources',needed),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF decoded')):
            result=self.life.prepare()
        for key,(docs,body,streams) in packet_objects(result).items():
            if key not in self.forms.values():continue
            self.assertEqual(body,self.life.model.image[key]);self.assertFalse(streams)
            self.assertEqual(native.render(source_docs(docs)[0][11]),native.render(self.life.case.objects[key][0][11]))
            self.assertEqual(native.render(docs[0][14]),native.render(self.life.case.objects[key][0][14]))
        return result

    def test_reorder_forms_changes_positions_without_reading_their_layouts(self):
        owner=self.two_forms();raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects');forms=[node for node in children if node.tag==q+'Form']
        self.assertEqual(len(forms),2);children[:]=[node for node in children if node.tag!=q+'Form']+list(reversed(forms))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        result=self.position_packet();self.assertEqual(set(result['review']['position_ids']),set(self.forms.values()))
        self.assertFalse(result['new_ids'] or result['removed_ids'])

    def test_delete_first_form_updates_survivor_position_without_recompiling_its_layout(self):
        owner=self.two_forms();raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        tree[0].find(q+'Properties/'+q+'DefaultObjectForm').text=None
        children=tree[0].find(q+'ChildObjects');removed=next(node for node in children if node.tag==q+'Form' and node.text=='AddressedForm')
        children.remove(removed);owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.native_preserved={name:value for name,value in self.native_preserved.items() if '/AddressedForm' not in name}
        result=self.position_packet(allow_watchers=True);self.assertEqual(result['removed_ids'],[self.forms['AddressedForm']])
        self.assertEqual(result['review']['position_ids'],[self.forms['AnotherForm']])
        self.assertTrue(any(row['name']==self.forms['AnotherForm']+'.0' for _,streams in self.life.calls for row in streams),
            'Deletion must still inspect the surviving form as a native reference watcher')

    def test_reorder_and_layout_edit_compile_only_the_changed_form_resource(self):
        owner=self.two_forms();raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        children=tree[0].find(q+'ChildObjects');forms=[node for node in children if node.tag==q+'Form']
        children[:]=[node for node in children if node.tag!=q+'Form']+list(reversed(forms))
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        changed=self.forms['AddressedForm'];retained=self.forms['AnotherForm']
        for name,value in list(self.native_preserved.items()):
            if '/AddressedForm' not in name:continue
            path=self.life.working/name;path.parent.mkdir(parents=True,exist_ok=True)
            if name.endswith('/Ext/Form.xml'):value=value.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
            path.write_bytes(value);del self.native_preserved[name]
        fetch=self.life.model.fetch
        def bounded(ids,streams):
            self.assertFalse(any(row['owner_id']==retained for row in streams),'Unchanged sibling resource requested')
            return fetch(ids,streams)
        with mock.patch.object(self.life.model,'fetch',side_effect=bounded):result=self.life.prepare()
        self.assertEqual(set(result['review']['position_ids']),set(self.forms.values()))
        sent=packet_objects(result);self.assertIn(changed+'.0',sent[changed][2]);self.assertFalse(sent[retained][2])
        self.assertEqual(sent[retained][1],self.life.model.image[retained])

    def test_root_reference_clear_needs_no_unrelated_child_declaration_or_source_cf(self):
        life=self.life;root=life.root_source();raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=life.model.inline.q;properties=tree[0].find(q+'Properties')
        self.assertTrue(properties.findtext(q+'DefaultLanguage'))
        properties.find(q+'DefaultLanguage').text=None;properties.find(q+'Version').text='9.8.6'
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        hidden=next(key for key,row in life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Constant'))
        fetch=life.model.fetch;declaration=object_bootstrap.Context.declaration;life.calls.clear()
        def bounded(ids,streams):
            self.assertNotIn(hidden,ids,'Unrelated child body was requested')
            return fetch(ids,streams)
        def known(context,key):
            self.assertNotEqual(key,hidden,'Unrelated child declaration was requested')
            return declaration(context,key)
        with mock.patch.object(life.model,'fetch',side_effect=bounded),\
             mock.patch.object(object_bootstrap.Context,'declaration',known),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF was read')):
            result=life.prepare()
        self.assertEqual(result['changed_ids'],[life.oid]);self.assertFalse(result['new_ids'] or result['removed_ids'])
        self.assertEqual(result['version_code'],'9.8.6');self.assertFalse(result['review']['complete_cf_required'])
        context=result['review']['compilation_context'];self.assertNotIn(hidden,context['body_ids'])
        self.assertIn(life.oid,context['preserved_children']);self.assertIn(life.oid,context['native_collections'])
        _,target,_=packet_objects(result)[life.oid]
        children={key:native.val(row[0][2]) for key,row in life.case.objects.items() if native.val(row[0][3])==life.oid}
        self.assertEqual(native_collections.verify(life.model.image[life.oid],target,life.oid,'Configuration',life.request['platform'],children),context['native_collections'][life.oid])
        self.assertTrue(life.calls)

    def test_catalog_property_edit_keeps_a_form_without_compiling_its_declaration(self):
        life=self.life;form,path=life.add_form();created=life.prepare()
        self.native_preserved={name:raw for name,raw in created['target_files'].items() if name==str(path.relative_to(life.working)).replace('\\','/') or name.startswith(str(path.relative_to(life.working).with_suffix('')).replace('\\','/')+'/')}
        life.promote_locally(created)
        owner=life.working/life.model.name
        for path in list(life.working.rglob('*')):
            if path.is_file() and path!=owner:path.unlink()
        raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        length=tree[0].find(life.model.inline.q+'Properties/'+life.model.inline.q+'CodeLength')
        length.text=str(int(length.text)+1);owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        declaration=object_bootstrap.Context.declaration;life.calls.clear()
        def needed(context,key):
            self.assertNotEqual(key,form,'Unchanged form XML must not be compiled')
            return declaration(context,key)
        with mock.patch.object(object_bootstrap.Context,'declaration',needed),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF was read')):
            result=life.prepare()
        self.assertEqual(result['changed_ids'],[life.oid])
        proof=result['review']['compilation_context'];self.assertNotIn(form,proof['object_ids'])
        self.assertIn(life.oid,proof['preserved_children'])
        self.assertTrue(all(not streams for _,streams in life.calls),'Unchanged form layout/modules were requested')
        _,body,streams=packet_objects(result)[life.oid]
        child_class=metadata_identifiers.class_id('CatalogForm')
        self.assertEqual(native_collections.verify(life.model.image[life.oid],body,life.oid,'Catalog',life.request['platform'],{form:child_class}),proof['native_collections'][life.oid])
        self.assertFalse(streams)

    def test_missing_native_collection_slot_stops_before_packet_assembly(self):
        life=self.life;root=life.root_source();text=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text);tree[0].find(life.model.inline.q+'Properties/'+life.model.inline.q+'DefaultLanguage').text=None
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        execute=ibcmd_backend.Compiler.execute
        def omit(driver,*args):
            report=execute(driver,*args)
            if args[:2]==('cf','bootstrap'):
                candidate=Path(args[3]);raw=cf_records.read_records(candidate,{life.oid})[life.oid]
                cls=metadata_identifiers.class_id('Constant');self.assertIn(cls.encode(),raw)
                corrupted=raw.replace(cls.encode(),str(uuid.uuid4()).encode(),1)
                entries,_=cf_records.record_fingerprints(candidate);target=candidate.with_name('bad-groups.cf')
                cf_records.replace_records(candidate,target,{life.oid:corrupted},expected_source=entries);target.replace(candidate)
            return report
        from crs_tools.changes import packet_builder
        with mock.patch.object(ibcmd_backend.Compiler,'execute',omit),\
             mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('Invalid collections reached packet assembly')):
            with self.assertRaisesRegex(ValueError,'omitted a source stored collection slot'):life.prepare()

    def test_direct_inline_bootstrap_does_not_require_unchanged_form_xml(self):
        life=self.life;form,form_path=life.add_form();created=life.prepare();life.promote_locally(created)
        prefix=form_path.relative_to(life.working).with_suffix('').as_posix()
        self.native_preserved={name:raw for name,raw in created['target_files'].items() if name==prefix+'.xml' or name.startswith(prefix+'/')}
        owner=life.working/life.model.name
        for path in list(life.working.rglob('*')):
            if path.is_file() and path!=owner:path.unlink()
        objects=life.case.objects;image=life.model.image
        life.case.sources['descriptions']={key:dict(class_id=native.val(docs[0][2]),parent_id=native.val(docs[0][3]),name=native.val(docs[0][9])) for key,docs in objects.items()}
        life.case.sources['snapshots']=[snapshot(key,docs,image[key],
            {native.val(name):image[native.val(name)] for name in docs[0][11][1::2]} if key==life.oid else {}) for key,docs in objects.items()]
        original=object_xml_changes.owned_files(object_xml_changes.export(Path(life.request['executable']),life.request['platform'],life.case.sources,life.oid,
            life.case.work/'direct-original',verify_form_owner=True),life.oid)
        for name,raw in original.items():
            path=life.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        life.model.inline.add_attribute();declaration=object_bootstrap.Context.declaration
        def needed(context,key):
            self.assertNotEqual(key,form,'Unchanged form XML must not be compiled')
            return declaration(context,key)
        with mock.patch.object(object_bootstrap.Context,'declaration',needed),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF was read')):
            result=life.prepare()
        self.assertEqual(result['review']['compiler'],'ibcmd-bootstrap-addressed-lifecycle')
        self.assertEqual(result['changed_ids'],[life.oid])
        self.assertNotIn(form,result['review']['compilation_context']['object_ids'])
        self.assertIn(life.model.inline.feature,result['verification'][0]['features'])

    def test_creation_with_an_explicit_home_page_needs_no_configuration_module(self):
        self.life.test_unchanged_explicit_root_asset_keeps_its_version_reference()
        name='Ext/HomePageWorkArea.xml';self.native_preserved={name:(self.life.root_view.frozen/name).read_bytes()}


if __name__=='__main__':unittest.main()
