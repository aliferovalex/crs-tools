"""Stored rename packets retain UUIDs while moving complete XML ownership."""
import copy,os,re,shutil,sys,unittest,uuid
from pathlib import Path
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/partial_structure.py')).parent))
import metadata_context,native_metadata as native,partial_baseline,repository_baseline,repository_cache
import test_partial_structure_preparation as fixtures


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialRenameTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.PartialStoredPreparationTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.case

    def materialize(self,ids):
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=ids))

    def rename(self,oid,name,*,keep_old=False):
        row=self.case.coverage['objects'][oid];definition=row['definition'];old_name=definition['name'];parent=row['parent_id']
        subtree={oid};pending=[oid]
        while pending:
            owner=pending.pop()
            for child,item in self.case.coverage['objects'].items():
                if item['parent_id']==owner:subtree.add(child);pending.append(child)
        parent_definition=self.case.coverage['objects'][parent]['definition']
        self.materialize([*subtree,parent] if parent_definition else list(subtree))
        old=self.case.working/definition['path'];new=old.with_name(name+'.xml')
        before=old.with_suffix('');after=new.with_suffix('')
        for path in (old,new,before,after):self.assertIn(self.case.working.resolve(),path.resolve().parents)
        self.assertFalse(new.exists());self.assertFalse(after.exists())
        if keep_old:shutil.copyfile(old,new)
        else:old.rename(new)
        if before.is_dir():
            if keep_old:shutil.copytree(before,after)
            else:shutil.move(str(before),str(after))
        paths=[new,*list(after.rglob('*.xml'))] if after.exists() else [new]
        for path in paths:path.write_text(path.read_text(encoding='utf-8-sig').replace(old_name,name),encoding='utf-8')
        if parent_definition is None:return old,new
        parent_path=self.case.working/parent_definition['path']
        import xml_namespaces
        raw=parent_path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        matches=[node for node in tree[0].find(q+'ChildObjects') if node.tag==q+definition['kind'] and node.text==old_name]
        self.assertEqual(len(matches),1)
        pattern=r'(<(?:[\w.-]+:)?'+re.escape(definition['kind'])+r'>)'+re.escape(old_name)+r'(</(?:[\w.-]+:)?'+re.escape(definition['kind'])+r'>)'
        changed,count=re.subn(pattern,lambda match:match[1]+name+match[2],raw)
        self.assertEqual(count,1);parent_path.write_text(changed,encoding='utf-8')
        for path,row in self.case.coverage['files'].items():
            if path.endswith('.xml') and path!=parent_path.relative_to(self.case.working).as_posix() and row['owner_ids']==[parent]:
                file=self.case.working/path
                text=file.read_text(encoding='utf-8-sig')
                if old_name in text:file.write_text(text.replace(old_name,name),encoding='utf-8')
        return old,new

    def test_catalog_rename_keeps_uuid_streams_and_updates_dependent_representation(self):
        oid=self.case.ids['Catalog'];self.rename(oid,'RenamedCatalog')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertIn(oid,dto['changed_ids'])
        self.assertEqual(native.val(sent[oid][0][0][9]),'RenamedCatalog')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==oid))
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        result=self.model.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][oid]['definition']['name'],'RenamedCatalog')
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])
        exchange=next(row['definition']['path'] for row in self.case.coverage['objects'].values() if row['definition'] and row['definition']['kind']=='ExchangePlan')
        content=Path(result['baseline_directory'])/(exchange[:-4]+'/Ext/Content.xml')
        self.assertIn('Catalog.RenamedCatalog',content.read_text(encoding='utf-8-sig'))

    def test_common_form_rename_preserves_layout_and_updates_homepage(self):
        oid=self.case.ids['CommonForm'];old,new=self.rename(oid,'RenamedPage')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertEqual(native.val(sent[oid][0][0][9]),'RenamedPage')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==oid))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists())
        self.assertIn('CommonForm.RenamedPage',(self.case.working/'Ext/HomePageWorkArea.xml').read_text(encoding='utf-8-sig'))
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_owned_form_rename_uses_its_existing_parent_and_keeps_module_version(self):
        owner,form,_=self.model.add_catalog_with_form();dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        old,new=self.rename(form,'RenamedForm');dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(native.val(sent[form][0][0][3]),owner);self.assertEqual(native.val(sent[form][0][0][9]),'RenamedForm')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==form))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists());self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_configuration_name_changes_without_changing_root_identity_or_paths(self):
        oid=self.case.ids['Configuration'];row=self.case.coverage['objects'][oid]['definition'];path=self.case.working/row['path']
        path.write_text(path.read_text(encoding='utf-8-sig').replace('<Name>'+row['name']+'</Name>','<Name>RenamedConfiguration</Name>'),encoding='utf-8')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertEqual(native.val(sent[oid][0][0][9]),'RenamedConfiguration')
        self.model.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][oid]['definition']['path'],'Configuration.xml')
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_two_catalog_names_can_be_swapped_atomically(self):
        first,a=self.model.fixture.clone('Catalog','NewFirst');second,b=self.model.fixture.clone('Catalog','NewSecond')
        dto,compiled=self.model.prepare();self.model.advance(dto,compiled);names={first:('NewFirst','NewSecond'),second:('NewSecond','NewFirst')};staged={}
        for path,row in self.case.coverage['files'].items():
            if len(row['owner_ids'])!=1 or row['owner_ids'][0] not in names:continue
            old,new=names[row['owner_ids'][0]];target=path.replace('/'+old,'/'+new,1)
            raw=(self.case.working/path).read_bytes()
            if path.endswith('.xml'):raw=raw.decode('utf-8-sig').replace(old,new).encode('utf-8')
            staged[target]=raw
        for path,raw in staged.items():
            file=self.case.working/path;self.assertIn(self.case.working.resolve(),file.resolve().parents);file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(raw)
        root=self.model.fixture.root;raw=root.read_text(encoding='utf-8-sig').replace('NewFirst','SwapTemporary').replace('NewSecond','NewFirst').replace('SwapTemporary','NewSecond');root.write_text(raw,encoding='utf-8')
        dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.model.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][first]['definition']['name'],'NewSecond')
        self.assertEqual(self.case.coverage['objects'][second]['definition']['name'],'NewFirst');self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_catalog_with_owned_form_relocates_descendant_paths_and_protocol_descriptors(self):
        oid,form,_=self.model.add_catalog_with_form();dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        before=metadata_context.context_objects(self.case.data['context']);old,new=self.rename(oid,'RenamedOwner')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertTrue({oid,form}<=set(dto['changed_ids']));self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        descriptor=native.val(sent[form][0][0][15]);self.assertIn('RenamedOwner',descriptor);self.assertNotIn('NewStoredCatalog',descriptor)
        self.assertEqual(native.val(sent[form][0][0][9]),native.val(before[form][0][9]))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists())
        self.assertIn('/RenamedOwner/',self.case.coverage['objects'][form]['definition']['path'])
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_catalog_rename_preserves_a_form_whose_export_is_unavailable(self):
        owner,form,_=self.model.add_catalog_with_form()
        dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        keys=set(self.case.coverage['objects'][form]['entries'])
        before={key:self.case.image[key] for key in keys}
        docs=metadata_context.context_objects(self.case.data['context'])[form][0]
        with self.model.hide_from_export(keys):
            self.model.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            # The sparse copy already contains the unchanged root resources.
            old,new=self.rename(owner,'RenamedOpaqueOwner')
            plan=self.model.fixture.compile(True)
            self.assertIn(form,plan['snapshot_ids'])
            self.assertIn(form,plan['opaque_relocations'])
            dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(dto['review']['relocated_ids']),{owner,form})
            self.assertEqual(sent[form][1],before[form])
            self.assertEqual(sent[form][2],{})
            self.assertEqual(native.metadata_relations(sent[form][0][0][14]),native.metadata_relations(docs[14]))
            self.assertEqual(native.val(sent[form][0][0][9]),native.val(docs[9]))
            self.assertIn('RenamedOpaqueOwner',native.val(sent[form][0][0][15]))
            from test_repository_cache import snapshot
            saved=copy.deepcopy(metadata_context.context_objects(self.case.data['context'])[form])
            saved[0][15]=native.atom('unrelated descriptor',True)
            request=self.model.request(compiled)
            request['snapshots']={**request['snapshots'],
                form:snapshot(form,saved,before[form],{key:before[key] for key in keys-{form}})}
            import partial_preparation
            with self.assertRaisesRegex(ValueError,'Unrecognized source descriptor prefix'):
                partial_preparation.prepare(request)
            self.model.advance(dto,compiled)
            self.assertEqual({key:self.case.image[key] for key in keys},before)
            self.assertFalse(old.exists());self.assertTrue(new.exists())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_root_owned_rename_with_native_root_and_opaque_form(self):
        from test_repository_cache import context,snapshot

        owner,form,_=self.model.add_catalog_with_form()
        dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        root=self.case.ids['Configuration']
        objects=metadata_context.context_objects(self.case.data['context'])
        positions={}
        for oid in (owner,form):
            docs=objects[oid];header=docs[0]
            positions[oid]=int(native.val(header[10]))+100
            header[4]=native.atom(root);header[10]=native.atom(positions[oid])
            streams={native.val(key):self.case.image[native.val(key)] for key in header[11][1::2]}
            self.case.data['snapshots'][oid]=snapshot(oid,docs,self.case.image[oid],streams)
        self.case.data['context']=context(objects)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)

        hidden={root,*self.case.coverage['objects'][form]['entries']}
        original_form=self.case.image[form]
        name='RenamedBoundOwner'
        self.model.initialize_opaque_root('root-owned-rename-opaque',hidden)
        self.assertIsNone(self.case.coverage['objects'][form]['definition'])
        with self.model.hide_from_export(hidden):
            self.rename(owner,name)
            dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{owner,form})
            self.assertFalse(dto['new_ids'] or dto['removed_ids'])
            self.assertEqual(dto['review']['position_ids'],[])
            self.assertEqual(dto['review']['root_renames'][owner]['after'],name)
            self.assertEqual(sent[form][1],original_form)
            self.assertFalse(sent[form][2])
            for oid,parent in ((owner,root),(form,owner)):
                header=sent[oid][0][0]
                self.assertIn(name,native.val(header[15]))
                self.assertEqual((native.val(header[3]),native.val(header[4])),(parent,root))
                self.assertEqual(int(native.val(header[10])),positions[oid])
            import partial_preparation
            bad=copy.deepcopy(objects[form]);bad[0][4]=native.atom(str(uuid.uuid4()))
            bad[0][10]=native.atom(0)  # The only form stays first in its native collection.
            request=self.model.request(compiled)
            request['context']=context({**objects,form:bad})
            streams={native.val(key):self.case.image[native.val(key)] for key in bad[0][11][1::2]}
            request['snapshots']={**request['snapshots'],form:snapshot(form,bad,original_form,streams)}
            with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
                partial_preparation.prepare(request)
            self.model.advance(dto,compiled)
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_top_level_rename_preserves_the_opaque_configuration_and_its_streams(self):
        owner,form,_=self.model.add_catalog_with_form()
        dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        root=self.case.ids['Configuration'];state,_=self.case.cache.load_state()
        original={key:self.case.image[key] for key in self.case.coverage['objects'][root]['entries']}
        with self.model.hide_from_export({root}):
            basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
                cache_directory=str(self.case.cache.directory),generation=state['generation'],
                working_directory=str(self.case.work/'opaque-root-rename')))
            self.case.basis=basis;self.case.working=Path(basis['working_directory'])
            self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis)
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            old,new=self.rename(owner,'RenamedWithNativeRoot')
            wrong=new.with_name('WrongName.xml')
            new.rename(wrong)
            try:
                with self.assertRaisesRegex(ValueError,'canonical name/path'):
                    self.model.fixture.compile(True)
            finally:wrong.rename(new)
            plan=self.model.fixture.compile(True)
            self.assertEqual(plan['root_renames'][owner]['after'],'RenamedWithNativeRoot')
            self.assertNotIn('root_registrations',plan)
            dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(dto['review']['root_renames'],plan['root_renames'])
            self.assertEqual(set(sent),{owner,form})
            self.assertFalse(dto['removed_ids'] or dto['new_ids'])
            self.assertIn('RenamedWithNativeRoot',native.val(sent[form][0][0][15]))
            self.model.advance(dto,compiled)
            self.assertEqual({key:self.case.image[key] for key in original},original)
            self.assertFalse(old.exists());self.assertTrue(new.exists())
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

            import root_registration_edits
            original_root=self.case.image[root]
            _,current_cf=self.case.cache.load_state()
            template=root_registration_edits.template(self.case.coverage,current_cf,self.case.data['platform'])
            previous=template['collections']['Catalog']['before']
            order=list(reversed(previous))
            self.assertNotEqual(previous.index(owner),order.index(owner))
            old,new=self.rename(owner,'RenamedAndReordered')
            plan_path=self.case.working/root_registration_edits.PLAN_FILE
            partial_baseline.json_file(plan_path,dict(schema=1,collections=dict(Catalog=dict(before=previous,after=order))))
            dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
            self.assertIn(owner,dto['review']['position_ids'])
            self.assertEqual(native.val(sent[owner][0][0][9]),'RenamedAndReordered')
            self.model.advance(dto,compiled)
            self.assertNotEqual(self.case.image[root],original_root)
            self.assertEqual({key:self.case.image[key] for key in original if key!=root},
                             {key:raw for key,raw in original.items() if key!=root})
            self.assertFalse(old.exists());self.assertTrue(new.exists())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_replacing_uuid_under_the_same_name_is_create_delete_not_rename(self):
        old,_=self.model.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        new,path=self.model.fixture.clone('Catalog','NewStoredCatalog',register=False)
        dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[new]);self.assertEqual(dto['removed_ids'],[old]);self.assertNotIn('relocated_objects',compiled)
        self.model.advance(dto,compiled);self.assertTrue(path.exists());self.assertNotIn(old,self.case.coverage['objects']);self.assertIn(new,self.case.coverage['objects'])
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_clean_obsolete_source_copies_are_removed_after_rename_promotion(self):
        oid=self.case.ids['Catalog'];old,new=self.rename(oid,'RenamedCatalog',keep_old=True)
        self.assertTrue(old.exists());dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled)
        self.assertIn('rename from Catalogs/CRSAPI_TestCatalog.xml',Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_readback_must_confirm_new_name_and_descriptor_even_with_matching_body(self):
        import commit_artifacts,ibcmd_backend
        from test_repository_cache import snapshot
        oid=self.case.ids['Catalog'];original=metadata_context.context_objects(self.case.data['context'])[oid]
        self.rename(oid,'RenamedCatalog');dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        docs,body,_=sent[oid];saved=fixtures.source_docs(docs);proof=next(row for row in dto['verification'] if row['id']==oid)
        image=ibcmd_backend.read_cf(Path(compiled['compiled_cf']));streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
        for index in (9,15):
            wrong=copy.deepcopy(saved);wrong[0][index]=copy.deepcopy(original[0][index])
            if native.val(wrong[0][index])==native.val(saved[0][index]):wrong[0][index]=native.atom('unexpected descriptor',True)
            with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,wrong,body,streams)),oid,proof)

    def test_late_edit_of_an_obsolete_path_is_not_deleted_by_rename_promotion(self):
        import partial_refresh
        oid=self.case.ids['Catalog'];old,new=self.rename(oid,'RenamedCatalog',keep_old=True)
        dto,compiled=self.model.prepare();later=old.read_bytes()+b'\n<!-- later source edit -->\n';old.write_bytes(later)
        with self.assertRaises(partial_refresh.WorkspaceConflict):self.model.advance(dto,compiled)
        self.assertEqual(old.read_bytes(),later);self.assertTrue(new.exists())

    def test_form_rename_can_include_a_new_explicit_empty_module_file(self):
        _,form,_=self.model.add_catalog_with_form();dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        _,new=self.rename(form,'RenamedForm');module=new.with_suffix('')/'Ext/Form/Module.bsl';module.parent.mkdir(parents=True);module.write_bytes(b'')
        dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled);self.model.advance(dto,compiled)
        self.assertEqual(module.read_bytes(),b'');self.assertFalse(self.model.fixture.compile(True)['has_changes'])


if __name__=='__main__':unittest.main()
