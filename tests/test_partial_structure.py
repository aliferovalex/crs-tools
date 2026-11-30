"""Stored lifecycle plans require a complete changed parent, not file absence."""
import sys,unittest,uuid
from pathlib import Path
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/partial_structure.py')).parent))
import partial_baseline,partial_structure
import test_bootstrap_context as fixtures
MD=fixtures.MD


class PartialStructureTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BootstrapContextTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.data=self.fixture.data;self.frozen=self.fixture.frozen;self.working=self.fixture.root/'working';self.working.mkdir()
        self.data['entries']={oid:dict(owner_id=oid,status='supported',outputs=[row['definition']['path']],version=None) for oid,row in self.data['objects'].items()}

    def materialize(self,oid):
        name=self.data['objects'][oid]['definition']['path'];path=self.working/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes((self.frozen/name).read_bytes());return path

    def test_dependent_owner_can_select_an_unchanged_whole_declaration(self):
        oid=self.fixture.catalog;self.materialize(oid)
        result=partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),additional_owners={oid})
        self.assertEqual(result['plan']['object_ids'],[oid]);self.assertFalse(result['plan']['new_ids'] or result['plan']['removed_ids'])

    def test_dependent_owner_cannot_substitute_for_an_absent_declaration(self):
        with self.assertRaisesRegex(ValueError,'whole surviving declaration'):
            partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),additional_owners={self.fixture.catalog})

    def register(self,parent,kind,name,oid=None):
        path=self.materialize(parent);raw=path.read_text(encoding='utf-8')
        path.write_text(raw.replace('</ChildObjects>','<'+kind+'>'+name+'</'+kind+'></ChildObjects>'),encoding='utf-8')
        prefix='' if parent==self.fixture.root_id else str(path.relative_to(self.working).with_suffix('')).replace('\\','/')+'/'
        target=self.working/(prefix+partial_structure.export.folder(kind)+'/'+name+'.xml');target.parent.mkdir(parents=True,exist_ok=True)
        oid=oid or str(uuid.uuid4())
        target.write_text('<MetaDataObject xmlns="'+MD+'"><'+kind+' uuid="'+oid+'"><Properties><Name>'+name+'</Name></Properties><ChildObjects/></'+kind+'></MetaDataObject>',encoding='utf-8')
        return oid,target

    def discover(self):return partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working))

    def test_absent_metadata_and_deleted_local_file_do_not_delete_repository_objects(self):
        self.assertIsNone(self.discover());path=self.materialize(self.fixture.catalog);path.unlink();self.assertIsNone(self.discover())

    def test_new_catalog_is_registered_by_whole_root_and_xml_identity(self):
        oid,path=self.register(self.fixture.root_id,'Catalog','NewCatalog');result=self.discover();plan=result['plan']
        self.assertEqual(plan['new_ids'],[oid]);self.assertEqual(plan['owner_ids'],[self.fixture.root_id]);self.assertEqual(plan['removed_ids'],[])
        self.assertEqual(result['data']['objects'][oid]['parent_id'],self.fixture.root_id)
        self.assertEqual(result['files'][path.relative_to(self.working).as_posix()],path.read_bytes())
        self.assertNotIn(oid,self.data['objects'])

    def test_owned_form_uses_the_same_schema_path_and_closest_owner_for_module(self):
        oid,path=self.register(self.fixture.catalog,'Form','Main')
        module=path.with_suffix('')/'Ext/Form/Module.bsl';module.parent.mkdir(parents=True);module.write_bytes(b'// entire module\r\n')
        result=self.discover();name=module.relative_to(self.working).as_posix()
        self.assertEqual(result['plan']['new_objects'][oid]['definition']['kind'],'Form')
        self.assertEqual(result['plan']['submitted_files'][name]['owner_ids'],[oid])

    def test_removed_owner_includes_all_stored_descendants_even_if_not_materialized(self):
        child=self.fixture.define('Form','Main','Catalogs/Items/Forms/Main.xml',self.fixture.catalog,runtime='CatalogForm')
        self.data['entries'][child]=dict(owner_id=child,status='supported',outputs=['Catalogs/Items/Forms/Main.xml'],version=None)
        self.data['entries'][child+'.0']=dict(owner_id=child,status='supported',outputs=[],version=None)
        path=self.materialize(self.fixture.root_id);path.write_bytes(path.read_bytes().replace(b'<Catalog>Items</Catalog>',b''))
        result=self.discover();self.assertEqual(set(result['plan']['removed_ids']),{self.fixture.catalog,child})
        self.assertIn(child+'.0',result['plan']['removed_records']);self.assertNotIn(child,result['data']['objects'])

    def test_removal_refuses_to_discard_local_child_changes(self):
        child=self.materialize(self.fixture.catalog);child.write_bytes(child.read_bytes().replace(b'<Name>Items',b'<Name>Changed'))
        path=self.materialize(self.fixture.root_id);path.write_bytes(path.read_bytes().replace(b'<Catalog>Items</Catalog>',b''))
        with self.assertRaisesRegex(ValueError,'rename needs|competing local edits'):self.discover()

    def test_missing_new_declaration_or_orphan_declaration_is_rejected(self):
        _,path=self.register(self.fixture.root_id,'Catalog','NewCatalog');raw=path.read_bytes();path.unlink()
        with self.assertRaisesRegex(ValueError,'Missing or inconsistent'):self.discover()
        self.materialize(self.fixture.root_id);path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError,'Orphan'):self.discover()

    def test_existing_uuid_cannot_be_adopted_under_a_different_parent(self):
        self.register(self.fixture.catalog,'Form','Main',self.fixture.unused)
        with self.assertRaisesRegex(ValueError,'recreated or moved|cannot change class'):self.discover()

    def test_removed_unrepresented_child_is_not_guessed_from_its_name(self):
        self.data['objects'][self.fixture.unused]['definition']=None
        path=self.materialize(self.fixture.root_id);path.write_bytes(path.read_bytes().replace(b'<CommonForm>Unused</CommonForm>',b''))
        with self.assertRaisesRegex(ValueError,'no verified source declaration'):self.discover()

    def test_missing_companion_of_changed_parent_requires_materialization(self):
        name='Catalogs/Items/Ext/ObjectModule.bsl';self.fixture.put(name,b'// body',self.fixture.catalog)
        self.register(self.fixture.catalog,'Form','Main')
        with self.assertRaisesRegex(ValueError,'Materialize every selected'):self.discover()

    def test_new_parent_and_form_are_discovered_recursively_in_one_submission(self):
        oid,path=self.register(self.fixture.root_id,'Catalog','NewCatalog')
        path.write_bytes(path.read_bytes().replace(b'<ChildObjects/>',b'<ChildObjects><Form>Main</Form></ChildObjects>'))
        form_id=str(uuid.uuid4());form=path.with_suffix('')/'Forms/Main.xml';form.parent.mkdir(parents=True)
        form.write_text('<MetaDataObject xmlns="'+MD+'"><Form uuid="'+form_id+'"><Properties><Name>Main</Name></Properties><ChildObjects/></Form></MetaDataObject>',encoding='utf-8')
        result=self.discover();self.assertEqual(set(result['plan']['new_ids']),{oid,form_id})
        self.assertEqual(result['plan']['new_objects'][form_id]['parent_id'],oid)

    def test_unchanged_materialized_child_file_does_not_cancel_parent_deletion(self):
        child=self.materialize(self.fixture.catalog)
        path=self.materialize(self.fixture.root_id);path.write_bytes(path.read_bytes().replace(b'<Catalog>Items</Catalog>',b''))
        result=self.discover();self.assertIn(self.fixture.catalog,result['plan']['removed_ids'])
        self.assertNotIn(child.relative_to(self.working).as_posix(),result['files'])

    def test_catalog_rename_preserves_uuid_and_maps_companion_files(self):
        source=self.materialize(self.fixture.catalog);module='Catalogs/Items/Ext/ObjectModule.bsl'
        self.fixture.put(module,b'// unchanged',self.fixture.catalog)
        target=self.working/'Catalogs/Renamed.xml';target.write_bytes(source.read_bytes().replace(b'<Name>Items',b'<Name>Renamed'));source.unlink()
        companion=self.working/'Catalogs/Renamed/Ext/ObjectModule.bsl';companion.parent.mkdir(parents=True);companion.write_bytes(b'// unchanged')
        root=self.materialize(self.fixture.root_id);root.write_bytes(root.read_bytes().replace(b'<Catalog>Items',b'<Catalog>Renamed'))
        result=self.discover();proof=result['plan'];self.assertEqual(proof['new_ids'],[]);self.assertEqual(proof['removed_ids'],[])
        self.assertIn(self.fixture.catalog,proof['relocated_objects']);self.assertEqual(proof['renamed_paths'][module],companion.relative_to(self.working).as_posix())
        self.assertEqual(result['data']['objects'][self.fixture.catalog]['definition']['name'],'Renamed')

    def test_uuid_replacement_with_the_same_name_requires_whole_parent(self):
        path=self.materialize(self.fixture.catalog);new=str(uuid.uuid4());path.write_bytes(path.read_bytes().replace(self.fixture.catalog.encode(),new.encode()))
        with self.assertRaisesRegex(ValueError,'whole partial parent'):self.discover()
        self.materialize(self.fixture.root_id);result=self.discover()
        self.assertEqual(result['plan']['new_ids'],[new]);self.assertIn(self.fixture.catalog,result['plan']['removed_ids'])

    def test_explicit_root_registration_can_replace_a_same_named_catalog_without_root_xml(self):
        from root_registration_edits import PLAN_FILE
        root=self.fixture.root_id;old=self.fixture.catalog;new=str(uuid.uuid4())
        self.data.update(root_id=root)
        self.data['objects'][root].update(definition=None,entries=[root])
        del self.data['files']['Configuration.xml']
        self.data['entries'][root].update(status='opaque',outputs=[])
        path=self.materialize(old);path.write_bytes(path.read_bytes().replace(old.encode(),new.encode()))
        changes=dict(Catalog=dict(before=[old],after=[new]))
        result=partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
            root_edit=(b'plan',changes))
        self.assertEqual(result['plan']['new_ids'],[new])
        self.assertEqual(result['plan']['removed_ids'],[old])
        self.assertEqual(result['plan']['owner_ids'],[root])
        self.assertEqual(result['plan']['submitted_files'][PLAN_FILE]['owner_ids'],[root])
        self.assertEqual(result['plan']['submitted_files']['Catalogs/Items.xml']['owner_ids'],[new])
        self.assertEqual(partial_structure.compilation_bodies(self.data,self.frozen,result),{new})

    def test_explicit_root_registration_carries_an_opaque_catalog_at_its_new_position(self):
        from root_registration_edits import PLAN_FILE,classes
        root=self.fixture.root_id;old=self.fixture.catalog;new,path=self.register(root,'Catalog','NewCatalog')
        (self.working/'Configuration.xml').unlink()
        self.data.update(root_id=root)
        for oid,name in ((root,'Configuration.xml'),(old,'Catalogs/Items.xml')):
            self.data['objects'][oid].update(definition=None,entries=[oid])
            del self.data['files'][name]
            self.data['entries'][oid].update(status='opaque',outputs=[])
        changes=dict(Catalog=dict(before=[old],after=[new,old]))
        result=partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
            root_edit=(b'plan',changes))
        self.assertEqual(result['plan']['carried_root_members'],{classes()['Catalog']:[old]})
        self.assertEqual(result['plan']['opaque_root_position_ids'],[old])
        self.assertEqual(set(result['files']),{PLAN_FILE,path.relative_to(self.working).as_posix()})
        self.assertEqual(partial_structure.compilation_bodies(self.data,self.frozen,result),{new})

    def test_same_class_uuid_cannot_move_between_two_catalogs(self):
        form=self.fixture.define('Form','Main','Catalogs/Items/Forms/Main.xml',self.fixture.catalog,runtime='CatalogForm')
        other=self.fixture.define('Catalog','Other','Catalogs/Other.xml',self.fixture.root_id)
        path=self.materialize(form);moved=self.working/'Catalogs/Other/Forms/Main.xml';moved.parent.mkdir(parents=True);moved.write_bytes(path.read_bytes());path.unlink()
        parent=self.materialize(other);parent.write_bytes(parent.read_bytes().replace(b'<ChildObjects>',b'<ChildObjects><Form>Main</Form>'))
        self.materialize(self.fixture.catalog)
        with self.assertRaisesRegex(ValueError,'cannot be recreated or moved'):self.discover()

    def test_explicit_root_registration_selects_only_the_changed_root_stream(self):
        root=self.fixture.root_id;old=self.fixture.catalog;new,_=self.register(root,'Catalog','NewCatalog')
        (self.working/'Configuration.xml').unlink()
        self.data.update(root_id=root)
        path='Ext/HomePageWorkArea.xml';key=root+'.8';module='Ext/SessionModule.bsl';other=root+'.6'
        self.data['objects'][root].update(definition=None,entries=[root,key,other])
        del self.data['files']['Configuration.xml']
        self.data['entries'][root].update(status='opaque',outputs=[])
        for name,stream in ((path,key),(module,other)):
            self.data['entries'][stream]=dict(owner_id=root,status='supported',outputs=[name],version=None)
        page=b'<HomePageWorkArea xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><Column/></HomePageWorkArea>'
        self.fixture.put(path,page,root);self.fixture.put(module,b'// original',root)
        local=self.working/path;local.parent.mkdir(parents=True);local.write_bytes(page.replace(b'<Column/>',b'<Column><Item/></Column>'))
        changes=dict(Catalog=dict(before=[old],after=[old,new]))
        result=partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
            root_edit=(b'plan',changes))
        self.assertEqual(result['plan']['opaque_root_streams'],[key])
        self.assertEqual(result['plan']['submitted_files'][path]['owner_ids'],[root])
        self.assertNotIn(module,result['files'])

    def test_nested_registration_selects_a_root_stream_without_a_root_plan(self):
        root=self.fixture.root_id;owner=self.fixture.catalog
        new,_=self.register(owner,'Form','Main')
        self.data.update(root_id=root)
        path='Ext/HomePageWorkArea.xml';key=root+'.8'
        self.data['objects'][root].update(definition=None,entries=[root,key])
        del self.data['files']['Configuration.xml']
        self.data['entries'][root].update(status='opaque',outputs=[])
        self.data['entries'][key]=dict(owner_id=root,status='supported',outputs=[path],version=None)
        page=b'<HomePageWorkArea xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><Column/></HomePageWorkArea>'
        self.fixture.put(path,page,root)
        local=self.working/path;local.parent.mkdir(parents=True)
        local.write_bytes(page.replace(b'<Column/>',b'<Column><Item><Form>Catalog.Items.Form.Main</Form></Item></Column>'))
        result=self.discover()
        self.assertEqual(result['plan']['opaque_root_streams'],[key])
        self.assertEqual(result['plan']['object_ids'],sorted([root,owner,new]))
        self.assertNotIn('root_registrations',result['plan'])
        self.assertEqual(partial_structure.compilation_bodies(self.data,self.frozen,result),{owner,new})

        local.write_bytes(page.replace(b'<Column/>',b'<Column />'))
        self.assertNotIn(root,self.discover()['plan']['object_ids'])

    def test_unchanged_root_source_is_selected_only_with_materialized_reference_proof(self):
        from unittest import mock
        import partial_resource_files
        root=self.fixture.root_id;owner=self.fixture.catalog
        old=self.fixture.define('Form','Main','Catalogs/Items/Forms/Main.xml',owner,runtime='CatalogForm')
        self.data['entries'][old]=dict(owner_id=old,status='supported',outputs=['Catalogs/Items/Forms/Main.xml'],version=None)
        self.materialize(owner)
        clone=self.materialize(old);new=str(uuid.uuid4())
        clone.write_bytes(clone.read_bytes().replace(old.encode(),new.encode()))
        self.data.update(root_id=root)
        path='Ext/HomePageWorkArea.xml';key=root+'.8'
        self.data['objects'][root].update(definition=None,entries=[root,key])
        del self.data['files']['Configuration.xml']
        self.data['entries'][root].update(status='opaque',outputs=[])
        self.data['entries'][key]=dict(owner_id=root,status='supported',outputs=[path],version=None)
        page=b'<HomePageWorkArea xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"><Column><Item><Form>Catalog.Items.Form.Main</Form></Item></Column></HomePageWorkArea>'
        self.fixture.put(path,page,root);local=self.working/path;local.parent.mkdir(parents=True)
        local.write_bytes(page)
        with mock.patch.object(partial_resource_files,'opaque_root_references',return_value={key:{old}}) as references, \
             mock.patch('ibcmd_backend.read_records',side_effect=lambda _,names:{oid:b'{0}' for oid in names}):
            snapshot=partial_baseline.scan(self.working)
            initial=self.discover()
            _,proof=partial_resource_files.retargeted_owners(self.data,self.frozen,self.working,snapshot,initial,Path('source.cf'),'8.5.1.1529')
            self.assertEqual(proof,{key:[old]})
            plan=partial_structure.discover(self.data,self.frozen,self.working,snapshot,root_retargets=proof)
            self.assertEqual(plan['files'][path],page)
            self.assertEqual(plan['plan']['opaque_root_streams'],[key])
            self.assertEqual(plan['plan']['opaque_root_retargets'],proof)
            local.unlink()
            _,proof=partial_resource_files.retargeted_owners(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
                self.discover(),Path('source.cf'),'8.5.1.1529')
            self.assertFalse(proof)
            references.assert_called_once()

    def test_removed_opaque_form_is_bound_to_the_whole_source_collection(self):
        from unittest import mock
        import metadata_identifiers
        owner=self.fixture.catalog;path='Catalogs/Items/Forms/Main.xml'
        child=self.fixture.define('Form','Main',path,owner,runtime='CatalogForm')
        cls=metadata_identifiers.class_id('CatalogForm')
        self.data['objects'][child].update(definition=None,entries=[child,child+'.0'])
        del self.data['files'][path]
        self.data['entries'][child]=dict(owner_id=child,status='opaque',outputs=[],version=None)
        self.data['entries'][child+'.0']=dict(owner_id=child,status='opaque',outputs=[],version=None)
        parent=self.materialize(owner)
        parent.write_bytes(parent.read_bytes().replace(b'<Form>Main</Form>',b''))
        with mock.patch('ibcmd_backend.read_records',side_effect=lambda _,ids:{oid:b'body' for oid in ids}), \
             mock.patch('native_collections.groups',return_value=('',{cls:[child]},{})), \
             mock.patch('opaque_root_removals.prove',return_value={child:dict(name='Main')}) as proof:
            result=partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
                source=Path('source.cf'),platform='8.5.1.1529')['plan']
            self.assertEqual(result['opaque_root_removal_ids'],[child])
            self.assertEqual(result['removed_records'],[child,child+'.0'])
            proof.return_value={child:dict(name='Other')}
            with self.assertRaisesRegex(ValueError,'Native child name differs'):
                partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
                    source=Path('source.cf'),platform='8.5.1.1529')

    def test_root_deletion_uses_native_catalog_order_and_includes_opaque_descendants(self):
        from unittest import mock
        import metadata_identifiers
        root=self.fixture.root_id;catalog=self.fixture.catalog
        child=self.fixture.define('Form','Main','Catalogs/Items/Forms/Main.xml',catalog,runtime='CatalogForm')
        sibling=self.fixture.define('Catalog','Sibling','Catalogs/Sibling.xml',root)
        for oid in (catalog,child):
            name=self.data['objects'][oid]['definition']['path']
            self.data['objects'][oid].update(definition=None,entries=[oid])
            del self.data['files'][name]
            self.data['entries'][oid]=dict(owner_id=oid,status='opaque',outputs=[],version=None)
        self.data['entries'][sibling]=dict(owner_id=sibling,status='supported',outputs=['Catalogs/Sibling.xml'],version=None)
        path=self.materialize(root)
        path.write_bytes(path.read_bytes().replace(b'<Catalog>Items</Catalog>',b''))
        cls=metadata_identifiers.class_id('Catalog')
        with mock.patch('ibcmd_backend.read_records',return_value={root:b'root',catalog:b'catalog'}), \
             mock.patch('native_collections.groups',return_value=('',{cls:[catalog,sibling]},{})) as groups, \
             mock.patch('opaque_root_removals.prove',return_value={catalog:dict(name='Items')}):
            def discover():
                return partial_structure.discover(self.data,self.frozen,self.working,partial_baseline.scan(self.working),
                    source=Path('source.cf'),platform='8.5.1.1529')
            result=discover()['plan']
            self.assertEqual(result['owner_ids'],[root])
            self.assertEqual(set(result['opaque_root_removal_ids']),{catalog,child})
            self.assertEqual(set(result['removed_records']),{catalog,child})
            self.assertNotIn('root_registrations',result)
            for wrong in ([sibling,catalog],[catalog],[catalog,catalog]):
                with self.subTest(wrong=wrong):
                    groups.return_value=('',{cls:wrong},{})
                    with self.assertRaisesRegex(ValueError,'Native child collection differs'):discover()

    def test_parent_deletion_cannot_discard_a_child_property_edit(self):
        child=self.materialize(self.fixture.catalog);child.write_bytes(child.read_bytes().replace(b'</Name>',b'</Name><Comment>local</Comment>'))
        root=self.materialize(self.fixture.root_id);root.write_bytes(root.read_bytes().replace(b'<Catalog>Items</Catalog>',b''))
        with self.assertRaisesRegex(ValueError,'competing local edits'):self.discover()

    def test_old_name_can_be_reused_by_a_new_uuid_in_the_same_rename(self):
        old=self.materialize(self.fixture.catalog);raw=old.read_bytes();new=self.working/'Catalogs/Renamed.xml'
        new.write_bytes(raw.replace(b'<Name>Items',b'<Name>Renamed'));replacement=str(uuid.uuid4())
        old.write_bytes(raw.replace(self.fixture.catalog.encode(),replacement.encode()))
        root=self.materialize(self.fixture.root_id);root.write_bytes(root.read_bytes().replace(b'<Catalog>Items</Catalog>',b'<Catalog>Renamed</Catalog><Catalog>Items</Catalog>'))
        result=self.discover();self.assertEqual(result['plan']['new_ids'],[replacement]);self.assertEqual(result['plan']['removed_ids'],[])
        self.assertEqual(result['plan']['submitted_files']['Catalogs/Items.xml']['owner_ids'],[replacement])


if __name__=='__main__':unittest.main()
