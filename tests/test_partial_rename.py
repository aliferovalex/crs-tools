"""Stored rename packets retain UUIDs while moving complete XML ownership."""
import copy,os,re,shutil,sys,unittest,uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
import test_partial_structure_preparation as fixtures
from crs_tools.changes import xml_compare


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialRenameTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.PartialStoredPreparationTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.case

    def materialize(self,ids):
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=ids))

    def prepare_without_branches(self, original, compiled, omitted, paths):
        import tempfile

        before = self.model.verify_packet(original, compiled)
        with tempfile.TemporaryDirectory() as work:
            for path in paths:
                self.assertIn(self.case.working.resolve(), path.resolve().parents)
                shutil.move(str(path), str(Path(work)/path.name))
            packet, candidate = self.model.prepare()
        self.assertEqual(candidate['frozen_branch_ids'], sorted(omitted))
        after = self.model.verify_packet(packet, candidate)
        self.assertEqual({key: value[1:] for key, value in before.items()},
                         {key: value[1:] for key, value in after.items()})
        self.assertEqual({row['id'] for row in original['requested']}, {row['id'] for row in packet['requested']})
        self.assertEqual(original.get('retained_form_verification'), packet.get('retained_form_verification'))
        self.assertFalse(packet['new_ids'] or packet['removed_ids'])
        return packet, candidate

    def rename(self,oid,name,*,keep_old=False,materialize=True):
        row=self.case.coverage['objects'][oid];definition=row['definition'];old_name=definition['name'];parent=row['parent_id']
        subtree={oid};pending=[oid]
        while pending:
            owner=pending.pop()
            for child,item in self.case.coverage['objects'].items():
                if item['parent_id']==owner:subtree.add(child);pending.append(child)
        parent_definition=self.case.coverage['objects'][parent]['definition']
        if materialize:self.materialize([*subtree,parent] if parent_definition else list(subtree))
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
        for path in paths:
            if xml_compare.xml_source_file(path.relative_to(self.case.working)):
                path.write_text(path.read_text(encoding='utf-8-sig').replace(old_name,name),encoding='utf-8')
        if parent_definition is None:return old,new
        parent_path=self.case.working/parent_definition['path']
        from crs_tools.formats import xml_namespaces
        raw=parent_path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        matches=[node for node in tree[0].find(q+'ChildObjects') if node.tag==q+definition['kind'] and node.text==old_name]
        self.assertEqual(len(matches),1)
        pattern=r'(<(?:[\w.-]+:)?'+re.escape(definition['kind'])+r'>)'+re.escape(old_name)+r'(</(?:[\w.-]+:)?'+re.escape(definition['kind'])+r'>)'
        changed,count=re.subn(pattern,lambda match:match[1]+name+match[2],raw)
        self.assertEqual(count,1);parent_path.write_text(changed,encoding='utf-8')
        for path,row in self.case.coverage['files'].items():
            if xml_compare.xml_source_file(path) and path!=parent_path.relative_to(self.case.working).as_posix() and row['owner_ids']==[parent]:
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

    def test_registration_rename_preserves_native_root_unless_its_properties_change(self):
        from crs_tools.formats import cf_records
        from crs_tools.formats import xml_namespaces

        root = self.case.ids['Configuration']
        self.rename(self.case.ids['Catalog'], 'RootRegistrationRename')
        dto, compiled = self.model.prepare()
        self.assertIn(root, compiled['preserved_body_ids'])
        self.assertNotIn(root, dto['changed_ids'])
        records = cf_records.read_records(compiled['compiled_cf'], {root, 'versions'})
        self.assertEqual(records[root], self.case.image[root])
        self.assertEqual(repository_cache.versions(records['versions'])[root],
                         repository_cache.versions(self.case.image['versions'])[root])

        path = self.case.working/'Configuration.xml'
        original = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(original)
        q = '{'+xml_namespaces.MD+'}'
        tree[0].find(q+'Properties/'+q+'Comment').text = 'Changed alongside registration'
        path.write_text(xml_namespaces.render(tree, original, scopes), encoding='utf-8')
        dto, compiled = self.model.prepare()
        self.assertIn(root, compiled['changed_records'])
        self.assertIn(root, self.model.verify_packet(dto, compiled))

    def test_common_form_rename_preserves_layout_and_updates_homepage(self):
        oid=self.case.ids['CommonForm'];old,new=self.rename(oid,'RenamedPage')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertEqual(native.val(sent[oid][0][0][9]),'RenamedPage')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==oid))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists())
        self.assertIn('CommonForm.RenamedPage',(self.case.working/'Ext/HomePageWorkArea.xml').read_text(encoding='utf-8-sig'))
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_common_form_rename_updates_homepage_only_in_basis(self):
        from crs_tools.formats import cf_records
        from crs_tools.metadata import native_resource_references

        oid=self.case.ids['CommonForm']
        path='Ext/HomePageWorkArea.xml'
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
        original=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        self.assertIn(oid,native_resource_references.home_page_forms(original))
        old,new=self.rename(oid,'RenamedPage')
        (self.case.working/path).unlink()
        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(native.val(packet[oid][0][0][9]),new.stem)
        records=cf_records.read_records(compiled['compiled_cf'],{key,'versions'})
        self.assertEqual(records[key],original)
        self.assertEqual(repository_cache.versions(records['versions'])[key],version)
        self.assertNotIn(key,compiled['changed_records'])
        self.model.advance(dto,compiled)
        saved=Path(self.case.basis['baseline_directory'])/path
        self.assertIn('CommonForm.RenamedPage',saved.read_text(encoding='utf-8-sig'))
        self.assertFalse(old.exists())
        self.assertFalse((self.case.working/path).exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_subsystem_rename_updates_main_section_only_in_basis(self):
        from crs_tools.formats import cf_records
        from crs_tools.metadata import native_resource_references

        oid,*_=self.add_nested_subsystems()
        self.materialize([self.case.ids['Configuration']])
        name=self.case.coverage['objects'][oid]['definition']['name']
        path='Ext/MainSectionCommandInterface.xml'
        interface=self.case.working/path
        interface.parent.mkdir(parents=True,exist_ok=True)
        interface.write_text(
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
            '<SubsystemsOrder><Subsystem>Subsystem.'+name+'</Subsystem></SubsystemsOrder></CommandInterface>',
            encoding='utf-8')
        self.model.advance(*self.model.prepare())
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
        original=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        links,_=native_resource_references.command_interface_slots(original)
        self.assertIn(oid,links['Subsystem'])
        old,new=self.rename(oid,'RenamedInterfaceSubsystem')
        interface.unlink()

        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(native.val(packet[oid][0][0][9]),new.stem)
        records=cf_records.read_records(compiled['compiled_cf'],{key,'versions'})
        self.assertEqual(records[key],original)
        self.assertEqual(repository_cache.versions(records['versions'])[key],version)
        self.assertNotIn(key,compiled['changed_records'])
        self.model.advance(dto,compiled)
        saved=Path(self.case.basis['baseline_directory'])/path
        self.assertIn('Subsystem.RenamedInterfaceSubsystem',saved.read_text(encoding='utf-8-sig'))
        self.assertFalse(old.exists())
        self.assertFalse(interface.exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_renamed_selectors_in_main_section_only_in_basis(self):
        from crs_tools.formats import cf_records
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import xml_metadata_references
        from crs_tools.formats import xml_namespaces
        from test_web_services import register

        children={
            'Role':('Roles','VisibilityRole',''),
            'CommandGroup':('CommandGroups','NavigationGroup',
                            '<Representation>Auto</Representation><ToolTip/><Picture/><Category>NavigationPanel</Category>'),
            'CommonCommand':('CommonCommands','VisibleCommand',
                             '<Group>FormCommandBarImportant</Group><Representation>Auto</Representation>'
                             '<ToolTip/><Picture/><Shortcut/><IncludeHelpInContents>false</IncludeHelpInContents>'
                             '<CommandParameterType/><ParameterUseMode>Single</ParameterUseMode><ModifiesData>false</ModifiesData>'
                             '<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior>'),
        }
        ids={}
        configuration=self.model.fixture.root
        for kind,(folder,name,properties) in children.items():
            path=self.case.working/folder/(name+'.xml')
            path.parent.mkdir(parents=True,exist_ok=True)
            ids[kind]=str(uuid.uuid4())
            path.write_text(
                f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21"><{kind} uuid="{ids[kind]}">'
                f'<Properties><Name>{name}</Name><Synonym/><Comment/>{properties}</Properties></{kind}></MetaDataObject>',
                encoding='utf-8')
            register(configuration,kind,name)
        self.model.advance(*self.model.prepare())

        ids['Catalog']=self.case.ids['Catalog']
        catalog=self.case.coverage['objects'][ids['Catalog']]['definition']['name']
        page='Ext/MainSectionCommandInterface.xml'
        interface=self.case.working/page
        standard=f'Catalog.{catalog}.StandardCommand.OpenList'
        create=f'Catalog.{catalog}.StandardCommand.Create'
        interface.write_text(
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"'
            f' xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
            '<CommandsVisibility><Command name="CommonCommand.VisibleCommand"><Visibility><xr:Common>true</xr:Common>'
            '<xr:Value name="Role.VisibilityRole">false</xr:Value></Visibility></Command>'
            f'<Command name="{create}"><Visibility><xr:Common>false</xr:Common></Visibility></Command></CommandsVisibility>'
            f'<CommandsPlacement><Command name="{standard}"><CommandGroup>CommandGroup.NavigationGroup</CommandGroup>'
            '<Placement>Manual</Placement></Command></CommandsPlacement>'
            '<GroupsOrder><Group>CommandGroup.NavigationGroup</Group></GroupsOrder></CommandInterface>',encoding='utf-8')
        self.model.advance(*self.model.prepare())
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[page])
        original=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        links,selectors=native_resource_references.command_interface_slots(original)
        self.assertIn(ids['Role'],links['Role'])
        self.assertIn(ids['CommandGroup'],links['CommandGroup'])
        self.assertEqual(selectors,{(0,ids['CommonCommand']),(0,ids['Catalog']),(1,ids['Catalog'])})

        self.materialize([self.case.ids['Configuration'],*ids.values()])
        for kind,oid in ids.items():
            self.rename(oid,'Renamed'+kind,materialize=False)
        interface.unlink()
        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        for kind,oid in ids.items():
            self.assertEqual(native.val(packet[oid][0][0][9]),'Renamed'+kind)
        records=cf_records.read_records(compiled['compiled_cf'],{key,'versions'})
        self.assertEqual(records[key],original)
        self.assertEqual(repository_cache.versions(records['versions'])[key],version)
        self.assertNotIn(key,compiled['changed_records'])
        self.model.advance(dto,compiled)
        saved=Path(self.case.basis['baseline_directory'])/page
        references,_=xml_metadata_references.read(saved.read_text(encoding='utf-8-sig'))
        self.assertEqual(references,{(selector,'MDObjectRef') for selector in (
            'Role.RenamedRole','CommandGroup.RenamedCommandGroup','CommonCommand.RenamedCommonCommand',
            'Catalog.RenamedCatalog.StandardCommand.OpenList','Catalog.RenamedCatalog.StandardCommand.Create')})
        self.assertFalse(interface.exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_inline_commands_follow_renamed_owner_in_frozen_main_section(self):
        self.verify_inline_commands_in_frozen_interface(rename_owner=True)

    def test_inline_command_rename_with_root_edit_and_frozen_main_section(self):
        self.verify_inline_commands_in_frozen_interface(rename_owner=False)

    def test_inline_command_rename_with_subsystem_edit_and_frozen_interface(self):
        self.verify_inline_commands_in_frozen_interface(rename_owner=False, owned_interface=True)

    def seed_inline_command_interface(self, *, owned_interface, retained_catalog=None, rebind_content=False):
        from crs_tools.formats import xml_namespaces

        owner=self.case.ids['Catalog']
        declaration=self.case.materialize('Catalog')
        metadata,_=xml_namespaces.parse(declaration.read_text(encoding='utf-8-sig'))
        q='{'+xml_namespaces.MD+'}'
        catalog=metadata[0].findtext(q+'Properties/'+q+'Name')
        commands={node.findtext(q+'Properties/'+q+'Name'):node.get('uuid')
                  for node in metadata[0].findall(q+'ChildObjects/'+q+'Command')}
        self.assertGreaterEqual(len(commands),2)
        path='Ext/MainSectionCommandInterface.xml'
        edited_owner=self.case.ids['Configuration']
        edited_path='Configuration.xml'
        if owned_interface:
            from test_web_services import register

            edited_owner=str(uuid.uuid4())
            edited_path='Subsystems/InlineCommandSection.xml'
            path='Subsystems/InlineCommandSection/Ext/CommandInterface.xml'
            subsystem=self.case.working/edited_path
            subsystem.parent.mkdir(parents=True,exist_ok=True)
            members=[retained_catalog or catalog]
            if rebind_content:members.append(catalog)
            content='<Content>'+''.join(f'<xr:Item xsi:type="xr:MDObjectRef">Catalog.{name}</xr:Item>'
                                        for name in members)+'</Content>'
            comment=owner if rebind_content else ''
            subsystem.write_text(
                f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}" '
                f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21"><Subsystem uuid="{edited_owner}">'
                f'<Properties><Name>InlineCommandSection</Name><Synonym/><Comment>{comment}</Comment>'
                '<IncludeHelpInContents>false</IncludeHelpInContents>'
                '<IncludeInCommandInterface>true</IncludeInCommandInterface><UseOneCommand>false</UseOneCommand>'
                f'<Explanation/><Picture/>{content}'
                '</Properties></Subsystem></MetaDataObject>',encoding='utf-8')
            register(self.model.fixture.root,'Subsystem','InlineCommandSection')
        interface=self.case.working/path
        interface.parent.mkdir(parents=True,exist_ok=True)
        nodes=''.join(f'<Command name="Catalog.{catalog}.Command.{name}">'
                      '<Visibility><xr:Common>true</xr:Common></Visibility></Command>' for name in sorted(commands))
        if retained_catalog:
            nodes+=f'<Command name="Catalog.{retained_catalog}.StandardCommand.OpenList">' \
                '<Visibility><xr:Common>false</xr:Common></Visibility></Command>'
        interface.write_text(
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"'
            f' xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
            f'<CommandsVisibility>{nodes}</CommandsVisibility></CommandInterface>',encoding='utf-8')
        self.model.advance(*self.model.prepare())
        return catalog,commands,declaration,edited_owner,edited_path,path

    def verify_inline_commands_in_frozen_interface(self, *, rename_owner, owned_interface=False):
        from crs_tools.formats import cf_records
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import xml_metadata_references
        from crs_tools.formats import xml_namespaces

        catalog,commands,declaration,edited_owner,edited_path,path=self.seed_inline_command_interface(
            owned_interface=owned_interface)
        owner=self.case.ids['Catalog']
        interface=self.case.working/path
        q='{'+xml_namespaces.MD+'}'
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
        original=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        self.assertEqual(native_resource_references.command_interface_slots(original)[1],
                         {(0,oid) for oid in commands.values()})
        command_modules={key:self.case.image[key] for key,row in self.case.coverage['entries'].items()
                         if row['owner_id']==owner and key.partition('.')[0] in commands.values()}
        self.assertTrue(command_modules)

        target=declaration
        final_owner=catalog
        if rename_owner:
            final_owner='RenamedInlineOwner'
            _, target=self.rename(owner,final_owner)
        before=min(commands)
        after='RenamedEmbeddedCommand'
        raw=target.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        name_node=next(node for node in tree[0].findall(q+'ChildObjects/'+q+'Command/'+q+'Properties/'+q+'Name')
                       if node.text==before)
        name_node.text=after
        target.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        command_directory=target.with_suffix('')/'Commands'/before
        if command_directory.is_dir():
            command_directory.rename(command_directory.with_name(after))
        interface.unlink()
        if not rename_owner:
            config=self.case.working/edited_path
            raw=config.read_text(encoding='utf-8-sig')
            root,scopes=xml_namespaces.parse(raw)
            root[0].find(q+'Properties/'+q+'Comment').text='Edit root with inline command rename'
            config.write_text(xml_namespaces.render(root,raw,scopes),encoding='utf-8')
        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(native.val(packet[owner][0][0][9]),final_owner)
        if not rename_owner:
            self.assertIn(edited_owner,packet)
        records=cf_records.read_records(compiled['compiled_cf'],{key,'versions'}|command_modules.keys())
        self.assertEqual(compiled['projected_command_interfaces'],{key:path})
        self.assertEqual(records[key],original)
        versions=repository_cache.versions(records['versions'])
        self.assertEqual(versions[key],version)
        self.assertEqual({name:records[name] for name in command_modules},command_modules)
        self.assertEqual({name:versions[name] for name in command_modules},
                         {name:self.case.coverage['entries'][name]['version'] for name in command_modules})
        self.model.advance(dto,compiled)
        saved=Path(self.case.basis['baseline_directory'])/path
        references,_=xml_metadata_references.read(saved.read_text(encoding='utf-8-sig'))
        final_names=(commands.keys()-{before})|{after}
        self.assertEqual(references,{(f'Catalog.{final_owner}.Command.{name}','MDObjectRef') for name in final_names})
        if not rename_owner:
            config=Path(self.case.basis['baseline_directory'])/edited_path
            root,_=xml_namespaces.parse(config.read_text(encoding='utf-8-sig'))
            self.assertEqual(root[0].findtext(q+'Properties/'+q+'Comment'),'Edit root with inline command rename')
        self.assertFalse(interface.exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_frozen_subsystem_interface_rebinds_commands_of_replaced_catalog(self):
        self.verify_frozen_interface_for_catalog_replacement(owned_interface=True)

    def test_frozen_main_section_rebinds_commands_of_replaced_catalog(self):
        self.verify_frozen_interface_for_catalog_replacement(owned_interface=False)

    def test_frozen_interface_rebinds_commands_with_native_only_subsystem(self):
        self.verify_frozen_interface_for_catalog_replacement(owned_interface=True, hide_owner=True)

    def test_native_only_subsystem_rebinds_content_and_command_interface_together(self):
        self.verify_frozen_interface_for_catalog_replacement(owned_interface=True,hide_owner=True,rebind_content=True)

    def verify_frozen_interface_for_catalog_replacement(self, *, owned_interface, hide_owner=False, rebind_content=False):
        from contextlib import nullcontext
        from xml.etree import ElementTree as ET
        from crs_tools.metadata import native_object_reader
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import standalone_exchange
        from crs_tools.changes import xml_metadata_references
        from crs_tools.formats import xml_namespaces

        retained=set()
        retained_catalog='RetainedInterfaceCatalog' if hide_owner else None
        if retained_catalog:
            retained_id,_=self.model.fixture.clone('Catalog',retained_catalog)
            retained.add((0,retained_id))
        catalog,before,_,interface_owner,owner_path,path=self.seed_inline_command_interface(
            owned_interface=owned_interface,retained_catalog=retained_catalog,rebind_content=rebind_content)
        owner=self.case.ids['Catalog']
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
        self.assertEqual(native_resource_references.command_interface_slots(self.case.image[key])[1],
                         {(0,oid) for oid in before.values()}|retained)
        hidden={interface_owner,retained_id} if hide_owner else set()
        if hide_owner:
            with self.model.hide_from_export(hidden):
                self.model.initialize_sparse_copy('native-interface-owner')
            self.assertIsNone(self.case.coverage['objects'][interface_owner]['definition'])
            self.assertEqual(self.case.coverage['entries'][key]['outputs'],[path])
        replacement,declaration=self.model.fixture.clone('Catalog',catalog,register=False)
        final=ET.fromstring(declaration.read_bytes())[0]
        q='{'+xml_namespaces.MD+'}'
        after={node.findtext(q+'Properties/'+q+'Name'):node.get('uuid')
               for node in final.findall(q+'ChildObjects/'+q+'Command')}
        self.assertEqual(before.keys(),after.keys())
        self.assertFalse(set(before.values())&set(after.values()))
        interface=self.case.working/path
        interface.unlink(missing_ok=hide_owner)

        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[owner])
        proof=compiled['resource_reference_retargets'][key]
        self.assertEqual(proof,dict(owner_id=interface_owner,path=path,role='command-interface',
                                    references={oid:after[name] for name,oid in before.items()}))
        self.assertIn(key,compiled['changed_records'])
        self.assertEqual(native_resource_references.command_interface_slots(packet[interface_owner][2][key])[1],
                         {(0,oid) for oid in after.values()}|retained)
        if owned_interface:
            relations=native.metadata_relations(packet[interface_owner][0][0][14])
            self.assertNotIn(owner,relations)
            if hide_owner:
                body=packet[interface_owner][1]
                original=self.case.image[interface_owner]
                if rebind_content:
                    self.assertEqual(native_object_reader.subsystem_content(original),(retained_id,owner))
                    self.assertEqual(native_object_reader.subsystem_content(body),(retained_id,replacement))
                    marker=b'"'+owner.encode()+b'"'
                    token=b'{1,'+owner.encode()+b'}'
                    self.assertIn(marker,original)
                    self.assertIn(marker,body)
                    self.assertEqual(original.count(token),1)
                    self.assertEqual(body,original.replace(token,b'{1,'+replacement.encode()+b'}'))
                    self.assertIn(replacement,relations)
                    self.assertIn(interface_owner,compiled['changed_records'])
                    self.assertEqual(compiled['native_subsystem_content_retargets'][interface_owner]['references'],
                                     {owner:replacement})
                else:
                    self.assertEqual(body,original)
                    self.assertNotIn(interface_owner,compiled['changed_records'])
                binding=compiled['command_interface_context'][key]
                self.assertTrue(binding['opaque'])
                selector=f'Catalog.{retained_catalog}.StandardCommand.OpenList'
                self.assertEqual(binding['before'][selector]['reference_id'],retained_id)
                self.assertEqual(binding['after'][selector]['reference_id'],retained_id)
                self.assertIn(retained_id,relations)
            else:
                self.assertIn(replacement,relations)
            related={path,standalone_exchange.PATH,'ExchangePlans/CRSFormOwnerExchangePlan/Ext/Content.xml'}
            streams={(row['owner_id'],name) for name,row in self.case.coverage['entries'].items()
                     if len(row['outputs'])==1 and row['outputs'][0] in related}
            self.assertEqual(len(streams),3)
            self.verify_agent_content_packet(dto,compiled,{interface_owner,owner},absent={replacement},
                                             streams=streams)
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn(path+' [native references]',diff)
        if rebind_content:self.assertIn(owner_path+' [native references]',diff)
        for name,value in before.items():
            self.assertIn('-'+value,diff)
            self.assertIn('+'+after[name],diff)
        with self.model.hide_from_export(hidden) if hidden else nullcontext():
            self.model.advance(dto,compiled)
        stored=Path(self.case.basis['baseline_directory'])/path
        references,_=xml_metadata_references.read(stored.read_text(encoding='utf-8-sig'))
        expected={(f'Catalog.{catalog}.Command.{name}','MDObjectRef') for name in after}
        if retained_catalog:
            expected.add((f'Catalog.{retained_catalog}.StandardCommand.OpenList','MDObjectRef'))
        self.assertEqual(references,expected)
        self.assertFalse(interface.exists())
        if hide_owner:
            self.assertFalse((self.case.working/owner_path).exists())
            self.assertIsNone(self.case.coverage['objects'][interface_owner]['definition'])
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_owned_form_rename_uses_its_existing_parent_and_keeps_module_version(self):
        owner,form,_=self.model.add_catalog_with_form();dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        old,new=self.rename(form,'RenamedForm');dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(native.val(sent[form][0][0][3]),owner);self.assertEqual(native.val(sent[form][0][0][9]),'RenamedForm')
        self.assertFalse(any(row['action']==1 for row in dto['externals'] if row['object_id']==form))
        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists());self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_owned_form_rename_tracks_replacement_catalog_with_the_same_name(self):
        self.verify_rename_with_catalog_replacement(dynamic_list=False)

    def test_common_form_rename_rebinds_dynamic_list_main_table(self):
        self.verify_rename_with_catalog_replacement(dynamic_list=True)

    def verify_rename_with_catalog_replacement(self, *, dynamic_list):
        from crs_tools.metadata import metadata_type_sets
        from crs_tools.metadata.forms import native_form_reader
        from test_form_reference_types import platform_form

        name = 'ReplacementTargetForRenamedForm'
        if dynamic_list:
            owner = self.case.ids['Configuration']
            form = self.case.ids['CommonForm']
            layout = self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
            xml = platform_form(layout.read_text(encoding='utf-8-sig'),
                                metadata_type_sets.DYNAMIC_LIST, table='Catalog.'+name)
        else:
            catalog = self.case.materialize('Catalog')
            owner = self.case.ids['Catalog']
            form = self.model.add_owned_form(catalog, 'OwnedReplacementForm')
            layout = catalog.with_suffix('')/'Forms/OwnedReplacementForm/Ext/Form.xml'
            xml = platform_form(layout.read_text(encoding='utf-8-sig'), 'cfg:CatalogRef.'+name)
        previous, _ = self.model.fixture.clone('Catalog', name)
        layout.write_bytes(xml.encode())
        self.model.advance(*self.model.prepare())

        _, target = self.rename(form, 'RenamedOwnedRebindingForm')
        replacement, _ = self.model.fixture.clone('Catalog', name, register=False)
        relative = target.with_suffix('').relative_to(self.case.working).as_posix()+'/Ext/Form.xml'
        expected = (self.case.working/relative).read_bytes()
        key = form+'.0'
        plan = self.model.fixture.compile(plan=True)
        proofs = 'form_path_retargets' if dynamic_list else 'form_type_retargets'
        self.assertEqual(plan[proofs][key]['path'], relative)
        dto, compiled = self.model.prepare()
        docs, _, streams = fixtures.packet_objects(dto)[form]
        self.assertEqual(native.val(docs[0][3]), owner)
        self.assertIn(key, streams)
        if dynamic_list:
            tables = native_form_reader.dynamic_list_tables(native_form_reader.bundle(streams[key]))
            self.assertEqual(tables, {'PlatformValue':('0',replacement)})
        relations = native.metadata_relations(docs[0][14])
        self.assertNotIn(previous, relations)
        self.assertIn(replacement, relations)
        receipt = self.model.advance(dto, compiled)
        saved = Path(receipt['baseline_directory'])
        self.assertTrue(xml_compare.file_equal(relative, expected, (saved/relative).read_bytes()))

    def test_configuration_name_changes_without_changing_root_identity_or_paths(self):
        oid=self.case.ids['Configuration'];row=self.case.coverage['objects'][oid]['definition'];path=self.case.working/row['path']
        path.write_text(path.read_text(encoding='utf-8-sig').replace('<Name>'+row['name']+'</Name>','<Name>RenamedConfiguration</Name>'),encoding='utf-8')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids']);self.assertEqual(native.val(sent[oid][0][0][9]),'RenamedConfiguration')
        self.model.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][oid]['definition']['path'],'Configuration.xml')
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def swap_names(self,first,second):
        definitions=[self.case.coverage['objects'][oid]['definition'] for oid in (first,second)]
        kind=definitions[0]['kind'];self.assertEqual(kind,definitions[1]['kind'])
        names=[definition['name'] for definition in definitions]
        replacements={first:(names[0],names[1]),second:(names[1],names[0])}
        staged={}
        for path,row in self.case.coverage['files'].items():
            if len(row['owner_ids'])!=1 or row['owner_ids'][0] not in replacements:continue
            old,new=replacements[row['owner_ids'][0]];target=path.replace('/'+old,'/'+new,1)
            raw=(self.case.working/path).read_bytes()
            if path.endswith('.xml'):raw=raw.decode('utf-8-sig').replace(old,new).encode('utf-8')
            staged[target]=raw
        for path,raw in staged.items():
            file=self.case.working/path;self.assertIn(self.case.working.resolve(),file.resolve().parents);file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(raw)
        from crs_tools.formats import xml_namespaces
        root=self.case.working/'Configuration.xml'
        if not root.is_file():return
        raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}';by_name={names[0]:names[1],names[1]:names[0]}
        for node in tree[0].find(q+'ChildObjects').findall(q+kind):
            node.text=by_name.get(node.text,node.text)
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_two_catalog_names_can_be_swapped_atomically(self):
        first,_=self.model.fixture.clone('Catalog','NewFirst');second,_=self.model.fixture.clone('Catalog','NewSecond')
        self.model.advance(*self.model.prepare());self.swap_names(first,second)
        dto,compiled=self.model.prepare();self.model.verify_packet(dto,compiled);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.model.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][first]['definition']['name'],'NewSecond')
        self.assertEqual(self.case.coverage['objects'][second]['definition']['name'],'NewFirst');self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_swapped_names_rebind_only_submitted_whole_consumers(self):
        import json
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata import native_resource_references
        from crs_tools.metadata import native_streams
        from crs_tools.build import partial_preparation
        from crs_tools.formats import xml_namespaces

        first,_=self.model.fixture.clone('Catalog','FirstSwapCatalog')
        second,_=self.model.fixture.clone('Catalog','SecondSwapCatalog')
        definitions={row['definition']['kind']:(oid,row['definition']['path'])
                     for oid,row in self.case.coverage['objects'].items() if row['definition']}
        constant,constant_name=definitions['Constant'];exchange,exchange_name=definitions['ExchangePlan']
        self.materialize([constant,exchange])
        working=self.case.working;constant_path=working/constant_name
        q='{'+xml_namespaces.MD+'}';raw=constant_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        node=tree[0].find('.//'+q+'Type')
        field=node.find('{'+xml_namespaces.CORE+'}Type')
        field.text='cfg:CatalogRef.FirstSwapCatalog';node[:]=[field]
        constant_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        content_path=working/(exchange_name[:-4]+'/Ext/Content.xml')
        edited,count=re.subn(br'(<Metadata>)Catalog\.[^<]+(</Metadata>)',
            lambda match:match[1]+b'Catalog.FirstSwapCatalog'+match[2],content_path.read_bytes(),count=1)
        self.assertEqual(count,1)
        content_path.write_bytes(edited)
        self.model.advance(*self.model.prepare())

        suffix,=(suffix for suffix,row in native_streams.routes('ExchangePlan').items()
                 if row['codec']=='ExchangePlanContent')
        stream=exchange+suffix
        source={key:self.case.image[key] for key in (constant,stream)}
        versions=repository_cache.versions(self.case.image['versions'])
        self.assertIn(first,native_resource_references.exchange_plan(source[stream]))
        self.swap_names(first,second)
        consumers={working/name:(working/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if set(row['owner_ids'])&{constant,exchange} and (working/name).is_file()}
        for path in consumers:path.unlink()
        try:
            ignored,compilation=self.model.prepare()
            self.assertFalse({constant,exchange}&set(ignored['changed_ids']))
            image=cf_records.read_records(compilation['compiled_cf'],{constant,stream,'versions'})
            self.assertEqual({key:image[key] for key in source},source)
            retained=repository_cache.versions(image['versions'])
            self.assertEqual({key:retained[key] for key in source},{key:versions[key] for key in source})
            candidate=compilation['compiled_cf']
            with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=self.case.compiler,base_cf=candidate))) as compiler:
                exported=compiler.work/'omitted-consumers'
                compiler.export_configuration(candidate,exported,self.case.data['platform'])
                self.assertIn(b'cfg:CatalogRef.SecondSwapCatalog',(exported/constant_name).read_bytes())
        finally:
            for path,raw in consumers.items():path.write_bytes(raw)

        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertTrue({constant,exchange,first,second}<=set(sent))
        old_types=metadata_type_references.type_ids(native.Parser(source[constant].decode('utf-8-sig')).documents())
        self.assertEqual(set(compiled['retargeted_bodies'][constant]),old_types)
        self.assertEqual(compiled['retargeted_streams'][stream],[first])
        for owner in (constant,exchange):
            proof=next(row for row in dto['verification'] if row['id']==owner)
            self.assertIn(second,proof['relations']);self.assertNotIn(first,proof['relations'])
        self.assertIn(second,native_resource_references.exchange_plan(sent[exchange][2][stream]))
        review=Path(compiled['review_file']);saved=review.read_bytes();undisclosed=json.loads(saved)
        undisclosed.pop('retargeted_streams')
        partial_baseline.json_file(review,undisclosed)
        try:
            request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review.read_bytes()))
            with self.assertRaisesRegex(ValueError,'resource reference proof changed'):partial_preparation.prepare(request)
        finally:review.write_bytes(saved)
        self.model.advance(dto,compiled)
        self.assertEqual({path:path.read_bytes() for path in consumers},consumers)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_opaque_root_rebinds_whole_resources_after_form_name_swap(self):
        import json
        from crs_tools.build import partial_preparation
        from crs_tools.changes import standalone_exchange
        from crs_tools.formats import xml_namespaces
        from crs_tools.metadata.native_resource_references import home_page,home_page_values,standalone_content
        from xml.etree import ElementTree as ET

        root=self.case.ids['Configuration']
        first=self.case.ids['CommonForm']
        second,_=self.model.fixture.clone('CommonForm','SecondSwapPage')
        name='Ext/HomePageWorkArea.xml';path=self.case.working/name
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=tree.tag.partition('}')[0]+'}'
        column=next(node for node in tree if node.find(q+'Item') is not None)
        item=copy.deepcopy(column.find(q+'Item'))
        item.find(q+'Form').text='CommonForm.SecondSwapPage'
        column.append(item)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        standalone=self.case.working/standalone_exchange.PATH
        raw=standalone.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        item=ET.Element(standalone_exchange.Q+'UsedItem');tree.insert(0,item)
        first_name=self.case.coverage['objects'][first]['definition']['name']
        ET.SubElement(item,standalone_exchange.Q+'Metadata').text='CommonForm.'+first_name
        standalone.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.model.advance(*self.model.prepare())
        self.model.initialize_opaque_root('opaque-root-name-swap',{root})
        self.materialize([root,first,second])
        path=self.case.working/name;original=path.read_bytes()
        original_standalone=(self.case.working/standalone_exchange.PATH).read_bytes()
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[name])
        standalone_key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[standalone_exchange.PATH])
        source_root=self.case.image[root]
        native_before=home_page_values(self.case.image[key])
        self.assertEqual([native.val(row[1][1]) for row in native_before[3:5]],[first,second])
        self.swap_names(first,second)
        self.assertFalse((self.case.working/'Configuration.xml').exists())
        self.assertEqual(path.read_bytes(),original)
        with self.model.hide_from_export({root}):
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(compiled['opaque_root_retargets'],{key:sorted([first,second]),standalone_key:[first]})
            self.assertEqual(compiled['opaque_root_reference_changes'],{
                key:dict(before=[],after=[]),standalone_key:dict(before=[first],after=[second])})
            self.assertEqual(set(sent),{root,first,second})
            self.assertFalse(dto['new_ids'] or dto['removed_ids'])
            self.assertEqual(set(sent[root][2]),{key,standalone_key})
            self.assertEqual(sent[root][1],source_root)
            stream=sent[root][2][key]
            self.assertEqual(home_page(stream),{first,second})
            self.assertEqual([native.val(row[1][1]) for row in home_page_values(stream)[3:5]],[second,first])
            self.assertIn(second,standalone_content(sent[root][2][standalone_key]))
            self.assertNotIn(first,standalone_content(sent[root][2][standalone_key]))
            self.assertIn(name,compiled['changed_files'])
            self.assertIn('Native record changed: '+name,(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8'))
            review=Path(compiled['review_file']);saved=review.read_bytes();altered=json.loads(saved)
            altered.pop('opaque_root_reference_changes')
            partial_baseline.json_file(review,altered)
            try:
                request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review.read_bytes()))
                with self.assertRaisesRegex(ValueError,'Opaque root reference proof changed'):partial_preparation.prepare(request)
            finally:review.write_bytes(saved)
            result=self.model.advance(dto,compiled)
            self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),original)
            self.assertEqual((Path(result['baseline_directory'])/standalone_exchange.PATH).read_bytes(),original_standalone)
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_catalog_with_owned_form_relocates_descendant_paths_and_protocol_descriptors(self):
        from crs_tools.formats import cf_records

        oid,form,_=self.model.add_catalog_with_form();dto,compiled=self.model.prepare();self.model.advance(dto,compiled)
        before=metadata_context.context_objects(self.case.data['context']);old,new=self.rename(oid,'RenamedOwner')
        dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        self.assertTrue({oid,form}<=set(dto['changed_ids']));self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        descriptor=native.val(sent[form][0][0][15]);self.assertIn('RenamedOwner',descriptor);self.assertNotIn('NewStoredCatalog',descriptor)
        self.assertEqual(native.val(sent[form][0][0][9]),native.val(before[form][0][9]))
        stream = form+'.0'
        self.assertNotIn(stream,compiled['changed_records'])
        self.assertNotIn(stream,sent[form][2])
        records = cf_records.read_records(compiled['compiled_cf'],{stream,'versions'})
        self.assertEqual(records[stream],self.case.image[stream])
        self.assertEqual(repository_cache.versions(records['versions'])[stream],
                         repository_cache.versions(self.case.image['versions'])[stream])

        path = next(new.with_suffix('').rglob('Form.xml'))
        layout = path.read_bytes()
        self.assertIn(b'<AutoCommandBar',layout)
        path.write_bytes(layout.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        try:
            edited, candidate = self.model.prepare()
            self.assertIn(stream,candidate['changed_records'])
            self.assertNotIn(stream,candidate.get('retained_relocated_form_streams',()))
            self.assertIn(stream,self.model.verify_packet(edited,candidate)[form][2])
        finally:
            path.write_bytes(layout)

        self.model.advance(dto,compiled);self.assertFalse(old.exists());self.assertTrue(new.exists())
        self.assertIn('/RenamedOwner/',self.case.coverage['objects'][form]['definition']['path'])
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_document_rename_omits_only_the_unchanged_form(self):
        self.verify_document_rename_with_form()

    def rename_catalog_with_two_forms(self):
        from test_repository_cache import context,snapshot

        owner, first, declaration = self.model.add_catalog_with_form()
        second = self.model.add_owned_form(declaration.parents[1].with_suffix('.xml'),'Second')
        self.model.advance(*self.model.prepare())
        objects = metadata_context.context_objects(self.case.data['context'])
        owner_header = objects[owner][0]
        prefix = f'{native.val(owner_header[2])}.{native.val(owner_header[9])}'
        owner_header[15] = native.atom(prefix,True)
        for oid in (first,second):
            form = objects[oid][0]
            form[15] = native.atom(f'{prefix}.{native.val(form[2])}.{native.val(form[9])}',True)
        self.case.data['context'] = context(objects)
        for oid in (owner,first,second):
            docs = objects[oid]
            streams = {native.val(key):self.case.image[native.val(key)] for key in docs[0][11][1::2]}
            self.case.data['snapshots'][oid] = snapshot(oid,docs,self.case.image[oid],streams)

        _, renamed = self.rename(owner,'RenamedCatalogWithTwoForms')
        return owner, first, second, renamed

    def test_sparse_rename_retains_one_branch_and_includes_the_explicit_form_edit(self):
        owner, first, second, renamed = self.rename_catalog_with_two_forms()
        forms = renamed.with_suffix('')/'Forms'
        layout = forms/'Second/Ext/Form.xml'
        layout.write_bytes(layout.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        packet, compiled = self.prepare_without_branches(*self.model.prepare(), [first],
                                                         [forms/'Main.xml', forms/'Main'])
        self.assertEqual(set(packet['changed_ids']), {owner, second})
        self.assertEqual(packet['review']['implicit_catalog_form_ids'], [first])
        self.assertIn(second+'.0', compiled['changed_records'])
        self.assertNotIn(first+'.0', compiled['changed_records'])
        self.model.advance(packet, compiled)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_sparse_rename_rejects_competing_old_child_resource(self):
        _, _, _, renamed = self.rename_catalog_with_two_forms()
        forms = renamed.with_suffix('')/'Forms'
        (forms/'Main.xml').unlink()
        layout = forms/'Main/Ext/Form.xml'
        stale = renamed.parent/'NewStoredCatalog/Forms/Main/Ext/Form.xml'
        stale.parent.mkdir(parents=True,exist_ok=True)
        stale.write_bytes(layout.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>true</AutoTitle><AutoCommandBar',1))
        layout.write_bytes(layout.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        with self.assertRaisesRegex(ValueError, 'Missing or inconsistent new partial declaration'):
            self.model.fixture.compile(True)

    def test_sparse_rename_with_only_the_edited_layout(self):
        self.verify_sparse_rename_resource('layout')

    def test_sparse_rename_with_only_the_edited_module(self):
        self.verify_sparse_rename_resource('module')

    def test_sparse_rename_binds_nested_attachment_after_registration(self):
        owner, form, definition = self.model.add_catalog_with_form()
        ext = definition.with_suffix('')/'Ext'
        (ext/'Help.xml').write_bytes(
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        (ext/'Help/_files').mkdir(parents=True)
        (ext/'Help/_files/note.bin').write_bytes(b'old attachment')
        (ext/'Help/ru.html').write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>First page</body></html>')
        (ext/'Form').mkdir(exist_ok=True)
        (ext/'Form/Module.bsl').write_bytes(b'// Retained form module')
        self.model.advance(*self.model.prepare())
        layout, help_key = form+'.0', form+'.1'
        versions = {key:self.case.coverage['entries'][key]['version'] for key in (layout,help_key)}
        original_layout = self.case.image[layout]
        _, renamed = self.rename(owner, 'RenamedCatalog')
        declaration = renamed.with_suffix('')/'Forms/Main.xml'
        ext = declaration.with_suffix('')/'Ext'
        attachment = ext/'Help/_files/note.bin'
        attachment.write_bytes(b'edited attachment')
        control, expanded = self.model.prepare()
        before = self.model.verify_packet(control, expanded)
        omitted = [declaration, ext/'Form.xml', ext/'Form/Module.bsl', ext/'Help.xml', ext/'Help/ru.html']
        expected = {p.relative_to(self.case.working).as_posix():p.read_bytes() for p in omitted+[attachment]}
        for path in omitted:
            path.unlink()
        dto, compiled = self.model.prepare()
        sent = self.model.verify_packet(dto, compiled)
        self.assertEqual(set(compiled['inherited_relocation_files']),
                         {p.relative_to(self.case.working).as_posix() for p in omitted})
        self.assertEqual(set(compiled['changed_records']), {owner,help_key})
        self.assertEqual(set(sent[form][2]), {help_key})
        self.assertEqual({k:v[1:] for k,v in sent.items()}, {k:v[1:] for k,v in before.items()})
        self.assertEqual({r['id'] for r in dto['requested']}, {r['id'] for r in control['requested']})
        result = self.model.advance(dto, compiled)
        self.assertEqual(self.case.image[layout], original_layout)
        self.assertEqual(self.case.coverage['entries'][layout]['version'], versions[layout])
        self.assertNotEqual(self.case.coverage['entries'][help_key]['version'], versions[help_key])
        for name, content in expected.items():
            saved = Path(result['baseline_directory'])/name
            self.assertTrue(xml_compare.file_equal(name, content, saved.read_bytes()), name)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def verify_sparse_rename_resource(self, edit):
        owner, form, definition = self.model.add_catalog_with_form()
        module = definition.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Initial module')
        self.model.advance(*self.model.prepare())
        _, renamed = self.rename(owner, 'RenamedCatalog')
        declaration = renamed.with_suffix('')/'Forms/Main.xml'
        layout = declaration.with_suffix('')/'Ext/Form.xml'
        module = layout.with_suffix('')/'Module.bsl'
        if edit == 'layout':
            layout.write_bytes(layout.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
            missing = module
        else:
            module.write_bytes(b'// Form module change')
            missing = layout
        full, expanded = self.model.prepare()
        control = self.model.verify_packet(full, expanded)
        expected = {path.relative_to(self.case.working).as_posix():path.read_bytes()
                    for path in (declaration, layout, module)}
        declaration.unlink()
        missing.unlink()
        packet, compiled = self.model.prepare()
        sent = self.model.verify_packet(packet, compiled)
        self.assertEqual(set(compiled['inherited_relocation_files']),
                         {p.relative_to(self.case.working).as_posix() for p in (declaration, missing)})
        self.assertEqual(set(sent), {owner, form})
        self.assertEqual(set(sent[form][2]), {form+'.0'})
        self.assertEqual({key:value[1:] for key,value in control.items()},
                         {key:value[1:] for key,value in sent.items()})
        self.assertEqual({row['id'] for row in full['requested']}, {row['id'] for row in packet['requested']})
        result = self.model.advance(packet, compiled)
        for path, raw in expected.items():
            self.assertTrue(xml_compare.file_equal(path, raw, (Path(result['baseline_directory'])/path).read_bytes()))
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_catalog_rename_omits_only_unchanged_forms_with_derived_paths(self):
        owner, first, second, renamed = self.rename_catalog_with_two_forms()
        dto, compiled = self.model.prepare()
        sent = self.model.verify_packet(dto,compiled)
        self.assertIn(owner,sent)
        self.assertFalse({first,second}&sent.keys())
        self.assertFalse({first,second}&{row['id'] for row in dto['requested']})
        self.assertEqual(dto['review']['implicit_catalog_form_ids'],sorted([first,second]))
        self.assertEqual({row['id'] for row in dto['retained_form_verification']},{first,second})
        self.assertEqual(tuple(dict(metadata_context.children(sent[owner][0][0]))),(first,second))

        layout = renamed.with_suffix('')/'Forms/Second/Ext/Form.xml'
        original = layout.read_bytes()
        layout.write_bytes(original.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        try:
            edited, candidate = self.model.prepare()
            edited_objects = self.model.verify_packet(edited,candidate)
            self.assertNotIn(first,edited_objects)
            self.assertIn(second+'.0',edited_objects[second][2])
            self.assertEqual(edited['review']['implicit_catalog_form_ids'],[first])
            self.assertEqual([row['id'] for row in edited['retained_form_verification']],[first])
        finally:
            layout.write_bytes(original)
        self.model.advance(dto,compiled)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_document_rename_omits_the_unchanged_form_on_older_build(self):
        self.verify_document_rename_with_form(platform='8.5.1.1150')

    def verify_document_rename_with_form(self, *, platform=None):
        from test_repository_cache import context,snapshot

        owner = next(oid for oid,row in self.case.coverage['objects'].items()
                     if row['definition'] and row['definition']['kind']=='Document')
        self.materialize([owner])
        declaration = self.case.working/self.case.coverage['objects'][owner]['definition']['path']
        form = self.model.add_owned_form(declaration,'RenameDependent')
        self.model.advance(*self.model.prepare())
        if platform is not None:
            state,_ = self.case.cache.load_state()
            self.case.cache.publish(self.case.image,dict(state,platform=platform))
            self.case.data['platform'] = platform
            self.model.initialize_sparse_copy('earlier-build-document-rename')
        objects = metadata_context.context_objects(self.case.data['context'])
        owner_header, form_header = objects[owner][0], objects[form][0]
        owner_path = f'{native.val(owner_header[2])}.{native.val(owner_header[9])}'
        owner_header[15] = native.atom(owner_path,True)
        form_header[15] = native.atom(f'{owner_path}.{native.val(form_header[2])}.RenameDependent',True)
        self.case.data['context'] = context(objects)
        for oid in (owner,form):
            docs = objects[oid]
            streams = {native.val(key):self.case.image[native.val(key)] for key in docs[0][11][1::2]}
            self.case.data['snapshots'][oid] = snapshot(oid,docs,self.case.image[oid],streams)

        _, renamed = self.rename(owner,'RenamedDocumentWithForm')
        dto, compiled = self.model.prepare()
        sent = self.model.verify_packet(dto,compiled)
        self.assertIn(owner,sent)
        self.assertNotIn(form,sent)
        self.assertNotIn(form,{row['id'] for row in dto['requested']})
        self.assertNotIn(form,{row['id'] for row in dto['source_descriptions']})
        self.assertEqual(dto['review']['implicit_document_form_ids'],[form])
        self.assertIn(form,dict(metadata_context.children(sent[owner][0][0])))

        if platform is not None:
            old_context = self.case.data['context']
            old_snapshot = self.case.data['snapshots'][form]
            form_header[15] = native.atom(owner_path+native.val(form_header[2])+'.RenameDependent',True)
            self.case.data['context'] = context(objects)
            self.case.data['snapshots'][form] = snapshot(form,objects[form],self.case.image[form],streams)
            try:
                fallback, fallback_cf = self.model.prepare()
                self.assertIn(form,self.model.verify_packet(fallback,fallback_cf))
                self.assertNotIn('implicit_document_form_ids',fallback['review'])
            finally:
                self.case.data['context'] = old_context
                self.case.data['snapshots'][form] = old_snapshot

        path = next(renamed.with_suffix('').rglob('Form.xml'))
        layout = path.read_bytes()
        self.assertIn(b'<AutoCommandBar',layout)
        path.write_bytes(layout.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        try:
            edited, candidate = self.model.prepare()
            self.assertIn(form,self.model.verify_packet(edited,candidate))
            self.assertIn(form,{row['id'] for row in edited['requested']})
            self.assertTrue(any(row['object_id']==form and row['action']==1 for row in edited['externals']))
            self.assertNotIn('implicit_document_form_ids',edited['review'])
        finally:
            path.write_bytes(layout)

        if platform is None:
            import json
            from crs_tools.build import partial_structure_preparation

            dto, compiled = self.prepare_without_branches(dto, compiled, [form], [renamed.with_suffix('')])
            review_path = Path(compiled['review_file'])
            review = json.loads(review_path.read_bytes())
            review['frozen_branch_ids'].append(owner)
            with self.assertRaisesRegex(ValueError, 'review differs'):
                partial_structure_preparation.reviewed_structure(
                    review, self.case.coverage, Path(self.case.basis['baseline_directory']),
                    review_path.parent/'submitted', source=self.case.cache.load_state()[1])
        self.model.advance(dto,compiled)
        self.assertIn('/RenamedDocumentWithForm/',self.case.coverage['objects'][form]['definition']['path'])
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
            from crs_tools.build import partial_preparation
            with self.assertRaisesRegex(ValueError,'Unrecognized source descriptor prefix'):
                partial_preparation.prepare(request)
            self.model.advance(dto,compiled)
            self.assertEqual({key:self.case.image[key] for key in keys},before)
            self.assertFalse(old.exists());self.assertTrue(new.exists())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_catalog_rename_relocates_exported_layout_without_the_form_declaration(self):
        owner,form,definition=self.model.add_catalog_with_form()
        module=definition.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir(parents=True)
        module.write_bytes(b'// Fixture form module')
        self.model.advance(*self.model.prepare())
        with self.model.hide_from_export({form}):
            self.model.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            key=form+'.0'
            old_paths=self.case.coverage['entries'][key]['outputs']
            old_path,=(name for name in old_paths if name.endswith('/Ext/Form.xml'))
            new_paths={name.replace('/NewStoredCatalog/','/RenamedPartialOwner/',1):name for name in old_paths}
            new_path,=(name for name in new_paths if name.endswith('/Ext/Form.xml'))
            self.assertTrue(any(name.endswith('/Ext/Form/Module.bsl') for name in new_paths))
            original=Path(self.case.basis['baseline_directory'])
            raw=(original/old_path).read_bytes()
            before={name:self.case.image[name] for name in (form,key)}
            version=self.case.coverage['entries'][key]['version']
            self.rename(owner,'RenamedPartialOwner')
            moved=self.case.working/new_path
            self.assertTrue(xml_compare.file_equal(new_path,raw,moved.read_bytes()))
            self.assertEqual(self.model.fixture.compile(True)['carried_exports'],dict.fromkeys(new_paths,key))
            self.assertIn(b'<Attributes/>',raw)
            moved.write_bytes(raw.replace(b'<Attributes/>',
                b'<Attributes><Attribute id="7" name="First"/><Attribute id="7" name="Second"/></Attributes>'))
            with self.assertRaisesRegex(ValueError,'Duplicate or invalid compiled control ID'):
                self.model.fixture.compile(True)
            for name in new_paths:(self.case.working/name).unlink()
            plan=self.model.fixture.compile(True)
            self.assertEqual(plan['carried_exports'],dict.fromkeys(new_paths,key))
            self.assertIn(old_path,plan['deleted_files'])
            self.assertIn(new_path,plan['changed_files'])
            self.assertIn(dict(name=key,path=new_path,owner_id=form,option='preserve-resource'),plan['routed_records'])

            dto,compiled=self.model.prepare()
            diff=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
            self.assertIn('rename from '+old_path,diff)
            self.assertIn('rename to '+new_path,diff)
            sent=self.model.verify_packet(dto,compiled)
            self.assertIn('RenamedPartialOwner',native.val(sent[form][0][0][15]))
            self.assertEqual(sent[form][1:],(before[form],{}))
            self.assertFalse(any(row['object_id']==form and row['action']==1 for row in dto['externals']))
            self.assertEqual((Path(compiled['review_file']).parent/'submitted'/new_path).read_bytes(),raw)
            self.model.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            self.assertEqual(set(self.case.coverage['entries'][key]['outputs']),set(new_paths))
            self.assertEqual(self.case.coverage['entries'][key]['version'],version)
            self.assertEqual({name:self.case.image[name] for name in (form,key)},before)
            promoted=Path(self.case.basis['baseline_directory'])
            for new,old in new_paths.items():
                self.assertNotIn(old,self.case.coverage['files'])
                self.assertEqual((promoted/new).read_bytes(),(original/old).read_bytes())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_relocated_opaque_form_rebinds_to_replacement_from_frozen_layout(self):
        self.verify_carried_form_rebinding(opaque_root=False)

    def test_relocated_opaque_form_rebinds_without_root_xml(self):
        self.verify_carried_form_rebinding(opaque_root=True)

    def verify_carried_form_rebinding(self, *, opaque_root):
        from crs_tools.changes import partial_form_files
        from test_form_reference_types import platform_form

        owner, form, definition = self.model.add_catalog_with_form()
        key = form+'.0'
        name = 'SparseRetargetCatalog'
        previous, _ = self.model.fixture.clone('Catalog', name)
        layout = definition.with_suffix('')/'Ext/Form.xml'
        raw = layout.read_text(encoding='utf-8-sig')
        xml = platform_form(raw, 'cfg:CatalogRef.'+name, 'cfg:CatalogRef.NewStoredCatalog')
        layout.write_bytes(xml.encode())
        module = layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir(parents=True)
        bsl = b'Procedure FixtureModule()\r\nEndProcedure\r\n'
        module.write_bytes(bsl)
        self.model.advance(*self.model.prepare())

        root = self.case.ids['Configuration']
        hidden = {form,root} if opaque_root else {form}
        with self.model.hide_from_export(hidden):
            if opaque_root:
                self.model.initialize_opaque_root('sparse-form-retarget-opaque-root',hidden)
            else:
                self.model.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            form_body = self.case.image[form]
            old_path, = (path for path in self.case.coverage['entries'][key]['outputs']
                         if path.endswith('/Ext/Form.xml'))
            self.rename(owner, 'RenamedSparseOwner')
            replacement, _ = self.model.fixture.clone('Catalog', name, register=False)
            if opaque_root:
                from crs_tools.changes import root_registration_edits as registrations

                state, source = self.case.cache.load_state()
                catalogs = registrations.template(self.case.coverage,source,state['platform'])['collections']['Catalog']
                catalogs['after'] = [replacement if oid==previous else oid for oid in catalogs['after']]
                partial_baseline.json_file(self.case.working/registrations.PLAN_FILE,
                    dict(schema=1,collections=dict(Catalog=catalogs)))
            new_path = old_path.replace('/NewStoredCatalog/','/RenamedSparseOwner/',1)
            target_xml = (self.case.working/new_path).read_bytes()
            self.assertIn(b'cfg:CatalogRef.RenamedSparseOwner',target_xml)
            target_module = new_path.removesuffix('.xml')+'/Module.bsl'
            for path in (new_path,target_module):
                (self.case.working/path).unlink()
            plan = self.model.fixture.compile(plan=True)
            self.assertIn(form,plan['external_snapshot_ids'])
            self.assertEqual(plan['form_type_retargets'][key]['path'],new_path)
            self.assertNotIn(old_path,plan['submitted_files'])
            self.assertIn(dict(name=key, path=new_path, owner_id=form, option=partial_form_files.OPAQUE_LAYOUT_OPTION),
                          plan['routed_records'])
            dto, compiled = self.model.prepare()
            self.assertIn(key,compiled['changed_records'])
            self.assertNotIn(form,compiled['changed_records'])
            docs, body, streams = self.model.verify_packet(dto,compiled)[form]
            self.assertEqual(body,form_body)
            self.assertEqual(native.val(docs[0][3]),owner)
            self.assertIn('RenamedSparseOwner',native.val(docs[0][15]))
            self.assertEqual(set(streams),{key})
            relations = native.metadata_relations(docs[0][14])
            self.assertNotIn(previous,relations)
            self.assertIn(replacement,relations)
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])
            self.assertTrue(xml_compare.file_equal(new_path,target_xml,(saved/new_path).read_bytes()))
            self.assertTrue(xml_compare.file_equal(target_module,bsl,(saved/target_module).read_bytes()))
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_owner_rename_carries_edited_opaque_layout_and_module(self):
        self.verify_carried_form_edit(existing_module=True)

    def test_owner_rename_carries_edited_layout_and_first_opaque_module(self):
        self.verify_carried_form_edit(existing_module=False)

    def test_owner_rename_carries_layout_that_uses_new_catalog(self):
        self.verify_carried_form_edit(existing_module=True, change_links=True)

    def verify_carried_form_edit(self, *, existing_module, change_links=False):
        from crs_tools.changes import partial_form_files
        from crs_tools.formats import xml_namespaces
        from test_form_reference_types import platform_form

        owner, form, definition = self.model.add_catalog_with_form()
        key = form+'.0'
        if change_links:
            old_reference, _ = self.model.fixture.clone('Catalog', 'OriginalCarriedReference')
            layout = definition.with_suffix('')/'Ext/Form.xml'
            initial_xml = layout.read_text(encoding='utf-8-sig')
            layout.write_text(platform_form(initial_xml, 'cfg:CatalogRef.OriginalCarriedReference'),encoding='utf-8')
        if existing_module:
            module = definition.with_suffix('')/'Ext/Form/Module.bsl'
            module.parent.mkdir(parents=True)
            module.write_bytes(b'Procedure ExistingFormModule()\r\nEndProcedure\r\n')
        self.model.advance(*self.model.prepare())

        with self.model.hide_from_export({form}):
            self.model.initialize_sparse_copy()
            body = self.case.image[form]
            old_path, = (name for name in self.case.coverage['entries'][key]['outputs']
                         if name.endswith('/Ext/Form.xml'))
            old_module = old_path.removesuffix('.xml')+'/Module.bsl'
            self.assertEqual(old_module in self.case.coverage['files'],existing_module)
            self.rename(owner, 'RenamedWithCarriedEdits')
            layout = old_path.replace('/NewStoredCatalog/','/RenamedWithCarriedEdits/',1)
            path = self.case.working/layout
            raw = path.read_text(encoding='utf-8-sig')
            if change_links:
                created, _ = self.model.fixture.clone('Catalog', 'NewCarriedReference')
                raw = platform_form(initial_xml, 'cfg:CatalogRef.NewCarriedReference')
            tree, scopes = xml_namespaces.parse(raw)
            bar = tree.find('{http://v8.1c.ru/8.3/xcf/logform}AutoCommandBar')
            bar.set('name', 'UpdatedOwnerCommandBar')
            xml = xml_namespaces.render(tree, raw, scopes).encode()
            path.write_bytes(xml)
            module = layout.removesuffix('.xml')+'/Module.bsl'
            path = self.case.working/module
            path.parent.mkdir(parents=True,exist_ok=True)
            if not existing_module:
                path.write_bytes(b'')
                plan = self.model.fixture.compile(plan=True)
                self.assertNotIn(module,plan['submitted_files'])
            bsl = b'Procedure UpdatedFormModule()\r\nEndProcedure\r\n'
            path.write_bytes(bsl)

            plan = self.model.fixture.compile(plan=True)
            self.assertIn(form,plan['external_snapshot_ids'])
            options = {row['path']:row['option'] for row in plan['routed_records'] if row['name']==key}
            self.assertEqual(options,{layout:partial_form_files.OPAQUE_LAYOUT_OPTION,module:partial_form_files.OPAQUE_MODULE_OPTION})
            dto, compiled = self.model.prepare()
            self.assertIn(key,compiled['changed_records'])
            self.assertNotIn(form,compiled['changed_records'])
            docs, native_body, streams = self.model.verify_packet(dto,compiled)[form]
            if change_links:
                self.assertIn(created,dto['new_ids'])
                relations = native.metadata_relations(docs[0][14])
                self.assertIn(created,relations)
                self.assertNotIn(old_reference,relations)
            self.assertEqual(native_body,body)
            self.assertIn('RenamedWithCarriedEdits',native.val(docs[0][15]))
            self.assertEqual(set(streams),{key})
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])
            self.assertTrue(xml_compare.file_equal(layout,xml,(saved/layout).read_bytes()))
            self.assertTrue(xml_compare.file_equal(module,bsl,(saved/module).read_bytes()))
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

            self.rename(owner, 'RenamedWithClearedModule')
            cleared = module.replace('/RenamedWithCarriedEdits/','/RenamedWithClearedModule/',1)
            (self.case.working/cleared).write_bytes(b'')
            dto, compiled = self.model.prepare()
            sent = self.model.verify_packet(dto,compiled)[form]
            partial_form_files.verify_module_only(self.case.image[key],sent[2][key],cleared,b'')
            receipt = self.model.advance(dto,compiled)
            self.assertEqual((Path(receipt['baseline_directory'])/cleared).read_bytes(),b'')
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_owner_rename_carries_first_edited_and_cleared_opaque_form_help(self):
        self.verify_carried_form_help(hide_layout=False)

    def test_owner_rename_edits_whole_templates_without_their_declarations(self):
        from xml.etree import ElementTree as ET
        from test_business_process_flowchart import flowchart_xml
        from test_template_resources import appearance_xml, schema_xml, spreadsheet_xml
        from crs_tools.formats import cf_records
        from crs_tools.formats import xml_namespaces

        owner = self.case.ids['Catalog']
        declaration = self.case.materialize('Catalog')
        previous_link, _ = self.model.fixture.clone('Catalog', 'OriginalCarriedSchemaTarget')
        q = '{'+xml_namespaces.MD+'}'
        raw = declaration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        children = tree[0].find(q+'ChildObjects')
        templates = {}
        html = b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>index</Page></Help>'
        graph = flowchart_xml(str(uuid.uuid4()))
        for name, kind, extension, content in (
            ('CarriedText', 'TextDocument', 'txt', b'Original content'),
            ('CarriedSchema', 'DataCompositionSchema', 'xml', schema_xml(parameter_type='CatalogRef.OriginalCarriedSchemaTarget')),
            ('CarriedBinary', 'BinaryData', 'bin', b'\x00\xffold binary'),
            ('CarriedSpreadsheet', 'SpreadsheetDocument', 'xml', spreadsheet_xml()),
            ('CarriedHtml', 'HTMLDocument', 'xml', html),
            ('CarriedAppearance', 'DataCompositionAppearanceTemplate', 'xml', appearance_xml()),
            ('CarriedGraph', 'GraphicalSchema', 'xml', graph),
        ):
            oid = str(uuid.uuid4())
            ET.SubElement(children, q+'Template').text = name
            wrapper = ET.Element(q+'MetaDataObject', version='2.21')
            template = ET.SubElement(wrapper, q+'Template', uuid=oid)
            properties = ET.SubElement(template, q+'Properties')
            ET.SubElement(properties, q+'Name').text = name
            ET.SubElement(properties, q+'Synonym')
            ET.SubElement(properties, q+'Comment')
            ET.SubElement(properties, q+'TemplateType').text = kind
            path = declaration.with_suffix('')/'Templates'/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_suffix('.xml').write_bytes(ET.tostring(wrapper, encoding='utf-8'))
            primary = path/'Ext'/('Template.'+extension)
            primary.parent.mkdir(parents=True)
            primary.write_bytes(content)
            if kind=='HTMLDocument':
                assets = primary.with_suffix('')
                (assets/'_files').mkdir(parents=True)
                (assets/'index.html').write_bytes(b'<html><body>Original page</body></html>')
                (assets/'_files/original.bin').write_bytes(b'\x00\xffold attachment')
            templates[name] = (oid, primary.relative_to(self.case.working).as_posix())
        declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        self.model.advance(*self.model.prepare())

        bodies = {oid:self.case.image[oid] for oid, _ in templates.values()}
        with self.model.hide_from_export(set(bodies)):
            self.model.initialize_sparse_copy()
            old_name = self.case.coverage['objects'][owner]['definition']['name']
            new_name = 'OwnerWithEditedTemplates'
            self.rename(owner, new_name)
            linked, _ = self.model.fixture.clone('Catalog', 'CarriedSchemaTarget')
            changes = {'CarriedText': b'Changed whole text',
                       'CarriedSchema': schema_xml(parameter_type='CatalogRef.CarriedSchemaTarget'),
                       'CarriedBinary': b'\xff\x00new binary',
                       'CarriedSpreadsheet': spreadsheet_xml().replace(b'Original cell',b'Relocated cell'),
                       'CarriedHtml': html.replace(b'>index<',b'>details<'),
                       'CarriedAppearance': appearance_xml().replace(b'#123456',b'#654321'),
                       'CarriedGraph': graph.replace(b'<GridHorizontalStep>20<', b'<GridHorizontalStep>30<')}
            paths = {}
            for name, (oid, old_path) in templates.items():
                path = old_path.replace('/'+old_name+'/', '/'+new_name+'/', 1)
                self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
                (self.case.working/path).write_bytes(changes[name])
                paths[name] = path
            assets = (self.case.working/paths['CarriedHtml']).with_suffix('')
            (assets/'index.html').unlink()
            (assets/'_files/original.bin').unlink()
            (assets/'details.html').write_bytes(b'<html><body>Replacement page</body></html>')
            (assets/'_files/replacement.bin').write_bytes(b'\x00\xffnew attachment')
            plan = self.model.fixture.compile(plan=True)
            self.assertEqual(set(plan['opaque_template_streams']),{oid+'.0' for oid in bodies})
            self.assertTrue(bodies.keys() <= set(plan['external_snapshot_ids']))
            dto, compiled = self.model.prepare()
            transmitted = self.model.verify_packet(dto, compiled)
            for oid in bodies:
                self.assertEqual(transmitted[oid][1], bodies[oid])
                self.assertEqual(set(transmitted[oid][2]), {oid+'.0'})
            schema_id, _ = templates['CarriedSchema']
            relations = native.metadata_relations(transmitted[schema_id][0][0][14])
            self.assertEqual(relations.get(linked),0)
            self.assertEqual(relations.get(owner),1)
            self.assertNotIn(previous_link, relations)
            receipt = self.model.advance(dto, compiled)
            saved = Path(receipt['baseline_directory'])
            for name, path in paths.items():
                self.assertTrue(xml_compare.file_equal(path, changes[name], (saved/path).read_bytes()))
                self.assertFalse((saved/templates[name][1]).exists())
            saved_assets = (saved/paths['CarriedHtml']).with_suffix('')
            self.assertFalse((saved_assets/'index.html').exists())
            self.assertFalse((saved_assets/'_files/original.bin').exists())
            self.assertEqual((saved_assets/'details.html').read_bytes(),(assets/'details.html').read_bytes())
            self.assertEqual((saved_assets/'_files/replacement.bin').read_bytes(),b'\x00\xffnew attachment')
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

            # Keep the primary file and page byte-identical while removing one attachment.
            cleared_owner = 'OwnerWithClearedTemplate'
            self.rename(owner, cleared_owner, materialize=False)
            primary = paths['CarriedHtml'].replace('/'+new_name+'/', '/'+cleared_owner+'/', 1)
            attachment = (Path(primary).with_suffix('')/'_files/replacement.bin').as_posix()
            (self.case.working/attachment).unlink()
            binary_id, _ = templates['CarriedBinary']
            binary_path = paths['CarriedBinary'].replace('/'+new_name+'/', '/'+cleared_owner+'/', 1)
            (self.case.working/binary_path).write_bytes(b'')
            dto, compiled = self.model.prepare()
            html_id, _ = templates['CarriedHtml']
            changed_streams = {row['name'] for row in dto['externals'] if row['action']==1}
            self.assertEqual(changed_streams, {html_id+'.0'})
            self.assertEqual(compiled['removed_records'],[binary_id+'.0'])
            self.assertEqual(self.model.verify_packet(dto,compiled)[binary_id][1],bodies[binary_id])
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])
            self.assertFalse((saved/attachment).exists())
            self.assertEqual((saved/primary).read_bytes(),(self.case.working/primary).read_bytes())
            self.assertEqual((saved/binary_path).read_bytes(),b'')

            # Change the opaque schema again at the same path alongside a new object.
            final_link, _ = self.model.fixture.clone('Catalog', 'StationarySchemaTarget')
            schema_path = paths['CarriedSchema'].replace('/'+new_name+'/', '/'+cleared_owner+'/', 1)
            schema = schema_xml(parameter_type='CatalogRef.StationarySchemaTarget')
            (self.case.working/schema_path).write_bytes(schema)
            dto, compiled = self.model.prepare()
            self.assertEqual(dto['new_ids'],[final_link])
            self.assertNotIn('renamed_paths',compiled)
            self.assertIn(schema_id+'.0',compiled['changed_records'])
            docs, body, streams = self.model.verify_packet(dto,compiled)[schema_id]
            self.assertEqual(body,bodies[schema_id])
            self.assertEqual(set(streams),{schema_id+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),{owner:1,final_link:0})
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])
            self.assertTrue(xml_compare.file_equal(schema_path,schema,(saved/schema_path).read_bytes()))

            for next_owner, send_empty in (('OwnerWithMovedEmptyTemplate',True),('OwnerWithSparseEmptyTemplate',False)):
                self.rename(owner, next_owner, materialize=False)
                target_binary = binary_path.replace('/'+cleared_owner+'/', '/'+next_owner+'/', 1)
                if not send_empty:
                    (self.case.working/target_binary).unlink()
                dto, compiled = self.model.prepare()
                self.model.verify_packet(dto,compiled)
                final = cf_records.read_records(Path(compiled['compiled_cf']),{binary_id})
                self.assertEqual(final[binary_id],bodies[binary_id])
                self.assertFalse(any(row['name']==binary_id+'.0' for row in dto['externals']))
                self.assertFalse(compiled['added_records'] or compiled['removed_records'])
                self.assertIn(target_binary,compiled['omitted_empty_files'])
                self.assertIn(binary_path,compiled['deleted_files'])
                receipt = self.model.advance(dto,compiled)
                saved = Path(receipt['baseline_directory'])
                self.assertFalse((saved/binary_path).exists())
                self.assertEqual((saved/target_binary).read_bytes(),b'')
                self.assertNotIn(binary_id+'.0',self.case.coverage['entries'])
                if not send_empty:
                    self.assertFalse((self.case.working/target_binary).exists())
                cleared_owner,binary_path=next_owner,target_binary

            self.rename(owner, 'Ext', materialize=False)
            target_binary = binary_path.replace('/'+cleared_owner+'/', '/Ext/', 1)
            refill = b'\x00\xffrefilled during relocation'
            (self.case.working/target_binary).parent.mkdir(parents=True,exist_ok=True)
            (self.case.working/target_binary).write_bytes(refill)
            dto, compiled = self.model.prepare()
            sent = self.model.verify_packet(dto,compiled)
            self.assertEqual(compiled['added_records'],[binary_id+'.0'])
            self.assertEqual(sent[binary_id][1],bodies[binary_id])
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])
            self.assertFalse((saved/binary_path).exists())
            self.assertEqual((saved/target_binary).read_bytes(),refill)

    def test_owner_rename_carries_help_when_layout_xml_is_unavailable(self):
        self.verify_carried_form_help(hide_layout=True)

    def verify_carried_form_help(self, *, hide_layout):
        from crs_tools.formats import xml_namespaces

        owner, form, _ = self.model.add_catalog_with_form()
        self.model.advance(*self.model.prepare())
        key = form+'.1'
        layout_key = form+'.0'
        old_path, = self.case.coverage['entries'][layout_key]['outputs']
        primary = b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>'
        page = xml_compare.HELP_DOCTYPE+b'<html><body>First page for relocated form</body></html>'
        attachment_bytes = b'\x00\xffsample attachment'
        hidden = {form,layout_key} if hide_layout else {form}
        with self.model.hide_from_export(hidden):
            self.model.initialize_sparse_copy()
            body = self.case.image[form]
            self.assertEqual(bool(self.case.coverage['entries'][layout_key]['outputs']),not hide_layout)
            self.rename(owner,'OwnerWithFirstHelp')
            layout = old_path.replace('/NewStoredCatalog/','/OwnerWithFirstHelp/',1)
            help_name = layout.removesuffix('Form.xml')+'Help.xml'
            help_file = self.case.working/help_name
            help_folder = help_file.with_suffix('')
            (help_folder/'_files').mkdir(parents=True)
            help_file.write_bytes(primary)
            (help_folder/'ru.html').write_bytes(page)
            (help_folder/'_files/note.bin').write_bytes(attachment_bytes)
            plan = self.model.fixture.compile(plan=True)
            self.assertIn(form,plan['external_snapshot_ids'])
            self.assertEqual(plan['resource_lifecycle']['new_streams'][key]['path'],help_name)
            self.assertIn('bootstrap-opaque-help', {row['option'] for row in plan['routed_records'] if row['name']==key})
            dto, compiled = self.model.prepare()
            self.assertEqual(compiled['added_records'],[key])
            self.assertNotIn(layout_key,compiled['changed_records'])
            self.assertEqual(fixtures.packet_objects(dto)[form][1],body)
            self.model.advance(dto,compiled)

            self.rename(owner,'OwnerWithEditedHelp',materialize=False)
            layout = layout.replace('/OwnerWithFirstHelp/','/OwnerWithEditedHelp/',1)
            help_name = layout.removesuffix('Form.xml')+'Help.xml'
            help_file = self.case.working/help_name
            help_folder = help_file.with_suffix('')
            help_file.unlink()
            (help_folder/'_files/note.bin').unlink()
            edited_page = page.replace(b'First page',b'Edited page')
            (help_folder/'ru.html').write_bytes(edited_page)
            expected_streams={key}
            if not hide_layout:
                layout_file = self.case.working/layout
                raw = layout_file.read_text(encoding='utf-8-sig')
                tree, scopes = xml_namespaces.parse(raw)
                tree.find('{http://v8.1c.ru/8.3/xcf/logform}AutoCommandBar').set('name','BarWithEditedHelp')
                layout_file.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
                expected_streams.add(layout_key)
            dto, compiled = self.model.prepare()
            docs, native_body, streams = self.model.verify_packet(dto,compiled)[form]
            self.assertEqual(native_body,body)
            self.assertEqual(native.val(docs[0][3]),owner)
            self.assertEqual(set(streams),expected_streams)
            receipt = self.model.advance(dto,compiled)
            saved = Path(receipt['baseline_directory'])/help_name
            self.assertTrue(xml_compare.file_equal(help_name,primary,saved.read_bytes()))
            self.assertEqual((saved.with_suffix('')/'ru.html').read_bytes(),edited_page)
            self.assertEqual((saved.with_suffix('')/'_files/note.bin').read_bytes(),attachment_bytes)

            self.rename(owner,'OwnerWithReducedHelp',materialize=False)
            help_name = help_name.replace('/OwnerWithEditedHelp/','/OwnerWithReducedHelp/',1)
            help_file = self.case.working/help_name
            help_file.write_bytes(primary)
            attachment = help_name.removesuffix('.xml')+'/_files/note.bin'
            (self.case.working/attachment).unlink(missing_ok=True)
            dto, compiled = self.model.prepare()
            self.assertIn(attachment,compiled['removed_resource_files'])
            self.assertIn(key,compiled['changed_records'])
            self.assertNotIn(layout_key,compiled['changed_records'])
            receipt = self.model.advance(dto,compiled)
            self.assertFalse((Path(receipt['baseline_directory'])/attachment).exists())
            self.assertIn(key,self.case.coverage['entries'])

            self.rename(owner,'OwnerWithClearedHelp',materialize=False)
            help_name = help_name.replace('/OwnerWithReducedHelp/','/OwnerWithClearedHelp/',1)
            help_file = self.case.working/help_name
            help_file.write_bytes(primary.replace(b'><Page>ru</Page></Help>',b'/>'))
            with self.assertRaisesRegex(ValueError,'Empty resource has supplied companion files'):
                self.model.fixture.compile(plan=True)
            (help_file.with_suffix('')/'ru.html').unlink()
            dto, compiled = self.model.prepare()
            self.assertEqual(compiled['removed_records'],[key])
            self.assertNotIn(layout_key,compiled['changed_records'])
            self.model.advance(dto,compiled)
            self.assertNotIn(key,self.case.coverage['entries'])
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_relocated_layout_uses_the_new_name_of_the_same_generated_type(self):
        from test_form_reference_types import independent_main_form

        owner,form,definition=self.model.add_catalog_with_form()
        layout=definition.with_suffix('')/'Ext/Form.xml'
        raw=layout.read_text(encoding='utf-8-sig')
        layout.write_text(independent_main_form(raw,'cfg:CatalogObject.NewStoredCatalog'),encoding='utf-8')
        self.model.advance(*self.model.prepare())
        key=form+'.0'
        native_layout=self.case.image[key]
        with self.model.hide_from_export({form}):
            self.model.initialize_sparse_copy()
            old_path,=self.case.coverage['entries'][key]['outputs']
            new_path=old_path.replace('/NewStoredCatalog/','/RenamedTypedOwner/',1)
            self.rename(owner,'RenamedTypedOwner')
            moved=self.case.working/new_path
            self.assertIn('cfg:CatalogObject.RenamedTypedOwner',moved.read_text(encoding='utf-8-sig'))
            dto,compiled=self.model.prepare()
            self.assertEqual(self.model.verify_packet(dto,compiled)[form][2],{})
            self.model.advance(dto,compiled)
            self.assertEqual(self.case.image[key],native_layout)
            path=Path(self.case.basis['baseline_directory'])/new_path
            self.assertIn('cfg:CatalogObject.RenamedTypedOwner',path.read_text(encoding='utf-8-sig'))
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_sparse_rename_retains_nested_subsystem_declarations(self):
        owner, *children = self.add_nested_subsystems()
        _, renamed = self.rename(owner, 'RenamedBranch')
        packet, compiled = self.prepare_without_branches(*self.model.prepare(), children, [renamed.with_suffix('')])
        self.model.advance(packet, compiled)
        for child in children:
            self.assertIn('/RenamedBranch/', self.case.coverage['objects'][child]['definition']['path'])
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def add_nested_subsystems(self):
        import json
        from xml.etree import ElementTree as E
        from crs_tools.exports import configuration_export as export
        from crs_tools.metadata import metadata_structure
        from crs_tools.changes.native_owner_paths import stored_path
        from crs_tools.formats import xml_namespaces

        capture=json.loads((Path(__file__).parent/'fixtures/compiled_subsystems.json').read_text(encoding='utf-8'))
        children={row['parent_id']:row for row in capture['objects']}
        parent=capture['root_id'];kind='Configuration';path='Configuration.xml';ids=[]
        name=children[parent]['name']
        while parent in children:
            row=children[parent]
            path=stored_path(kind,path,'Subsystem',row['name'])
            destination=self.case.working/path
            destination.parent.mkdir(parents=True,exist_ok=True)
            destination.write_text(row['xml'],encoding='utf-8')
            parent=row['id'];kind='Subsystem';ids.append(parent)
        root=self.model.fixture.root
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        registered=tree[0].find(export.Q+'ChildObjects')
        E.SubElement(registered,export.Q+'Subsystem').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registered[:]=sorted(registered,key=lambda row:order.index(row.tag.removeprefix(export.Q)))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.model.prepare()
        self.assertEqual(set(dto['new_ids']),set(ids))
        self.model.advance(dto,compiled)
        return ids

    def test_native_only_nested_subsystem_rebinds_content_without_an_interface(self):
        from crs_tools.metadata import native_object_reader

        top,middle,leaf=self.add_nested_subsystems()
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        path=self.case.coverage['objects'][leaf]['definition']['path']
        target=self.case.working/path
        raw=target.read_bytes()
        content=(f'<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.{name}'
                 '</xr:Item></Content>').encode()
        modified=raw.replace(b'<Content/>',content,1)
        self.assertNotEqual(modified,raw)
        target.write_bytes(modified)
        self.model.advance(*self.model.prepare())
        original={oid:self.case.image[oid] for oid in (top,middle,leaf)}
        self.assertEqual(native_object_reader.subsystem_content(original[leaf]),(catalog,))

        with self.model.hide_from_export({top,middle,leaf}):
            self.model.initialize_sparse_copy('native-only-nested-content')
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in original))
            replacement,_=self.model.fixture.clone('Catalog',name,register=False)
            plan=self.model.fixture.compile(True)
            self.assertIn(dict(name=leaf,owner_id=leaf,path=path,option='native-subsystem-content'),plan['routed_records'])
            self.assertIn(leaf,plan['snapshot_ids'])
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(compiled['native_subsystem_content_retargets'],
                {leaf:dict(owner_id=leaf,owner_name=Path(path).stem,path=path,references={catalog:replacement})})
            self.assertNotIn('command_interface_context',compiled)
            self.assertEqual(sent[leaf][2],{})
            self.assertEqual(sent[leaf][1],original[leaf].replace(catalog.encode(),replacement.encode()))
            self.assertEqual(native_object_reader.subsystem_content(sent[leaf][1]),(replacement,))
            self.assertNotIn(catalog,native.metadata_relations(sent[leaf][0][0][14]))
            self.model.advance(dto,compiled)
            self.assertEqual({oid:self.case.image[oid] for oid in (top,middle)},{oid:original[oid] for oid in (top,middle)})
            self.assertFalse((self.case.working/path).exists())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_help_creation_below_multiple_native_only_subsystems(self):
        from crs_tools.changes import xml_compare

        top,middle,leaf=self.add_nested_subsystems()
        definition=self.case.coverage['objects'][leaf]['definition']['path']
        saved=self.case.image.copy()
        with self.model.hide_from_export({top,middle,leaf}):
            self.model.initialize_sparse_copy()
            primary=(self.case.working/definition).with_suffix('')/'Ext/Help.xml'
            page=primary.with_suffix('')/'ru.html'
            page.parent.mkdir(parents=True)
            primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
            page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Nested subsystem help</body></html>')
            dto,compiled=self.model.prepare()
            self.assertEqual(compiled['added_records'],[leaf+'.0'])
            self.assertEqual(dto['changed_ids'],[leaf])
            self.assertFalse(compiled['changed_records'])
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(sent[leaf][1],saved[leaf])
            self.assertEqual(set(sent[leaf][2]),{leaf+'.0'})
            self.model.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][leaf]['definition'])
            self.assertIn(primary.relative_to(self.case.working).as_posix(),self.case.coverage['entries'][leaf+'.0']['outputs'])

    def test_subsystem_content_compiles_below_a_native_only_ancestor(self):
        from crs_tools.build import partial_preparation
        from test_repository_cache import context

        top,middle,leaf=self.add_nested_subsystems()
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        native_before={oid:self.case.image[oid] for oid in (top,middle)}
        with self.model.hide_from_export({middle}):
            self.model.initialize_sparse_copy()
            self.materialize([leaf])
            path=self.case.working/self.case.coverage['objects'][leaf]['definition']['path']
            original=path.read_bytes()
            content=('<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.'+name+'</xr:Item></Content>').encode()
            edited=original.replace(b'<Content/>',content)
            self.assertNotEqual(edited,original)
            path.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-metadata')
            self.assertEqual(compiled['changed_records'],[leaf])
            proof=compiled['compilation_context']['native_subsystem_ancestors'][middle]
            self.assertEqual(proof['children'],{leaf:proof['class_id']})
            self.assertEqual(proof['body_sha256'],repository_cache.digest(native_before[middle]))
            self.assertNotIn(proof['path'],compiled['submitted_files'])
            self.assertEqual(dto['changed_ids'],[leaf])
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(native.metadata_relations(sent[leaf][0][0][14])[catalog],0)

            current=metadata_context.context_objects(self.case.data['context'])
            current[middle][0][9]=native.atom('UnrelatedName',True)
            with self.assertRaisesRegex(ValueError,'Current native subsystem ancestor differs from compilation context'):
                partial_preparation.prepare(dict(self.model.request(compiled),context=context(current)))

            self.model.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][middle]['definition'])
            self.assertNotIn(proof['path'],self.case.coverage['files'])
            self.assertEqual({oid:self.case.image[oid] for oid in native_before},native_before)
            path.write_bytes(original)
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(dto['changed_ids'],[leaf])
            self.assertNotIn(catalog,native.metadata_relations(sent[leaf][0][0][14]))
            self.model.advance(dto,compiled)
            self.assertEqual({oid:self.case.image[oid] for oid in native_before},native_before)
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

        root=self.case.ids['Configuration']
        omitted={root,top,middle}
        root_before=self.case.image[root]
        self.model.initialize_opaque_root('native-ancestors-and-root',omitted)
        with self.model.hide_from_export(omitted):
            self.materialize([leaf])
            path=self.case.working/self.case.coverage['objects'][leaf]['definition']['path']
            path.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['compilation_context']['native_subsystem_ancestors']),{top,middle})
            self.assertEqual(dto['changed_ids'],[leaf])
            self.model.verify_packet(dto,compiled)
            self.model.advance(dto,compiled)
            self.assertEqual(self.case.image[root],root_before)
            self.assertEqual({oid:self.case.image[oid] for oid in native_before},native_before)
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in omitted))

    def test_subsystem_content_and_ancestor_rename_share_one_packet(self):
        self.check_subsystem_content_and_ancestor_rename()

    def test_subsystem_content_and_ancestor_rename_with_hidden_catalog(self):
        self.check_subsystem_content_and_ancestor_rename(hide_catalog=True)

    def check_subsystem_content_and_ancestor_rename(self,*,hide_catalog=False):
        from crs_tools.build import partial_preparation
        from test_repository_cache import context

        top,middle,leaf=self.add_nested_subsystems()
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        content=('<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.'+name+'</xr:Item></Content>').encode()
        middle_body=self.case.image[middle]
        catalog_record=self.case.image[catalog]
        with self.model.hide_from_export({middle,catalog} if hide_catalog else {middle}):
            self.model.initialize_sparse_copy()
            for adding,renamed in ((True,'BranchWithContent'),(False,'BranchWithoutContent')):
                definition=self.case.coverage['objects'][leaf]['definition']
                upper=self.case.coverage['objects'][top]['definition']['name']
                path=definition['path'].replace('/'+upper+'/','/'+renamed+'/',1)
                self.rename(top,renamed)
                target=self.case.working/path
                previous=target.read_bytes()
                edited=(previous.replace(b'<Content/>',content) if adding else
                    previous[:previous.index(b'<Content>')]+b'<Content/>'+previous[previous.index(b'</Content>')+len(b'</Content>'):])
                self.assertNotEqual(edited,previous)
                target.write_bytes(edited)
                plan=self.model.fixture.compile(True)
                self.assertEqual(plan['branch_content_edits'],[leaf])
                if adding:self.assertEqual(catalog in plan['snapshot_ids'],not hide_catalog)
                self.assertIn(dict(name=leaf,path=path,owner_id=leaf,option='bootstrap-relocated-metadata'),plan['routed_records'])

                dto,compiled=self.model.prepare()
                self.assertEqual(set(dto['review']['relocated_ids']),{top,middle,leaf})
                self.assertFalse(dto['new_ids'] or dto['removed_ids'])
                self.assertIn(middle,compiled['branch_compilation_context']['native_subsystem_ancestors'])
                self.assertIn(leaf,compiled['changed_records'])
                self.assertNotIn(middle,compiled['changed_records'])
                sent=self.model.verify_packet(dto,compiled)
                self.assertEqual(sent[middle][1],middle_body)
                relations=native.metadata_relations(sent[leaf][0][0][14])
                if adding:
                    self.assertEqual(relations[catalog],0)
                    current=metadata_context.context_objects(self.case.data['context'])
                    current[catalog][0][8]=native.atom(str(uuid.uuid4()))
                    message=('Native dependency differs from the current source context' if hide_catalog else
                             'Stored lifecycle source changed; refresh partial basis: '+catalog)
                    with self.assertRaisesRegex(ValueError,message):
                        partial_preparation.prepare(dict(self.model.request(compiled),context=context(current)))
                    if hide_catalog:self.verify_agent_content_packet(dto,compiled,{top,middle,leaf},{catalog})
                    else:self.verify_agent_content_packet(dto,compiled,{catalog,top,middle,leaf})
                else:self.assertNotIn(catalog,relations)
                self.assertEqual(relations[middle],1)
                self.assertIn(renamed,native.val(sent[leaf][0][0][15]))

                self.model.advance(dto,compiled)
                self.assertEqual(self.case.coverage['objects'][leaf]['definition']['path'],path)
                self.assertIsNone(self.case.coverage['objects'][middle]['definition'])
                self.assertEqual(self.case.image[catalog],catalog_record)
                self.assertEqual(self.case.image[middle],middle_body)
                self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def verify_agent_content_packet(self,dto,compiled,required,absent=(),streams=(),*,output_name='agent-branch-content'):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
        from crs_tools.changes import commit_artifacts

        output=self.case.work/output_name
        output.mkdir()
        config=dict(cache_directory=str(self.case.cache.directory),platform=self.case.data['platform'],
            repository='fixture',ibcmd=self.case.compiler,python=sys.executable,url='tcp://127.0.0.1:1/fixture')

        def reader(selection):
            requested=set(selection['snapshot_ids'])
            self.assertTrue(required<=requested)
            self.assertFalse(requested.intersection(absent))
            self.assertEqual({(row['owner_id'],row['name']) for row in selection['streams']},set(streams))
            request=self.model.request(compiled)
            request['snapshots']={oid:request['snapshots'][oid] for oid in requested}
            return request

        result=agent_partial.prepare(dict(directory=str(self.case.working),output_directory=str(output)),
            config,self.case.basis,reader)
        self.assertTrue(result['has_changes'])
        packet=commit_artifacts.artifact(output)['packet']
        for field in ('changed_ids','new_ids','removed_ids'):
            self.assertEqual(set(packet[field]),set(dto[field]))

    def test_subsystem_content_uses_created_renamed_and_deleted_targets(self):
        top,middle,leaf=self.add_nested_subsystems()
        original_middle=self.case.image[middle]
        catalog=None
        with self.model.hide_from_export({middle}):
            self.model.initialize_sparse_copy()
            for operation,new_top in (('create','BranchCreatesTarget'),('rename','BranchRenamesTarget'),('delete','BranchDeletesTarget')):
                if operation=='rename':self.materialize([catalog])
                definition=self.case.coverage['objects'][leaf]['definition']
                old_top=self.case.coverage['objects'][top]['definition']['name']
                path=definition['path'].replace('/'+old_top+'/','/'+new_top+'/',1)
                self.rename(top,new_top)
                if operation=='create':
                    name='ContentTarget'
                    catalog,_=self.model.fixture.clone('Catalog',name)
                elif operation=='rename':
                    name='RenamedContentTarget'
                    self.rename(catalog,name,materialize=False)
                else:
                    name=None
                    root=self.model.fixture.root
                    raw=root.read_bytes()
                    changed=raw.replace(b'<Catalog>RenamedContentTarget</Catalog>',b'')
                    self.assertNotEqual(changed,raw)
                    root.write_bytes(changed)
                path_on_disk=self.case.working/path
                raw=path_on_disk.read_bytes()
                replacement=(b'<Content/>' if name is None else
                    ('<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.'+name+'</xr:Item></Content>').encode())
                edited,count=re.subn(rb'<Content(?:\s*/>|>.*?</Content>)',replacement,raw,count=1,flags=re.S)
                self.assertEqual(count,1)
                self.assertNotEqual(raw,edited)
                path_on_disk.write_bytes(edited)
                plan=self.model.fixture.compile(True)
                self.assertEqual(plan['branch_content_edits'],[leaf])
                if operation=='create':self.assertNotIn(catalog,plan['snapshot_ids'])

                dto,compiled=self.model.prepare()
                sent=self.model.verify_packet(dto,compiled)
                expected_new=[catalog] if operation=='create' else []
                expected_removed=[catalog] if operation=='delete' else []
                self.assertEqual(dto['new_ids'],expected_new)
                self.assertEqual(dto['removed_ids'],expected_removed)
                relations=native.metadata_relations(sent[leaf][0][0][14])
                if operation=='delete':self.assertNotIn(catalog,relations)
                else:self.assertEqual(relations[catalog],0)
                if operation=='rename':
                    self.assertEqual(native.val(sent[catalog][0][0][9]),name)
                    self.assertNotIn(leaf,compiled['changed_records'])
                    self.assertEqual(sent[leaf][1],self.case.image[leaf])
                else:self.assertIn(leaf,compiled['changed_records'])
                self.assertEqual(relations[middle],1)
                self.assertEqual(sent[middle][1],original_middle)
                if operation=='create':
                    self.assertIn(catalog,compiled['branch_compilation_context']['object_ids'])
                    self.verify_agent_content_packet(dto,compiled,{top,middle,leaf},absent={catalog})
                self.model.advance(dto,compiled)
                self.assertEqual(self.case.coverage['objects'][leaf]['definition']['path'],path)
                self.assertEqual(catalog in self.case.coverage['objects'],operation!='delete')
                self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_relocated_content_rebinds_when_catalog_uuid_changes_under_the_same_name(self):
        top,middle,leaf=self.add_nested_subsystems()
        with self.model.hide_from_export({middle}):
            self.model.initialize_sparse_copy()
            definition=self.case.coverage['objects'][leaf]['definition']
            self.rename(top,'BeforeReplacement')
            path=definition['path'].replace('/CRSAPI_ParentSubsystem/','/BeforeReplacement/',1)
            file=self.case.working/path
            previous,_=self.model.fixture.clone('Catalog','ContentTarget')
            raw=file.read_bytes()
            content=b'<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.ContentTarget</xr:Item></Content>'
            converted=raw.replace(b'<Content/>',content)
            self.assertNotEqual(converted,raw)
            file.write_bytes(converted)
            self.model.advance(*self.model.prepare())
            middle_body=self.case.image[middle]

            for sparse,owner in ((False,'AfterReplacement'),(True,'AfterSparseReplacement')):
                previous_definition=self.case.coverage['objects'][leaf]['definition']['path']
                previous_owner=self.case.coverage['objects'][top]['definition']['name']
                frozen=(Path(self.case.basis['baseline_directory'])/previous_definition).read_bytes()
                replacement_path=previous_definition.replace('/'+previous_owner+'/','/'+owner+'/',1)
                self.rename(top,owner)
                target=self.case.working/replacement_path
                # Submit byte-identical Content at the new path or let the
                # verified partial baseline provide the whole declaration.
                target.write_bytes(frozen)
                if sparse:target.unlink()
                replacement,_=self.model.fixture.clone('Catalog','ContentTarget',register=False)
                proof={leaf:{previous:replacement}}
                self.assertNotEqual(previous,replacement)
                plan=self.model.fixture.compile(True)
                self.assertEqual(plan['branch_content_retargets'],proof)
                self.assertEqual(plan['branch_content_edits'],[leaf])
                dto,compiled=self.model.prepare()
                self.assertEqual(dto['review']['branch_content_retargets'],proof)
                self.assertEqual(dto['new_ids'],[replacement])
                self.assertEqual(dto['removed_ids'],[previous])
                diff=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
                self.assertIn(replacement_path+' [native references]',diff)
                self.assertIn('-'+previous,diff)
                self.assertIn('+'+replacement,diff)

                sent=self.model.verify_packet(dto,compiled)
                self.assertEqual(sent[middle][1],middle_body)
                self.assertIn(leaf,compiled['changed_records'])
                relations=native.metadata_relations(sent[leaf][0][0][14])
                self.assertNotIn(previous,relations)
                self.assertEqual(relations[replacement],0)
                self.assertEqual(relations[middle],1)
                self.model.advance(dto,compiled)
                self.assertNotIn(previous,self.case.coverage['objects'])
                self.assertEqual(self.case.coverage['objects'][leaf]['definition']['path'],replacement_path)
                self.assertEqual((Path(self.case.basis['baseline_directory'])/replacement_path).read_bytes(),frozen)
                self.assertFalse(self.model.fixture.compile(True)['has_changes'])
                previous=replacement

    def test_addressed_replacement_rebinds_unchanged_declaration_consumers(self):
        self.check_addressed_replacement_rebinds_unchanged_declaration_consumers(nested=False)

    def test_addressed_replacement_rebinds_a_nested_subsystem(self):
        self.check_addressed_replacement_rebinds_unchanged_declaration_consumers(nested=True)

    def check_addressed_replacement_rebinds_unchanged_declaration_consumers(self,*,nested):
        import json
        from xml.etree import ElementTree as E
        from crs_tools.metadata import metadata_structure
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata import native_object_reader
        from crs_tools.changes import root_registration_edits
        from crs_tools.formats import xml_namespaces, xml_qnames

        root=self.case.ids['Configuration']
        if nested:
            subsystem=self.add_nested_subsystems()[-1]
            self.materialize([subsystem])
            definition=self.case.coverage['objects'][subsystem]['definition']
            subsystem_path=self.case.working/definition['path']
            subsystem_xml=subsystem_path.read_text(encoding='utf-8-sig')
        else:
            capture=json.loads((Path(__file__).parent/'fixtures/compiled_subsystems.json').read_text(encoding='utf-8'))
            parent,=(row for row in capture['objects'] if row['parent_id']==capture['root_id'])
            subsystem=parent['id']
            subsystem_path=self.case.working/'Subsystems'/(parent['name']+'.xml')
            subsystem_xml=parent['xml']
        constant=next(oid for oid,row in self.case.coverage['objects'].items()
                      if (row['definition'] or {}).get('kind')=='Constant')
        self.materialize([constant])
        q='{'+xml_namespaces.MD+'}';xr='{'+xml_namespaces.READABLE+'}'
        name='TypeTarget'
        previous,old_file=self.model.fixture.clone('Catalog',name,register=False)
        cfg=self.case.working/'Configuration.xml'
        raw=cfg.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        registrations=tree[0].find(q+'ChildObjects')
        E.SubElement(registrations,q+'Catalog').text=name
        if not nested:E.SubElement(registrations,q+'Subsystem').text=parent['name']
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registrations[:]=sorted(registrations,key=lambda item:order.index(item.tag.removeprefix(q)))
        cfg.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        const_path=self.case.working/self.case.coverage['objects'][constant]['definition']['path']
        raw=const_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        node=tree[0].find(q+'Properties/'+q+'Type')
        field=node.find('{'+xml_namespaces.CORE+'}Type')
        field.text='cfg:CatalogRef.'+name;node[:]=[field]
        const_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        tree,scopes=xml_namespaces.parse(subsystem_xml)
        if not nested:tree[0].find(q+'ChildObjects').clear()
        content=tree[0].find(q+'Properties/'+q+'Content')
        content.clear()
        item=E.SubElement(content,xr+'Item',{xml_qnames.XSI+'type':'xr:MDObjectRef'})
        item.text='Catalog.'+name
        scopes.declarations[item]={'xr':xml_namespaces.READABLE}
        subsystem_path.parent.mkdir(exist_ok=True)
        subsystem_path.write_text(xml_namespaces.render(tree,subsystem_xml,scopes),encoding='utf-8')
        self.model.advance(*self.model.prepare())

        def type_id(declaration):
            root,_=xml_namespaces.parse(declaration.read_text(encoding='utf-8-sig'))
            generated,=(node for node in root.iter(xr+'GeneratedType') if node.get('name')=='CatalogRef.'+name)
            return generated.findtext(xr+'TypeId')

        frozen={path:path.read_bytes() for path in (const_path,subsystem_path)}
        old_type=type_id(old_file)
        replacement,new_file=self.model.fixture.clone('Catalog',name,register=False)
        new_type=type_id(new_file)
        addressed=self.model.prepare_addressed(root,[cfg,new_file],set())
        partial,compiled=self.model.prepare()
        stable=self.model.verify_packet(partial,compiled)

        state,source=self.case.cache.load_state()
        template=root_registration_edits.template(self.case.coverage,source,state['platform'])
        collection=template['collections']['Catalog']
        collection['after']=[replacement if oid==previous else oid for oid in collection['before']]
        plan_file=self.case.working/root_registration_edits.PLAN_FILE
        partial_baseline.json_file(plan_file,dict(schema=1,collections={'Catalog':collection}))
        native_root=self.model.prepare_addressed(root,[plan_file,new_file],set())
        self.assertTrue(native_root['review']['compilation_context']['native_root'])

        for result in (addressed,native_root):
            with self.subTest(native_root=result is native_root):
                packet=fixtures.packet_objects(result)
                self.assertEqual(set(packet),{replacement,root,constant,subsystem})
                self.assertEqual(result['new_ids'],[replacement])
                self.assertEqual(result['removed_ids'],[previous])
                for oid,path,old in ((constant,const_path,old_type),(subsystem,subsystem_path,previous)):
                    self.assertEqual(result['review']['retargeted_bodies'][oid],[old])
                    self.assertIn('Native record changed: '+path.relative_to(self.case.working).as_posix(),result['review']['diff'])
                    self.assertEqual(packet[oid][1],stable[oid][1])
                    relations=native.metadata_relations(packet[oid][0][0][14])
                    self.assertNotIn(previous,relations)
                    self.assertIn(replacement,relations)
                const_body=native.Parser(packet[constant][1].decode('utf-8-sig')).documents()
                subsystem_body=native.Parser(packet[subsystem][1].decode('utf-8-sig')).documents()
                self.assertEqual(metadata_type_references.type_ids(const_body),{new_type})
                references=native_object_reader.metadata_reference_counts(subsystem_body)
                self.assertEqual(references[replacement],1)
                self.assertNotIn(previous,references)
                self.assertEqual(native.val(packet[subsystem][0][0][3]),
                                 self.case.coverage['objects'][subsystem]['parent_id'])
        self.assertEqual({path:path.read_bytes() for path in frozen},frozen)

    def test_removing_reference_type_ignores_changed_object_with_same_name_and_other_class(self):
        from crs_tools.changes import metadata_type_references
        from crs_tools.build import partial_preparation
        from crs_tools.formats import xml_namespaces

        constant=next(oid for oid,row in self.case.coverage['objects'].items()
                      if (row['definition'] or {}).get('kind')=='Constant')
        self.materialize([constant])
        path=self.case.working/self.case.coverage['objects'][constant]['definition']['path']
        catalog,_=self.model.fixture.clone('Catalog','SharedTypeOwner')
        document,_=self.model.fixture.clone('Document','SharedTypeOwner')
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        q='{'+xml_namespaces.MD+'}'
        field=tree[0].find(q+'Properties/'+q+'Type')
        spec=field.find('{'+xml_namespaces.CORE+'}Type')
        spec.text='cfg:CatalogRef.SharedTypeOwner'
        field[:]=[spec]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.model.advance(*self.model.prepare())

        spec.text='xs:boolean'
        scopes.declarations[spec]['xs']='http://www.w3.org/2001/XMLSchema'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        compiled=self.model.fixture.compile()
        self.assertEqual(compiled['kind'],'partial-compilation')
        objects=metadata_context.context_objects(self.case.data['context'])
        version=str(uuid.uuid4())
        request=dict(self.model.request(compiled),repository_version=version,repository_version_after=version)

        def after_change(oid):
            current=copy.deepcopy(objects)
            header=current[oid][0]
            for slot in (5,6):
                header[slot]=native.atom(int(native.val(header[slot]))+1)
            header[8]=native.atom(str(uuid.uuid4()))
            return dict(request,context=fixtures.context(current))

        with self.assertRaisesRegex(ValueError,'version differs from partial source: '+catalog):
            partial_preparation.prepare(after_change(catalog))

        dto=partial_preparation.prepare(after_change(document))
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(set(sent),{constant})
        self.assertIn(catalog,dto['review']['dependency_ids'])
        self.assertNotIn(document,dto['review']['dependency_ids'])
        self.assertNotIn(catalog,native.metadata_relations(sent[constant][0][0][14]))
        body=native.Parser(sent[constant][1].decode('utf-8-sig')).documents()
        self.assertFalse(metadata_type_references.type_ids(body))

        spec.text='cfg:DocumentRef.SharedTypeOwner'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        compiled=self.model.fixture.compile()
        request=self.model.request(compiled)
        with self.assertRaisesRegex(ValueError,'refresh partial basis: '+document):
            partial_preparation.prepare(after_change(document))
        dto=partial_preparation.prepare(request)
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(set(sent),{constant})
        relations=native.metadata_relations(sent[constant][0][0][14])
        self.assertEqual(relations.get(document),0)
        self.assertNotIn(catalog,relations)

    def test_frozen_declaration_keeps_its_reference_type_when_catalog_is_replaced(self):
        import json
        from crs_tools.changes import metadata_type_references
        from crs_tools.build import partial_preparation
        from crs_tools.changes import root_registration_edits
        from crs_tools.formats import xml_namespaces

        constant=next(oid for oid,row in self.case.coverage['objects'].items()
                      if (row['definition'] or {}).get('kind')=='Constant')
        self.materialize([constant])
        path=self.case.coverage['objects'][constant]['definition']['path']
        file=self.case.working/path
        previous,old_file=self.model.fixture.clone('Catalog','TypeTarget')
        text=file.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        node=tree[0].find('.//{'+xml_namespaces.MD+'}Type')
        field=node.find('{'+xml_namespaces.CORE+'}Type')
        field.text='cfg:CatalogRef.TypeTarget';node[:]=[field]
        file.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.model.advance(*self.model.prepare())

        def type_id(declaration):
            root,_=xml_namespaces.parse(declaration.read_text(encoding='utf-8-sig'))
            xr='{'+xml_namespaces.READABLE+'}'
            node,=(child for child in root.iter(xr+'GeneratedType') if child.get('name')=='CatalogRef.TypeTarget')
            return node.findtext(xr+'TypeId')

        frozen=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
        old_type=type_id(old_file)
        file.unlink()
        replacement,new_file=self.model.fixture.clone('Catalog','TypeTarget',register=False)
        new_type=type_id(new_file)
        self.assertNotEqual(old_type,new_type)
        plan=self.model.fixture.compile(True)
        self.assertEqual(plan['stationary_type_retargets'],{constant:{old_type:new_type}})
        self.assertIn(constant,plan['snapshot_ids'])
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn(path+' [native types]',diff)
        self.assertIn('-'+old_type,diff)
        self.assertIn('+'+new_type,diff)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[previous])
        self.assertIn(constant,dto['changed_ids'])
        types=metadata_type_references.type_ids(native.Parser(sent[constant][1].decode('utf-8-sig')).documents())
        self.assertEqual(types,{new_type})
        relations=native.metadata_relations(sent[constant][0][0][14])
        self.assertNotIn(previous,relations)
        self.assertEqual(relations[replacement],0)
        self.assertFalse(file.exists())
        self.verify_agent_content_packet(dto,compiled,{constant,previous})
        review_file=Path(compiled['review_file'])
        saved=review_file.read_bytes()
        review=json.loads(saved)
        review['stationary_type_retargets'][constant][old_type]=old_type
        partial_baseline.json_file(review_file,review)
        try:
            request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review_file.read_bytes()))
            with self.assertRaisesRegex(ValueError,'Stored lifecycle review differs'):
                partial_preparation.prepare(request)
        finally:
            review_file.write_bytes(saved)
        self.model.advance(dto,compiled)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),frozen)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

        root=self.case.ids['Configuration']
        self.model.initialize_opaque_root('frozen-type-opaque-root',{root})
        frozen_opaque=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,frozen,frozen_opaque))
        work=self.case.working
        self.assertFalse((work/path).exists())
        self.assertFalse((work/'Configuration.xml').exists())
        final_catalog,final_file=self.model.fixture.clone('Catalog','TypeTarget',register=False)
        final_type=type_id(final_file)
        state,source=self.case.cache.load_state()
        template=root_registration_edits.template(self.case.coverage,source,state['platform'])
        collection=template['collections']['Catalog']
        collection['after']=[final_catalog if oid==replacement else oid for oid in collection['before']]
        source_root=metadata_context.context_objects(self.case.data['context'])[root][0]
        source_relations=native.metadata_relations(source_root[14])
        self.assertEqual(source_relations.pop(replacement),1)
        partial_baseline.json_file(work/root_registration_edits.PLAN_FILE,dict(schema=1,collections={'Catalog':collection}))
        with self.model.hide_from_export({root}):
            selection=self.model.fixture.compile(True)
            self.assertEqual(selection.get('stationary_type_retargets'),{constant:{new_type:final_type}})
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(compiled['stationary_type_retargets'],{constant:{new_type:final_type}})
            self.assertEqual(dto['new_ids'],[final_catalog])
            self.assertEqual(dto['removed_ids'],[replacement])
            self.assertEqual(native.metadata_relations(sent[root][0][0][14]),{**source_relations,final_catalog:1})
            types=metadata_type_references.type_ids(native.Parser(sent[constant][1].decode('utf-8-sig')).documents())
            self.assertEqual(types,{final_type})
            self.model.advance(dto,compiled)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),frozen_opaque)
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_frozen_managed_form_keeps_its_reference_type_when_catalog_is_replaced(self):
        import json
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.build import partial_preparation
        from crs_tools.formats import xml_namespaces

        form=self.case.ids['CommonForm']
        parent=self.case.ids['Catalog']
        self.materialize([form,parent])
        definition=self.case.coverage['objects'][form]['definition']['path']
        parent_path=self.case.coverage['objects'][parent]['definition']['path']
        owned=self.model.add_owned_form(self.case.working/parent_path,'RebindLayout')
        layouts={form:definition[:-4]+'/Ext/Form.xml',owned:parent_path[:-4]+'/Forms/RebindLayout/Ext/Form.xml'}
        previous,_=self.model.fixture.clone('Catalog','FormTypeTarget')
        attributes='<Attributes><Attribute name="Reference" id="1"><Type><v8:Type>cfg:CatalogRef.FormTypeTarget</v8:Type></Type></Attribute></Attributes>'
        for layout in layouts.values():
            file=self.case.working/layout
            module=file.with_suffix('')/'Module.bsl'
            if not module.exists():
                module.parent.mkdir(parents=True,exist_ok=True)
                module.write_bytes(b'// retained module fixture\r\n')
            raw=file.read_text(encoding='utf-8-sig')
            self.assertIn('<Attributes/>',raw)
            file.write_text(raw.replace('<Attributes/>',attributes),encoding='utf-8')
        self.model.advance(*self.model.prepare())

        source=Path(self.case.basis['baseline_directory'])
        frozen={path:(source/path).read_bytes() for path,row in self.case.coverage['files'].items() if set(row['owner_ids'])&layouts.keys()}
        originals={oid:native_form_reader.bundle(self.case.image[oid+'.0']) for oid in layouts}
        old_type,=metadata_type_references.type_ids(originals[form])
        for original in originals.values():
            self.assertEqual(metadata_type_references.type_ids(original),{old_type})
            self.assertTrue(native.val(original[2]).strip())
        for path in frozen:
            (self.case.working/path).unlink(missing_ok=True)
        replacement,declaration=self.model.fixture.clone('Catalog','FormTypeTarget',register=False)
        tree,_=xml_namespaces.parse(declaration.read_text(encoding='utf-8-sig'))
        xr='{'+xml_namespaces.READABLE+'}'
        node,=(child for child in tree.iter(xr+'GeneratedType') if child.get('name')=='CatalogRef.FormTypeTarget')
        new_type=node.findtext(xr+'TypeId')
        self.assertNotEqual(old_type,new_type)
        selection=self.model.fixture.compile(True)
        proof={oid+'.0':dict(owner_id=oid,path=layout,types={old_type:new_type}) for oid,layout in layouts.items()}
        self.assertEqual(selection['form_type_retargets'],proof)
        self.assertTrue(layouts.keys()<=set(selection['external_snapshot_ids']))
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(compiled['form_type_retargets'],proof)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[previous])
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn('-'+old_type,diff)
        self.assertIn('+'+new_type,diff)
        for oid,layout in layouts.items():
            key=oid+'.0'
            self.assertIn(dict(name=key,owner_id=oid,path=layout,option='bootstrap-resource'),selection['routed_records'])
            self.assertIn(old_type,compiled['retargeted_streams'][key])
            self.assertIn(oid,dto['changed_ids'])
            self.assertNotIn(oid,compiled['changed_records'])
            compiled_form=native_form_reader.bundle(sent[oid][2][key])
            self.assertEqual(metadata_type_references.type_ids(compiled_form),{new_type})
            self.assertEqual(native.val(compiled_form[2]),native.val(originals[oid][2]))
            relations=native.metadata_relations(sent[oid][0][0][14])
            self.assertNotIn(previous,relations)
            self.assertEqual(relations[replacement],1)
            self.assertIn(layout+' [native types]',diff)
            self.assertNotIn(layout[:-4]+'/Module.bsl',compiled['changed_files'])
            self.assertFalse((self.case.working/layout).exists())
        self.verify_agent_content_packet(dto,compiled,{form,owned,parent,previous},streams={(oid,oid+'.0') for oid in layouts})
        review_file=Path(compiled['review_file'])
        saved=review_file.read_bytes()
        review=json.loads(saved)
        review.pop('form_type_retargets')
        partial_baseline.json_file(review_file,review)
        try:
            request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review_file.read_bytes()))
            with self.assertRaisesRegex(ValueError,'Stored lifecycle review differs'):
                partial_preparation.prepare(request)
        finally:
            review_file.write_bytes(saved)
        self.model.advance(dto,compiled)
        source=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(source/name).read_bytes() for name in frozen},frozen)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def add_named_role_reference(self,name,reference,right,value=True):
        from xml.etree import ElementTree as E
        from crs_tools.metadata import metadata_structure
        from crs_tools.formats import xml_namespaces

        role=str(uuid.uuid4())
        role_definition=self.case.working/f'Roles/{name}.xml'
        role_definition.parent.mkdir(parents=True,exist_ok=True)
        role_definition.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
            f'<Role uuid="{role}"><Properties><Name>{name}</Name><Synonym/><Comment/></Properties></Role></MetaDataObject>',
            encoding='utf-8')
        rights=f'Roles/{name}/Ext/Rights.xml'
        rights_file=self.case.working/rights
        rights_file.parent.mkdir(parents=True)
        rights_file.write_text('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="Rights" version="2.21">'
            '<setForNewObjects>false</setForNewObjects><setForAttributesByDefault>true</setForAttributesByDefault>'
            '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
            f'<object><name>{reference}</name><right><name>{right}</name><value>{str(value).lower()}</value></right></object></Rights>',
            encoding='utf-8')
        root=self.model.fixture.root
        raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        q='{'+xml_namespaces.MD+'}'
        registrations=tree[0].find(q+'ChildObjects')
        E.SubElement(registrations,q+'Role').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registrations[:]=sorted(registrations,key=lambda child:order.index(child.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return role,rights

    def test_role_rights_use_native_catalog_form_and_subsystem_context(self):
        from crs_tools.formats import cf_records
        from crs_tools.changes import role_rights_native

        top,middle,leaf=self.add_nested_subsystems()
        subsystem_reference='.'.join('Subsystem.'+self.case.coverage['objects'][oid]['definition']['name']
                                     for oid in (top,middle,leaf))
        catalog=self.case.ids['Catalog'];form=self.case.ids['CommonForm']
        catalog_name=self.case.coverage['objects'][catalog]['definition']['name']
        form_name=self.case.coverage['objects'][form]['definition']['name']
        catalog_reference='Catalog.'+catalog_name
        role,rights=self.add_named_role_reference('ReadNativeCatalog',catalog_reference,'Read')
        field,field_rights=self.add_named_role_reference('ReadNativeCode',catalog_reference+'.StandardAttribute.Code','Read')
        form_role,form_rights=self.add_named_role_reference('UseNativeForm','CommonForm.'+form_name,'Use')
        subsystem_role,subsystem_rights=self.add_named_role_reference('ViewNativeSubsystem',subsystem_reference,'View')
        self.model.advance(*self.model.prepare())
        rights_files={
            role:(rights,catalog,b'<name>Read</name>',b'<name>View</name>'),
            field:(field_rights,catalog,b'<name>Read</name>',b'<name>Update</name>'),
            form_role:(form_rights,form,b'<setForAttributesByDefault>true</setForAttributesByDefault>',
                       b'<setForAttributesByDefault>false</setForAttributesByDefault>'),
            subsystem_role:(subsystem_rights,leaf,b'<setForAttributesByDefault>true</setForAttributesByDefault>',
                            b'<setForAttributesByDefault>false</setForAttributesByDefault>'),
        }
        hidden={catalog,form,top,middle,leaf}
        source_bodies={oid:self.case.image[oid] for oid in set(rights_files)|hidden}
        with self.model.hide_from_export(hidden):
            self.model.initialize_sparse_copy()
            self.materialize(list(rights_files))
            for path,_,old,new in rights_files.values():
                target=self.case.working/path;previous=target.read_bytes()
                updated=previous.replace(old,new,1);self.assertNotEqual(previous,updated)
                target.write_bytes(updated)
            dto,compiled=self.model.prepare()
            keys={oid+'.0' for oid in rights_files}
            self.assertEqual(set(compiled['changed_records']),keys)
            self.assertEqual(set(compiled['role_rights_context']),keys)
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),set(rights_files))
            for oid,(_,dependency,_,_) in rights_files.items():
                docs,body,streams=sent[oid];key=oid+'.0'
                self.assertEqual(body,source_bodies[oid])
                self.assertEqual(role_rights_native.file_references(streams[key]),{dependency})
                self.assertEqual(native.metadata_relations(docs[0][14])[dependency],0)
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),hidden),
                             {oid:source_bodies[oid] for oid in hidden})
            self.model.advance(dto,compiled)

            new_role,_=self.add_named_role_reference('AnotherNativeCatalogRole',catalog_reference,'Read')
            dto,compiled=self.model.prepare()
            self.assertEqual(dto['new_ids'],[new_role])
            self.assertIn(new_role+'.0',compiled['added_records'])
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(role_rights_native.file_references(sent[new_role][2][new_role+'.0']),{catalog})
            self.model.advance(dto,compiled)

            owner=self.case.working/'Roles/ReadNativeCatalog.xml'
            previous=owner.read_bytes()
            updated=previous.replace(b'<Comment/>',b'<Comment>Prepared with native rights context</Comment>')
            self.assertNotEqual(previous,updated)
            owner.write_bytes(updated)
            dto,compiled=self.model.prepare()
            self.assertEqual(compiled['changed_records'],[role])
            self.assertIn(catalog,native.metadata_relations(self.model.verify_packet(dto,compiled)[role][0][0][14]))
            self.model.advance(dto,compiled)

            target=self.case.working/rights
            target.write_bytes(target.read_bytes().replace(catalog_name.encode(),b'MissingRightsCatalog'))
            with self.assertRaisesRegex(ValueError,'(?i)reference|catalog'):
                self.model.prepare()

    def test_frozen_resources_keep_named_references_when_catalog_is_replaced(self):
        self.verify_frozen_exchange_and_role_rebind()

    def test_native_only_exchange_plan_rebinds_frozen_content_and_accepts_whole_edit(self):
        self.verify_frozen_exchange_and_role_rebind(hide_exchange=True)

    def test_native_only_exchange_plan_binds_and_edits_hidden_document(self):
        self.verify_frozen_exchange_and_role_rebind(hide_exchange=True, hide_member=True)

    def test_represented_exchange_plan_binds_hidden_document(self):
        self.verify_frozen_exchange_and_role_rebind(hide_member=True)

    def test_create_exchange_plan_with_hidden_document(self):
        from crs_tools.metadata.native_resource_references import exchange_plan_modes
        from crs_tools.changes import partial_exchange_content

        member=next(oid for oid,row in self.case.coverage['objects'].items()
                    if row['definition'] and row['definition']['kind']=='Document'
                    and row['definition']['name']=='CRSAPI_TestDocument')
        catalog=self.case.ids['Catalog']
        participants={catalog,member}
        original={oid:self.case.image[oid] for oid in participants}
        with self.model.hide_from_export(participants):
            self.model.initialize_sparse_copy('hidden-exchange-participant-creation')
            created,definition=self.model.fixture.clone('ExchangePlan','ExchangeWithNativeDocument')
            path=definition.with_suffix('')/'Ext'/'Content.xml'
            self.assertIn(b'Document.CRSAPI_TestDocument',path.read_bytes())
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(dto['new_ids'],[created])
            self.assertFalse(participants.intersection(dto['changed_ids']))
            stream=created+partial_exchange_content.SUFFIX
            self.assertFalse(compiled['exchange_plan_target_context'][stream]['source_present'])
            self.assertEqual(exchange_plan_modes(sent[created][2][stream]),{member:0,catalog:1})
            self.verify_agent_content_packet(dto,compiled,participants,absent={created})
            self.model.advance(dto,compiled)
            self.assertEqual({oid:self.case.image[oid] for oid in participants},original)
            for oid in participants:self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_move_exchange_plan_files_with_hidden_document(self):
        from crs_tools.metadata.native_resource_references import exchange_plan_modes
        from crs_tools.changes import partial_exchange_content

        definitions={row['definition']['kind']:oid for oid,row in self.case.coverage['objects'].items()
                     if row['definition'] and (row['definition']['kind']=='ExchangePlan'
                     or row['definition']['name']=='CRSAPI_TestDocument')}
        member=definitions['Document']
        exchange=definitions['ExchangePlan']
        original=self.case.image[member]
        with self.model.hide_from_export({member}):
            self.model.initialize_sparse_copy('hidden-exchange-participant-rename')
            old,new=self.rename(exchange,'RenamedExchangeWithNativeDocument')
            path=new.with_suffix('')/'Ext'/'Content.xml'
            raw,count=re.subn(
                br'(<Metadata>Document\.CRSAPI_TestDocument</Metadata>\s*<AutoRecord>)Deny(</AutoRecord>)',
                lambda match:match[1]+b'Allow'+match[2],path.read_bytes())
            self.assertEqual(count,1)
            path.write_bytes(raw)
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            stream=exchange+partial_exchange_content.SUFFIX
            self.assertFalse(dto['new_ids'] or dto['removed_ids'])
            self.assertNotIn(member,dto['changed_ids'])
            self.assertEqual(exchange_plan_modes(sent[exchange][2][stream])[member],1)
            self.model.advance(dto,compiled)
            self.assertFalse(old.exists())
            self.assertEqual(self.case.image[member],original)

    def verify_frozen_exchange_and_role_rebind(self, *, hide_exchange=False, hide_member=False):
        from contextlib import nullcontext
        from crs_tools.changes.external_dependencies import direct_resource_references
        import json
        from crs_tools.metadata import native_streams
        from crs_tools.build import partial_preparation

        exchange=next(oid for oid,row in self.case.coverage['objects'].items()
                      if (row['definition'] or {}).get('kind')=='ExchangePlan')
        self.materialize([exchange])
        definition=self.case.coverage['objects'][exchange]['definition']['path']
        path=definition[:-4]+'/Ext/Content.xml'
        file=self.case.working/path
        previous,_=self.model.fixture.clone('Catalog','ExchangeTarget')
        raw,count=re.subn(br'(<Metadata>)Catalog\.[^<]+(</Metadata>)',
            lambda match:match[1]+b'Catalog.ExchangeTarget'+match[2],file.read_bytes(),count=1)
        self.assertEqual(count,1)
        file.write_bytes(raw)
        role,rights=self.add_named_role_reference('FrozenResourceReader','Catalog.ExchangeTarget','Read')
        self.model.advance(*self.model.prepare())
        original_exchange=self.case.image[exchange]
        hidden={exchange} if hide_exchange else set()
        if hide_member:
            member=next(oid for oid,row in self.case.coverage['objects'].items()
                        if row['definition'] and row['definition']['kind']=='Document'
                        and row['definition']['name']=='CRSAPI_TestDocument')
            member_path=self.case.coverage['objects'][member]['definition']['path']
            original_member=self.case.image[member]
            hidden.add(member)
        if hidden:
            with self.model.hide_from_export(hidden):
                self.model.initialize_sparse_copy('hidden-exchange-plan')
        if hide_exchange:
            self.assertIsNone(self.case.coverage['objects'][exchange]['definition'])
        if hide_member:
            self.assertIsNone(self.case.coverage['objects'][member]['definition'])
        suffix,=(suffix for suffix,row in native_streams.routes('ExchangePlan').items()
                 if row['codec']=='ExchangePlanContent')
        stream=exchange+suffix
        resources={stream:(exchange,path,'exchange-plan-content'),role+'.0':(role,rights,'rights')}
        links={key:direct_resource_references(kind,self.case.image[key]) for key,(_,_,kind) in resources.items()}
        for values in links.values():self.assertIn(previous,values)
        frozen_root=Path(self.case.basis['baseline_directory'])
        frozen={name:(frozen_root/name).read_bytes() for name,row in self.case.coverage['files'].items()
                if set(row['owner_ids'])&{exchange,role}}
        for name in frozen:
            (self.case.working/name).unlink(missing_ok=True)
        replacement,_=self.model.fixture.clone('Catalog','ExchangeTarget',register=False)
        proof={key:dict(owner_id=oid,path=name,role=kind,references={previous:replacement})
               for key,(oid,name,kind) in resources.items()}
        selection=self.model.fixture.compile(True)
        self.assertEqual(selection['resource_reference_retargets'],proof)
        self.assertTrue({exchange,role}<=set(selection['external_snapshot_ids']))
        if hide_member:
            row=selection['exchange_plan_target_context'][stream]['after']['Document.CRSAPI_TestDocument']
            self.assertEqual(row['owner_id'],member)
            self.assertIn(member,selection['snapshot_ids'])
            self.assertNotIn(member,selection['external_snapshot_ids'])
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(compiled['resource_reference_retargets'],proof)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[previous])
        self.assertEqual(sent[exchange][1],original_exchange)
        if hide_member:
            self.assertNotIn(member,dto['changed_ids'])
            self.assertNotIn(member,compiled['changed_records'])
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn('-'+previous,diff)
        self.assertIn('+'+replacement,diff)
        for key,(oid,name,kind) in resources.items():
            self.assertIn(dict(name=key,owner_id=oid,path=name,option='bootstrap-resource'),selection['routed_records'])
            self.assertEqual(compiled['retargeted_streams'][key],[previous])
            self.assertIn(oid,dto['changed_ids'])
            self.assertNotIn(oid,compiled['changed_records'])
            self.assertEqual(direct_resource_references(kind,sent[oid][2][key]),(links[key]-{previous})|{replacement})
            relation=native.metadata_relations(sent[oid][0][0][14])
            self.assertNotIn(previous,relation)
            self.assertIn(replacement,relation)
            self.assertIn(name+' [native references]',diff)
            self.assertFalse((self.case.working/name).exists())
        self.verify_agent_content_packet(dto,compiled,{exchange,role,previous},
            streams={(oid,key) for key,(oid,_,_) in resources.items()})
        review_file=Path(compiled['review_file'])
        saved=review_file.read_bytes()
        proofs=['resource_reference_retargets']
        if hide_member:proofs.append('exchange_plan_target_context')
        for field in proofs:
            review=json.loads(saved)
            review.pop(field)
            partial_baseline.json_file(review_file,review)
            try:
                request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review_file.read_bytes()))
                with self.assertRaisesRegex(ValueError,'Stored lifecycle review differs'):
                    partial_preparation.prepare(request)
            finally:
                review_file.write_bytes(saved)
        with self.model.hide_from_export(hidden) if hidden else nullcontext():
            self.model.advance(dto,compiled)
        baseline=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(baseline/name).read_bytes() for name in frozen},frozen)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])
        if hidden:
            from crs_tools.metadata.native_resource_references import exchange_plan_modes

            member_name=br'Document\.CRSAPI_TestDocument' if hide_member else br'Catalog\.ExchangeTarget'
            changed,count=re.subn(
                br'(<Metadata>'+member_name+br'</Metadata>\s*<AutoRecord>)(Allow|Deny)(</AutoRecord>)',
                lambda match:match[1]+(b'Deny' if match[2]==b'Allow' else b'Allow')+match[3],frozen[path])
            self.assertEqual(count,1)
            file=self.case.working/path
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(changed)
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(dto['changed_ids'],[exchange])
            self.assertEqual(compiled['changed_records'],[stream])
            self.assertEqual(sent[exchange][1],original_exchange)
            self.assertEqual(direct_resource_references('exchange-plan-content',sent[exchange][2][stream]),
                             (links[stream]-{previous})|{replacement})
            if hide_member:
                changed_mode=compiled['exchange_plan_target_context'][stream]['after']['Document.CRSAPI_TestDocument']['mode']
                self.assertEqual(exchange_plan_modes(sent[exchange][2][stream])[member],int(changed_mode=='Allow'))
            with self.model.hide_from_export(hidden):
                self.model.advance(dto,compiled)
            baseline=Path(self.case.basis['baseline_directory'])
            self.assertTrue(xml_compare.file_equal(path,(baseline/path).read_bytes(),changed))
            if hide_exchange:self.assertIsNone(self.case.coverage['objects'][exchange]['definition'])
            self.assertFalse((self.case.working/definition).exists())
            if hide_member:
                self.assertEqual(self.case.image[member],original_member)
                self.assertIsNone(self.case.coverage['objects'][member]['definition'])
                self.assertFalse((self.case.working/member_path).exists())
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])
        if hide_member and not hide_exchange:
            without_member,count=re.subn(
                br'<Item>\s*<Metadata>Document\.CRSAPI_TestDocument</Metadata>\s*'
                br'<AutoRecord>Allow</AutoRecord>\s*</Item>',b'',changed)
            self.assertEqual(count,1)
            for content,present in ((without_member,False),(changed,True)):
                (self.case.working/path).write_bytes(content)
                dto,compiled=self.model.prepare()
                sent=self.model.verify_packet(dto,compiled)
                sides=compiled['exchange_plan_target_context'][stream]
                self.assertEqual(bool(sides['before']),not present)
                self.assertEqual(bool(sides['after']),present)
                self.assertEqual(exchange_plan_modes(sent[exchange][2][stream]).get(member),1 if present else None)
                self.assertEqual(dto['changed_ids'],[exchange])
                self.assertEqual(member in dto['verification'][0]['relations'],present)
                self.verify_agent_content_packet(dto,compiled,{exchange,member},streams={(exchange,stream)},
                    output_name='agent-exchange-add' if present else 'agent-exchange-remove')
                with self.model.hide_from_export(hidden):
                    self.model.advance(dto,compiled)
                self.assertEqual(self.case.image[member],original_member)
                self.assertFalse((self.case.working/member_path).exists())

    def test_role_rights_use_native_catalog_members_without_catalog_xml(self):
        import base64,json,zlib
        from xml.etree import ElementTree as E
        from crs_tools.formats import cf_records
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        catalog=self.case.ids['Catalog']
        self.materialize([catalog])
        definition=self.case.coverage['objects'][catalog]['definition']
        catalog_path=self.case.working/definition['path']
        fixture=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text(encoding='utf-8'))
        stage=json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))['stages']['before']
        q='{'+xml_namespaces.MD+'}';xr='{'+xml_namespaces.READABLE+'}'
        field_name='NativeRightsField';table_name='NativeRightsTable'
        field,table,column=(str(uuid.uuid4()) for _ in range(3))
        attribute=E.fromstring(stage['owner_xml']).find('.//'+q+'Attribute')
        attribute.set('uuid',field)
        attribute.find(q+'Properties/'+q+'Name').text=field_name
        child=copy.deepcopy(attribute);child.set('uuid',column)
        child_props=child.find(q+'Properties')
        for name in ('FillFromFillingValue','FillValue','Use'):
            if (prop:=child_props.find(q+name)) is not None:child_props.remove(prop)
        section=E.Element(q+'TabularSection',uuid=table)
        info=E.SubElement(section,q+'InternalInfo')
        for category in ('TabularSection','TabularSectionRow'):
            row=E.SubElement(info,xr+'GeneratedType',category=category,
                name=f'Catalog{category}.{definition["name"]}.{table_name}')
            for name in ('TypeId','ValueId'):E.SubElement(row,xr+name).text=str(uuid.uuid4())
        properties=E.SubElement(section,q+'Properties')
        for name,value in (('Name',table_name),('Synonym',''),('Comment',''),('ToolTip',''),('FillChecking','DontCheck'),
                           ('Use','ForItem'),('LineNumberLength','5')):
            E.SubElement(properties,q+name).text=value
        E.SubElement(section,q+'ChildObjects').append(child)
        raw=catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        children.insert(0,attribute);children.insert(1,section)
        catalog_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        alias='Catalog.'+definition['name']
        references={alias+'.Attribute.'+field_name:field,alias+'.TabularSection.'+table_name:table,
                    alias+'.TabularSection.'+table_name+'.Attribute.'+field_name:column}
        roles={}
        for index,(selector,identifier) in enumerate(references.items()):
            role,rights=self.add_named_role_reference('ReadNativeMember'+str(index),selector,'View',False)
            roles[role]=(rights,selector,{identifier})
        restricted,restriction=self.add_named_role_reference('ReadNativeRestricted',alias,'Read')
        policy=self.case.working/restriction
        policy.write_bytes(policy.read_bytes().replace(b'</right>',
            f'<restrictionByCondition><field>{field_name}</field><condition>TRUE</condition></restrictionByCondition></right>'.encode()))
        roles[restricted]=(restriction,alias,{catalog,field})
        self.model.advance(*self.model.prepare())
        original=self.case.image[catalog]

        with self.model.hide_from_export({catalog}):
            self.model.initialize_sparse_copy()
            self.materialize(list(roles))
            for path,_,_ in roles.values():
                target=self.case.working/path
                raw=target.read_bytes()
                edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                self.assertNotEqual(raw,edited)
                target.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['changed_records']),{oid+'.0' for oid in roles})
            sent=self.model.verify_packet(dto,compiled)
            for oid,(_,selector,identifiers) in roles.items():
                key=oid+'.0';docs,_,streams=sent[oid]
                self.assertEqual(role_rights_native.file_references(streams[key]),identifiers)
                proof=compiled['role_rights_context'][key]['after'][selector]
                self.assertIn(proof.get('reference_id',proof['owner_id']),identifiers)
                self.assertIn(catalog,native.metadata_relations(docs[0][14]))
            restriction_field=compiled['role_rights_context'][restricted+'.0']['after'][alias+'.Attribute.'+field_name]
            self.assertEqual(restriction_field['reference_id'],field)
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),{catalog})[catalog],original)
            self.model.advance(dto,compiled)

            direct=alias+'.Attribute.'+field_name
            nested=alias+'.TabularSection.'+table_name+'.Attribute.'+field_name
            role,rights=self.add_named_role_reference('AnotherNativeMember',direct,'View',False)
            key=role+'.0'
            dto,compiled=self.model.prepare()
            self.assertEqual(dto['new_ids'],[role])
            self.assertEqual(role_rights_native.file_references(self.model.verify_packet(dto,compiled)[role][2][key]),{field})
            self.model.advance(dto,compiled)

            target=self.case.working/rights
            target.write_bytes(target.read_bytes().replace(direct.encode(),nested.encode()))
            dto,compiled=self.model.prepare()
            proof=compiled['role_rights_context'][key]
            self.assertEqual(proof['before'][direct]['reference_id'],field)
            self.assertEqual(proof['after'][nested]['reference_id'],column)
            self.assertEqual(role_rights_native.file_references(self.model.verify_packet(dto,compiled)[role][2][key]),{column})
            self.model.advance(dto,compiled)

            target.write_bytes(target.read_bytes().replace(field_name.encode(),b'MissingNativeMember'))
            with self.assertRaisesRegex(ValueError,'(?i)reference|unresolved'):
                self.model.prepare()

    def test_role_rights_use_native_document_without_document_xml(self):
        import base64,json,zlib
        from xml.etree import ElementTree as E
        from crs_tools.formats import cf_records
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces
        from test_partial_inline import tabular_section

        document,definition=next((oid,row['definition']) for oid,row in self.case.coverage['objects'].items()
                                 if row['definition'] and row['definition']['kind']=='Document')
        self.materialize([document])
        path=self.case.working/definition['path']
        q='{'+xml_namespaces.MD+'}'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        section=tabular_section('Document',definition['name'])
        table_name=section.findtext(q+'Properties/'+q+'Name')
        column=section.find(q+'ChildObjects/'+q+'Attribute')
        column_name=column.findtext(q+'Properties/'+q+'Name')
        fixture=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text(encoding='utf-8'))
        stage=json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))['stages']['before']
        attribute=E.fromstring(stage['owner_xml']).find('.//'+q+'Attribute')
        attribute.set('uuid',str(uuid.uuid4()))
        props=attribute.find(q+'Properties')
        props.remove(props.find(q+'Use'))
        attribute_name=props.findtext(q+'Name')
        children=tree[0].find(q+'ChildObjects')
        children.insert(0,attribute)
        children.insert(1,section)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        base='Document.'+definition['name']
        table=base+'.TabularSection.'+table_name
        rights=((base+'.StandardAttribute.Number',document),
                (base+'.Attribute.'+attribute_name,attribute.get('uuid')),
                (table,section.get('uuid')),(table+'.Attribute.'+column_name,column.get('uuid')))
        roles={}
        for index,(selector,reference) in enumerate(rights):
            role,source=self.add_named_role_reference('ReadDocumentNative'+str(index),selector,'View',False)
            roles[role]=(source,selector,{reference})
        restricted,restriction=self.add_named_role_reference('ReadDocumentRestricted',base,'Read')
        policy=self.case.working/restriction
        policy.write_bytes(policy.read_bytes().replace(b'</right>',
            f'<restrictionByCondition><field>{attribute_name}</field><condition>TRUE</condition></restrictionByCondition></right>'.encode()))
        roles[restricted]=(restriction,base,{document,attribute.get('uuid')})
        self.model.advance(*self.model.prepare())
        original=self.case.image[document]

        with self.model.hide_from_export({document}):
            self.model.initialize_sparse_copy()
            self.materialize(list(roles))
            for source,_,_ in roles.values():
                target=self.case.working/source
                raw=target.read_bytes()
                edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                self.assertNotEqual(raw,edited)
                target.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['changed_records']),{role+'.0' for role in roles})
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),set(roles))
            for role,(_,selector,references) in roles.items():
                key=role+'.0';docs,_,streams=sent[role]
                self.assertEqual(role_rights_native.file_references(streams[key]),references)
                matches=compiled['role_rights_context'][key]['after']
                proof=matches[base if '.StandardAttribute.' in selector else selector]
                self.assertIn(proof.get('reference_id',proof['owner_id']),references)
                self.assertIn(document,native.metadata_relations(docs[0][14]))
            restriction_field=compiled['role_rights_context'][restricted+'.0']['after'][base+'.Attribute.'+attribute_name]
            self.assertEqual(restriction_field['reference_id'],attribute.get('uuid'))
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),{document})[document],original)

    def test_information_register_create_change_field_type_rename_and_remove(self):
        from xml.etree import ElementTree as ET
        from crs_tools.formats import xml_namespaces

        configuration=self.case.ids['Configuration']
        self.materialize([configuration])
        root=self.case.working/'Configuration.xml'
        register,_,declaration=fixtures.add_information_register(root)
        dto,compiled=self.model.prepare()
        self.assertEqual(dto['new_ids'],[register])
        self.model.verify_packet(dto,compiled)
        self.model.advance(dto,compiled)

        q='{'+xml_namespaces.MD+'}'
        core='{http://v8.1c.ru/8.1/data/core}'
        field_path=q+'ChildObjects/'+q+'Attribute'
        raw=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        field=tree[0].find(field_path)
        attribute=field.get('uuid')
        type_spec=field.find(q+'Properties/'+q+'Type')
        type_spec.find(core+'Type').text='xs:string'
        qualifiers=ET.SubElement(type_spec,core+'StringQualifiers')
        ET.SubElement(qualifiers,core+'Length').text='20'
        ET.SubElement(qualifiers,core+'AllowedLength').text='Variable'
        declaration.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.model.prepare()
        self.assertEqual(dto['changed_ids'],[register])
        self.model.verify_packet(dto,compiled)
        self.model.advance(dto,compiled)

        name='RenamedInformationRegister'
        _,target=self.rename(register,name)
        dto,compiled=self.model.prepare()
        self.assertIn(register,dto['changed_ids'])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.model.verify_packet(dto,compiled)
        receipt=self.model.advance(dto,compiled)
        relative=target.relative_to(self.case.working)
        saved=ET.parse(Path(receipt['baseline_directory'])/relative).getroot()[0].find(field_path)
        self.assertEqual(saved.get('uuid'),attribute)
        self.assertEqual(saved.findtext(q+'Properties/'+q+'Type/'+core+'Type'),'xs:string')
        self.assertEqual(saved.findtext(q+'Properties/'+q+'Type/'+core+'StringQualifiers/'+core+'Length'),'20')

        raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        children.remove(next(node for node in children.findall(q+'InformationRegister') if node.text==name))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        target.unlink()
        dto,compiled=self.model.prepare()
        self.assertEqual(dto['removed_ids'],[register])
        receipt=self.model.advance(dto,compiled)
        self.assertNotIn(register,self.case.coverage['objects'])
        self.assertFalse((Path(receipt['baseline_directory'])/relative).exists())

    def test_information_register_resource_changes_type_with_matching_role_rights(self):
        from xml.etree import ElementTree as E
        from crs_tools.changes import metadata_type_references, role_rights_native
        from crs_tools.formats import xml_namespaces, xml_type_text

        self.materialize([self.case.ids['Configuration']])
        register,name,path=fixtures.add_information_register(self.case.working/'Configuration.xml')
        q='{'+xml_namespaces.MD+'}'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        resource=copy.deepcopy(children.find(q+'Attribute'))
        resource.tag=q+'Resource'
        resource_id=str(uuid.uuid4())
        resource.set('uuid',resource_id)
        resource.find(q+'Properties/'+q+'Name').text='OriginalResource'
        children.insert(0,resource)
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        selector=f'InformationRegister.{name}.Resource.'
        role,right_path=self.add_named_role_reference('ReadTypedRegisterResource',
                                                       selector+'OriginalResource','View',False)
        rights=self.case.working/right_path
        rights.write_bytes(rights.read_bytes().replace(b'</object>',
            b'<right><name>Edit</name><value>false</value></right></object>'))
        self.model.advance(*self.model.prepare())

        catalog=self.case.ids['Catalog']
        catalog_name=self.case.coverage['objects'][catalog]['definition']['name']
        catalog_path=self.case.coverage['objects'][catalog]['definition']['path']
        declaration=E.parse(Path(self.case.basis['baseline_directory'])/catalog_path).getroot()[0]
        reference_type=next(node for node in declaration.iter()
                            if node.get('category')=='Ref').findtext('{'+xml_namespaces.READABLE+'}TypeId')
        right_xml=rights.read_bytes()
        updated_rights=right_xml.replace(b'OriginalResource',b'ReferenceResource').replace(
            b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        resource=tree[0].find(q+'ChildObjects/'+q+'Resource')
        properties=resource.find(q+'Properties')
        properties.find(q+'Name').text='ReferenceResource'
        type_spec=properties.find(q+'Type')
        tag='{'+xml_namespaces.CORE+'}Type'
        field=type_spec.find(tag)
        field.text='cfg:CatalogRef.'+catalog_name
        scopes.declarations[field]['cfg']=xml_type_text.CONFIG_NAMESPACE
        type_spec[:]=[field]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        rights.write_bytes(updated_rights)

        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(set(sent),{register,role})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertIn(resource_id.encode(),sent[register][1])
        types=metadata_type_references.type_ids(native.Parser(sent[register][1].decode('utf-8-sig')).documents())
        self.assertIn(reference_type,types)
        self.assertIn(catalog,native.metadata_relations(sent[register][0][0][14]))
        self.assertEqual(role_rights_native.file_references(sent[role][2][role+'.0']),{resource_id})
        receipt=self.model.advance(dto,compiled)
        stored=Path(receipt['baseline_directory'])/path.relative_to(self.case.working)
        resource=E.parse(stored).getroot()[0].find(q+'ChildObjects/'+q+'Resource')
        self.assertEqual(resource.get('uuid'),resource_id)
        self.assertEqual(resource.findtext(q+'Properties/'+q+'Type/'+tag),'cfg:CatalogRef.'+catalog_name)

        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        children.remove(children.find(q+'Resource'))
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'(?i)role|right|resource'):
            self.model.prepare()
        namespace='{http://v8.1c.ru/8.2/roles}'
        rights_raw=updated_rights.decode('utf-8')
        rights_xml,rights_scopes=xml_namespaces.parse(rights_raw)
        rights_xml.remove(rights_xml.find(namespace+'object'))
        rights.write_text(xml_namespaces.render(rights_xml,rights_raw,rights_scopes),encoding='utf-8')
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(set(sent),{register,role})
        self.assertIn(catalog,compiled['source_type_owners'])
        self.assertNotIn(catalog,compiled['compilation_context']['object_ids'])
        self.assertNotIn(resource_id.encode(),sent[register][1])
        self.assertNotIn(catalog,native.metadata_relations(sent[register][0][0][14]))
        self.assertFalse(role_rights_native.file_references(sent[role][2][role+'.0']))
        self.verify_agent_content_packet(dto,compiled,{register,role,catalog},streams=[(role,role+'.0')])
        self.model.advance(dto,compiled)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def check_partial_role_rename(self, *, edit=False, rename_owner=False, conflict=False, opaque=False):
        from contextlib import nullcontext
        from crs_tools.formats import cf_records
        from crs_tools.build import partial_preparation
        from crs_tools.changes import partial_refresh
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        self.materialize([self.case.ids['Configuration']])
        config = self.case.working/'Configuration.xml'
        register, _, relative = fixtures.add_calculation_register(config)
        path = self.case.working/relative
        q = '{'+xml_namespaces.MD+'}'
        tree, _ = xml_namespaces.parse(path.read_text(encoding='utf-8-sig'))
        owner_name = tree[0].findtext(q+'Properties/'+q+'Name')
        resource = tree[0].find(q+'ChildObjects/'+q+'Resource')
        field_id = resource.get('uuid')
        old_name = resource.findtext(q+'Properties/'+q+'Name')
        new_name = 'RenamedSparseResource'
        owner = 'CalculationRegister.'+owner_name
        role, rights_path = self.add_named_role_reference('ReadSparseCalculationResource', owner, 'Read')
        rights = self.case.working/rights_path
        original = rights.read_bytes().replace(b'</right>',
            f'<restrictionByCondition><field>{old_name}</field><condition>TRUE</condition></restrictionByCondition></right>'.encode(), 1)
        original = original.replace(b'</Rights>',
            (f'<object><name>{owner}.Resource.{old_name}</name>'
             '<right><name>View</name><value>false</value></right>'
             '<right><name>Edit</name><value>false</value></right></object></Rights>').encode())
        rights.write_bytes(original)
        self.model.advance(*self.model.prepare())

        if opaque:
            with self.model.hide_from_export({role}):
                self.model.initialize_sparse_copy('opaque-role-stable-rename')
            self.materialize([register])
            self.assertIsNone(self.case.coverage['objects'][role]['definition'])
            config = self.case.working/'Configuration.xml'
            path = self.case.working/relative
            rights = self.case.working/rights_path
        before = self.case.image
        stream = role+'.0'
        self.assertEqual(role_rights_native.file_references(before[stream]), {register, field_id})
        frozen = Path(self.case.basis['baseline_directory'])
        original = (frozen/rights_path).read_bytes()
        for name, row in self.case.coverage['files'].items():
            if row['owner_ids'] == [role]:
                (self.case.working/name).unlink(missing_ok=True)
        if edit:
            submitted = original.replace(b'<condition>TRUE<', b'<condition>FALSE<')
            self.assertNotEqual(submitted, original)
            rights.parent.mkdir(parents=True, exist_ok=True)
            rights.write_bytes(submitted)

        raw = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].find(q+'ChildObjects/'+q+'Resource/'+q+'Properties/'+q+'Name').text = new_name
        new_owner = owner
        if rename_owner:
            label = 'RenamedSparseRegister'
            tree[0].find(q+'Properties/'+q+'Name').text = label
            for node in tree[0].iter('{'+xml_namespaces.READABLE+'}GeneratedType'):
                node.attrib['name'] = node.attrib['name'].partition('.')[0]+'.'+label
            config.write_bytes(config.read_bytes().replace(f'>{owner_name}<'.encode(), f'>{label}<'.encode()))
            moved = path.with_name(label+'.xml')
            path.unlink()
            path = moved
            new_owner = 'CalculationRegister.'+label
        path.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        dto, compiled = self.model.prepare()
        sent = self.model.verify_packet(dto, compiled)
        image = cf_records.read_records(compiled['compiled_cf'], {role, stream, 'versions'})
        self.assertEqual(image[role], before[role])
        self.assertEqual(role_rights_native.file_references(image[stream]), {register, field_id})
        self.assertEqual(set(sent), {register, role} if edit else {register})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        target = (submitted if edit else original).replace(old_name.encode(),new_name.encode()).replace(owner.encode(),new_owner.encode())
        if edit:
            self.assertIn(b'"FALSE"',image[stream])
            self.assertEqual(rights.read_bytes(),submitted)
            staged = Path(compiled['review_file']).parent/'unprojected'/rights_path
            self.assertEqual(staged.read_bytes(),submitted)
            self.assertEqual(set(compiled['projected_reference_files']),{rights_path})
            if opaque:
                self.assertTrue(compiled['role_rights_context'][stream]['opaque'])
            if not rename_owner and not conflict and not opaque:
                staged.write_bytes(submitted+b'<!-- changed after review -->')
                with self.assertRaisesRegex(ValueError, 'Original projected partial files changed'):
                    partial_preparation.prepare(self.model.request(compiled))
                staged.write_bytes(submitted)
        else:
            self.assertNotIn('projected_reference_files',compiled)
            self.assertEqual(image[stream],before[stream])
            self.assertEqual(repository_cache.versions(image['versions'])[stream],
                             repository_cache.versions(before['versions'])[stream])
        if conflict:
            import base64
            from crs_tools.workspace import workspace_recovery

            newer = submitted+b'<!-- later edit -->'
            rights.write_bytes(newer)
            with self.assertRaises(partial_refresh.WorkspaceConflict):
                self.model.advance(dto,compiled)
            self.assertEqual(rights.read_bytes(),newer)
            update = self.model.last_update
            recovery = {key:update[key] for key in ('cache_directory','receipt_id','receipt_sha256','workspace_policy')}
            recovery.update(packet_sha256=repository_cache.digest(base64.b64decode(dto['data'])),
                binding={key:compiled[key] for key in ('repository_id','platform')})
            evidence = workspace_recovery.inspect(dict(recovery,refresh=True))
            row, = evidence['files']
            self.assertEqual(row['path'],rights_path)
            self.assertEqual(Path(row['base_file']).read_bytes(),submitted)
            self.assertEqual(Path(row['local_file']).read_bytes(),newer)
            self.assertEqual(Path(row['incoming_file']).read_bytes(),target)
            resolved = workspace_recovery.resolve(dict(recovery,conflict_sha256=evidence['conflict_sha256'],
                resolutions=[dict(path=rights_path,choice='incoming',expected_local_sha256=row['current_local_sha256'])]))
            self.assertTrue(resolved['workspace_updated'])
            self.assertEqual(rights.read_bytes(),target)
            return
        with self.model.hide_from_export({role}) if opaque else nullcontext():
            self.model.advance(dto,compiled)
        confirmed = Path(self.case.basis['baseline_directory'])/rights_path
        self.assertTrue(xml_compare.file_equal(rights_path,confirmed.read_bytes(),target))
        if edit:
            self.assertEqual(rights.read_bytes(),target)
        else:
            self.assertFalse(rights.exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_rename_keeps_unmaterialized_role_stream(self):
        self.check_partial_role_rename()

    def test_inline_rename_and_edited_role_condition_share_partial_packet(self):
        self.check_partial_role_rename(edit=True)

    def test_stored_rename_and_edited_role_condition_share_partial_packet(self):
        self.check_partial_role_rename(edit=True,rename_owner=True)

    def test_partial_rename_edits_role_without_exported_declaration(self):
        self.check_partial_role_rename(edit=True,opaque=True)

    def test_projected_partial_role_does_not_replace_later_edit(self):
        self.check_partial_role_rename(edit=True,conflict=True)

    def test_role_rights_use_native_information_register_fields(self):
        from xml.etree import ElementTree as E
        from crs_tools.formats import cf_records
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        self.materialize([self.case.ids['Configuration']])
        register,name,path=fixtures.add_information_register(self.case.working/'Configuration.xml')
        q='{'+xml_namespaces.MD+'}'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        attribute=children.find(q+'Attribute')
        fields={'Attribute':(attribute.findtext(q+'Properties/'+q+'Name'),attribute.get('uuid'))}
        for kind,name_in_register in (('Resource','Balance'),('Dimension','KeyText')):
            node=copy.deepcopy(attribute)
            node.tag=q+kind
            node.set('uuid',str(uuid.uuid4()))
            props=node.find(q+'Properties')
            props.find(q+'Name').text=name_in_register
            if kind=='Dimension':
                position=list(props).index(props.find(q+'Indexing'))
                flags=(('Master','false'),('MainFilter','true'),('DenyIncompleteValues','false'))
                for offset,(tag,value) in enumerate(flags):
                    prop=E.Element(q+tag);prop.text=value;props.insert(position+offset,prop)
                E.SubElement(props,q+'TypeReductionMode').text='TransformValues'
            children.append(node)
            fields[kind]=name_in_register,node.get('uuid')
        order=('Resource','Attribute','Dimension')
        children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(q)))
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        selector='InformationRegister.'+name
        roles={}
        for kind,(field,oid) in fields.items():
            role,right=self.add_named_role_reference('ReadNativeRegister'+kind,selector+'.'+kind+'.'+field,'View',False)
            roles[role]=(right,{oid})
        restricted,policy=self.add_named_role_reference('ReadNativeRestrictedRegister',selector,'Read')
        restriction=self.case.working/policy
        restriction.write_bytes(restriction.read_bytes().replace(b'</right>',
            b'<restrictionByCondition><field>KeyText</field><condition>TRUE</condition></restrictionByCondition></right>'))
        dimension=fields['Dimension'][1];resource=fields['Resource'][1]
        roles[restricted]=(policy,{register,dimension})
        self.model.advance(*self.model.prepare())
        original=self.case.image[register]

        with self.model.hide_from_export({register}):
            self.model.initialize_sparse_copy()
            self.materialize(list(roles))
            for path,_ in roles.values():
                target=self.case.working/path
                raw=target.read_bytes()
                edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                self.assertNotEqual(raw,edited)
                target.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['changed_records']),{role+'.0' for role in roles})
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),set(roles))
            for role,(_,references) in roles.items():
                key=role+'.0';docs,_,streams=sent[role]
                self.assertEqual(role_rights_native.file_references(streams[key]),references)
                self.assertIn(register,native.metadata_relations(docs[0][14]))
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),{register})[register],original)
            self.model.advance(dto,compiled)

            key=restricted+'.0'
            restriction=self.case.working/policy
            raw=restriction.read_bytes()
            edited=raw.replace(b'<field>KeyText</field>',b'<field>Balance</field>')
            self.assertNotEqual(raw,edited)
            restriction.write_bytes(edited)
            dto,compiled=self.model.prepare()
            proof=compiled['role_rights_context'][key]
            self.assertEqual(proof['before'][selector+'.Dimension.KeyText']['reference_id'],dimension)
            self.assertEqual(proof['after'][selector+'.Resource.Balance']['reference_id'],resource)
            packet=self.model.verify_packet(dto,compiled)
            self.assertEqual(role_rights_native.file_references(packet[restricted][2][key]),{register,resource})

    def test_role_rights_use_native_accumulation_register_fields(self):
        from xml.etree import ElementTree as E
        from crs_tools.formats import cf_records
        from crs_tools.metadata import metadata_structure
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        self.materialize([self.case.ids['Configuration']])
        fixture=Path(__file__).parent/'fixtures/ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml'
        q='{'+xml_namespaces.MD+'}'
        raw=fixture.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        owner=tree[0]
        register=owner.get('uuid')
        name=owner.findtext(q+'Properties/'+q+'Name')
        path=self.case.working/'AccumulationRegisters'/f'{name}.xml'
        path.parent.mkdir(exist_ok=True)
        children=owner.find(q+'ChildObjects')
        attribute=copy.deepcopy(children.find(q+'Dimension'))
        attribute.tag=q+'Attribute'
        attribute.set('uuid',str(uuid.uuid4()))
        props=attribute.find(q+'Properties')
        props.find(q+'Name').text='CommentField'
        for tag in ('DenyIncompleteValues','UseInTotals'):props.remove(props.find(q+tag))
        children.insert(1,attribute)
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        root=self.case.working/'Configuration.xml'
        raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        declarations=tree[0].find(q+'ChildObjects')
        E.SubElement(declarations,q+'AccumulationRegister').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        declarations[:]=sorted(declarations,key=lambda item:order.index(item.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        selector='AccumulationRegister.'+name
        roles={}
        for node in children:
            category=node.tag.removeprefix(q)
            field=node.findtext(q+'Properties/'+q+'Name')
            role,right=self.add_named_role_reference('ReadAccumulation'+category,
                selector+'.'+category+'.'+field,'View',False)
            roles[role]=(right,{node.get('uuid')})
        resource=children.find(q+'Resource')
        field=resource.findtext(q+'Properties/'+q+'Name')
        role,right=self.add_named_role_reference('ReadAccumulationRestricted',selector,'Read')
        restriction=self.case.working/right
        restriction.write_bytes(restriction.read_bytes().replace(b'</right>',
            f'<restrictionByCondition><field>{field}</field><condition>TRUE</condition></restrictionByCondition></right>'.encode()))
        roles[role]=(right,{register,resource.get('uuid')})
        self.model.advance(*self.model.prepare())
        original=self.case.image[register]

        with self.model.hide_from_export({register}):
            self.model.initialize_sparse_copy()
            self.materialize(list(roles))
            for right,_ in roles.values():
                target=self.case.working/right
                raw=target.read_bytes()
                edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                self.assertNotEqual(raw,edited)
                target.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['changed_records']),{role+'.0' for role in roles})
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),set(roles))
            for role,(_,references) in roles.items():
                key=role+'.0';docs,_,streams=sent[role]
                self.assertEqual(role_rights_native.file_references(streams[key]),references)
                self.assertIn(register,native.metadata_relations(docs[0][14]))
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),{register})[register],original)

    def test_role_rights_use_native_accounting_register_and_chart_context(self):
        from xml.etree import ElementTree as E
        from crs_tools.metadata import compiled_graph
        from crs_tools.formats import cf_records
        from crs_tools.metadata import metadata_structure
        from crs_tools.metadata import native_object_profiles
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces
        from test_account_standard_table import AccountStandardTableTests

        self.materialize([self.case.ids['Configuration']])
        q='{'+xml_namespaces.MD+'}';xr=compiled_graph.XR
        AccountStandardTableTests.setUpClass()
        fixture=AccountStandardTableTests.cases['disabled-linked']
        charts={row['kind']:row['xml'] for row in fixture['records']
                if row['kind'] in ('ChartOfAccounts','ChartOfCharacteristicTypes')}
        raw=(Path(__file__).parent/'fixtures/ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml').read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        register=str(uuid.uuid4());name='FixtureAccounting'
        owner=tree[0];owner.tag=q+'AccountingRegister';owner.set('uuid',register)
        layout=native_object_profiles.layout('AccountingRegister')
        internal=owner.find(q+'InternalInfo');internal.clear()
        for category in layout['generated_categories']:
            entry=E.SubElement(internal,xr+'GeneratedType',category=category,
                               name='AccountingRegister'+category+'.'+name)
            for tag in ('TypeId','ValueId'):E.SubElement(entry,xr+tag).text=str(uuid.uuid4())
        properties=owner.find(q+'Properties');properties.clear()
        E.SubElement(properties,q+'Name').text=name
        E.SubElement(properties,q+'Synonym');E.SubElement(properties,q+'Comment')
        for tag,value in layout['defaults'].items():E.SubElement(properties,q+tag).text=value
        properties.insert(list(properties).index(properties.find(q+'Correspondence')),E.Element(q+'ChartOfAccounts'))
        properties.find(q+'PeriodAdjustmentLength').text='1'
        members=owner.find(q+'ChildObjects')
        attribute=copy.deepcopy(members.find(q+'Dimension'))
        attribute.tag=q+'Attribute';attribute.set('uuid',str(uuid.uuid4()))
        props=attribute.find(q+'Properties')
        props.find(q+'Name').text='CommentField'
        for tag in ('DenyIncompleteValues','UseInTotals'):props.remove(props.find(q+tag))
        members.insert(1,attribute)
        for kind,tail in (('Dimension','DenyIncompleteValues'),('Resource','FullTextSearch')):
            props=members.find(q+kind+'/'+q+'Properties')
            position=list(props).index(props.find(q+tail))
            flag=E.Element(q+'Balance');flag.text='true';props.insert(position,flag)
            props.insert(position+1,E.Element(q+'AccountingFlag'))
            if kind=='Resource':props.insert(position+2,E.Element(q+'ExtDimensionAccountingFlag'))
            else:props.remove(props.find(q+'UseInTotals'))
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        register_xml=xml_namespaces.render(tree,raw,scopes)

        config=self.case.working/'Configuration.xml'
        raw=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        declarations=tree[0].find(q+'ChildObjects')
        owners={}
        for kind,source in (*charts.items(),('AccountingRegister',register_xml)):
            doc,bindings=xml_namespaces.parse(source)
            node=doc[0];props=node.find(q+'Properties')
            title=props.findtext(q+'Name')
            if kind=='AccountingRegister':props.find(q+'ChartOfAccounts').text='ChartOfAccounts.'+owners['ChartOfAccounts'][1]
            if (children:=node.find(q+'ChildObjects')) is not None:
                children[:]=[child for child in children if child.tag!=q+'Form']
            for prop in props:
                if (prop.text or '').startswith(kind+'.'+title+'.Form.'):prop.text=None
            folder=kind.replace('ChartOf','ChartsOf') if kind.startswith('Chart') else 'AccountingRegisters'
            path=self.case.working/folder/(title+'.xml')
            path.parent.mkdir(exist_ok=True)
            path.write_text(xml_namespaces.render(doc,source,bindings),encoding='utf-8')
            E.SubElement(declarations,q+kind).text=title
            owners[kind]=node.get('uuid'),title
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        declarations[:]=sorted(declarations,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        selector='AccountingRegister.'+name
        roles={}
        for node in members:
            category=node.tag.removeprefix(q)
            field=node.findtext(q+'Properties/'+q+'Name')
            role,right=self.add_named_role_reference('ReadAccounting'+category,
                selector+'.'+category+'.'+field,'View',False)
            roles[role]=(right,{node.get('uuid')})
        role,right=self.add_named_role_reference('ReadAccountingRestricted',selector,'Read')
        policy=self.case.working/right
        policy.write_bytes(policy.read_bytes().replace(b'</right>',
            b'<restrictionByCondition><field>Key</field><condition>TRUE</condition></restrictionByCondition></right>'))
        roles[role]=(right,{register,members.find(q+'Dimension').get('uuid')})
        self.model.advance(*self.model.prepare())
        opaque={oid for oid,_ in owners.values()}
        original={oid:self.case.image[oid] for oid in opaque}

        with self.model.hide_from_export(opaque):
            self.model.initialize_sparse_copy()
            self.materialize(list(roles))
            for right,_ in roles.values():
                target=self.case.working/right
                raw=target.read_bytes()
                edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                self.assertNotEqual(raw,edited)
                target.write_bytes(edited)
            dto,compiled=self.model.prepare()
            self.assertEqual(set(compiled['changed_records']),{role+'.0' for role in roles})
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(sent),set(roles))
            for role,(_,references) in roles.items():
                key=role+'.0';docs,_,streams=sent[role]
                self.assertEqual(role_rights_native.file_references(streams[key]),references)
                self.assertIn(register,native.metadata_relations(docs[0][14]))
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),opaque),original)

    def test_role_rights_use_native_calculation_register_and_plan(self):
        from unittest.mock import patch
        from xml.etree import ElementTree as E
        from crs_tools.changes import calculation_register_search
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        self.materialize([self.case.ids['Configuration']])
        register,plan,register_path=fixtures.add_calculation_register(self.case.working/'Configuration.xml')
        q='{'+xml_namespaces.MD+'}'
        owner=E.parse(self.case.working/register_path).getroot()[0]
        name=owner.findtext(q+'Properties/'+q+'Name')
        members=owner.find(q+'ChildObjects')
        dimension=members.find(q+'Dimension')
        roles={}
        selector='CalculationRegister.'+name
        for member in members:
            category=member.tag.removeprefix(q)
            field=member.findtext(q+'Properties/'+q+'Name')
            role,right=self.add_named_role_reference('ReadCalculation'+category,
                selector+'.'+category+'.'+field,'View',False)
            roles[role]=(right,{member.get('uuid')})
        restricted,policy=self.add_named_role_reference('ReadCalculationRestricted',selector,'Read')
        restriction=self.case.working/policy
        restriction.write_bytes(restriction.read_bytes().replace(b'</right>',
            b'<restrictionByCondition><field>Key</field><condition>TRUE</condition></restrictionByCondition></right>'))
        roles[restricted]=(policy,{register,dimension.get('uuid')})

        self.model.advance(*self.model.prepare())
        opaque={register,plan}
        original={oid:self.case.image[oid] for oid in opaque}
        execute=ibcmd_backend.Compiler.execute
        context_flags=[]

        def capture_context(driver,*args,**options):
            if args[:2]==('cf','bootstrap'):
                target=Path(args[2])/register_path
                if target.is_file():
                    node=E.parse(target).getroot()[0]
                    context_flags.append(node.findtext(q+'Properties/'+q+'FullTextSearch'))
            return execute(driver,*args,**options)

        def omit_search_default(driver,*args,**options):
            report=execute(driver,*args,**options)
            if args[:2]==('cf','export'):
                path=Path(args[3])/register_path
                if path.is_file():
                    mode,omitted=calculation_register_search.search_property(path.read_bytes(),register,name)
                    self.assertEqual(mode,'Use')
                    if omitted is not None:path.write_bytes(omitted)
            return report

        for hide in (True,False):
            with self.subTest(hide=hide):
                with (self.model.hide_from_export(opaque) if hide else patch.object(ibcmd_backend.Compiler,'execute',omit_search_default)):
                    self.model.initialize_sparse_copy('opaque-catalog' if hide else 'visible-calculation')
                self.materialize(list(roles) if hide else [*roles,register])
                declaration=self.case.working/register_path
                if not hide:
                    old_declaration=declaration.read_bytes()
                    self.assertIsNone(E.fromstring(old_declaration)[0].find(q+'Properties/'+q+'FullTextSearch'))
                    text=old_declaration.decode('utf-8-sig')
                    doc,bindings=xml_namespaces.parse(text)
                    E.SubElement(doc[0].find(q+'Properties'),q+'FullTextSearch').text='Use'
                    explicit_default=xml_namespaces.render(doc,text,bindings).encode('utf-8')
                    declaration.write_bytes(explicit_default)
                    for plan_only in (True,False):
                        result=self.model.fixture.compile(plan_only)
                        self.assertFalse(result['has_changes'])
                        self.assertEqual(result['object_ids'],[])
                        self.assertEqual(result['changed_files'],[])
                        self.assertNotIn('compiled_cf',result)
                for right,_ in roles.values():
                    target=self.case.working/right
                    raw=target.read_bytes()
                    edited=raw.replace(b'<setForNewObjects>false</setForNewObjects>',b'<setForNewObjects>true</setForNewObjects>')
                    self.assertNotEqual(raw,edited)
                    target.write_bytes(edited)
                context_flags.clear()
                with patch.object(ibcmd_backend.Compiler,'execute',capture_context):
                    dto,compiled=self.model.prepare()
                self.assertEqual(set(compiled['changed_records']),{role+'.0' for role in roles})
                sent=self.model.verify_packet(dto,compiled)
                self.assertEqual(set(sent),set(roles))
                for role,(_,references) in roles.items():
                    key=role+'.0';docs,_,streams=sent[role]
                    self.assertEqual(role_rights_native.file_references(streams[key]),references)
                    self.assertIn(register,native.metadata_relations(docs[0][14]))
                self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),opaque),original)
                if not hide:
                    self.assertEqual(context_flags,['Use'])
                    self.assertNotIn(register_path,compiled['changed_files'])
                    self.assertEqual(declaration.read_bytes(),explicit_default)
                    text=old_declaration.decode('utf-8-sig')
                    doc,bindings=xml_namespaces.parse(text)
                    doc[0].find(q+'Properties/'+q+'Comment').text='Selected register edit'
                    declaration.write_text(xml_namespaces.render(doc,text,bindings),encoding='utf-8')

                    def lose_comment(driver,*args,**options):
                        report=execute(driver,*args,**options)
                        if args[:2]==('cf','export'):
                            target=Path(args[3])/register_path
                            if target.is_file():
                                original=target.read_bytes()
                                self.assertIn(b'Selected register edit',original)
                                target.write_bytes(original.replace(b'Selected register edit',b'Lost comment'))
                        return report

                    def verify_register_edit(mode,owners):
                        with patch.object(ibcmd_backend.Compiler,'execute',capture_context):
                            dto,compiled=self.model.prepare()
                        self.assertEqual(context_flags.pop(),mode)
                        self.assertEqual(set(dto['changed_ids']),owners)
                        result=self.model.verify_packet(dto,compiled)
                        body,=native.Parser(result[register][1].decode('utf-8-sig')).documents()
                        self.assertEqual(native.val(body[1][27]),str(int(mode=='Use')))
                        if mode=='Use':
                            xml=(self.case.working/register_path).read_bytes()
                            body[1][27]=native.atom(0)
                            self.assertFalse(calculation_register_search.matches_export(register_path,xml,xml,
                                native.text_bytes([body]),self.case.basis['platform'],register,name))
                        self.model.advance(dto,compiled)

                    with patch.object(ibcmd_backend.Compiler,'execute',lose_comment):
                        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
                            self.model.prepare()
                    verify_register_edit('Use',{register,*roles})

                    declaration=self.case.working/register_path
                    text=declaration.read_text(encoding='utf-8-sig')
                    doc,bindings=xml_namespaces.parse(text)
                    props=doc[0].find(q+'Properties')
                    field=props.find(q+'FullTextSearch')
                    if field is None:
                        field=E.Element(q+'FullTextSearch')
                        props.insert(list(props).index(props.find(q+'ListPresentation')),field)
                    field.text='DontUse'
                    declaration.write_text(xml_namespaces.render(doc,text,bindings),encoding='utf-8')
                    verify_register_edit('DontUse',{register})

                    declaration=self.case.working/register_path
                    text=declaration.read_text(encoding='utf-8-sig')
                    doc,bindings=xml_namespaces.parse(text)
                    props=doc[0].find(q+'Properties')
                    props.remove(props.find(q+'FullTextSearch'))
                    declaration.write_text(xml_namespaces.render(doc,text,bindings),encoding='utf-8')
                    verify_register_edit('Use',{register})

    def test_frozen_role_rebinds_replaced_catalog_attribute(self):
        self.verify_rights_rebind_for_catalog_attribute()

    def test_frozen_rights_rebinds_replaced_catalog_attribute_without_role_declaration(self):
        self.verify_rights_rebind_for_catalog_attribute(hide_role=True)

    def test_frozen_rights_rebinds_field_used_only_in_restriction_without_role_declaration(self):
        self.verify_rights_rebind_for_catalog_attribute(hide_role=True, restriction=True)

    def verify_rights_rebind_for_catalog_attribute(self, *, hide_role=False, restriction=False):
        import base64,json,zlib
        from contextlib import nullcontext
        from xml.etree import ElementTree as E
        from crs_tools.changes import role_rights_native
        from crs_tools.formats import xml_namespaces

        catalog=self.case.ids['Catalog']
        self.materialize([catalog])
        definition=self.case.coverage['objects'][catalog]['definition']
        catalog_path=self.case.working/definition['path']
        fixture=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text(encoding='utf-8'))
        stage=json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))['stages']['before']
        q='{'+xml_namespaces.MD+'}'
        attribute=E.fromstring(stage['owner_xml']).find('.//'+q+'Attribute')
        previous=str(uuid.uuid4())
        attribute.set('uuid',previous)
        name='RebindField'
        attribute.find(q+'Properties/'+q+'Name').text=name
        raw=catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        children.insert(0,attribute)
        catalog_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        owner_reference='Catalog.'+definition['name']
        if restriction:
            role,rights=self.add_named_role_reference('FieldReader',owner_reference,'Read')
            policy=self.case.working/rights
            policy.write_bytes(policy.read_bytes().replace(b'</right>',
                (f'<restrictionByCondition><field>{name}</field><condition>FALSE</condition>'
                 '</restrictionByCondition></right>').encode()))
        else:
            role,rights=self.add_named_role_reference('FieldReader',owner_reference+'.Attribute.'+name,'View',False)
        if hide_role:
            declaration=self.case.working/(rights.removesuffix('/Ext/Rights.xml')+'.xml')
            declaration.write_bytes(declaration.read_bytes().replace(
                b'<Comment/>',b'<Comment>Keep native role comment</Comment>'))
        self.model.advance(*self.model.prepare())
        key=role+'.0'
        definition_path=self.case.coverage['objects'][role]['definition']['path']
        original_body=self.case.image[role]
        if hide_role:
            self.assertIn(b'Keep native role comment',original_body)
            with self.model.hide_from_export({role}):
                self.model.initialize_sparse_copy('hidden-role-owner')
            self.assertIsNone(self.case.coverage['objects'][role]['definition'])
            self.assertEqual(self.case.coverage['entries'][key]['outputs'],[rights])
            catalog_path=self.case.materialize('Catalog')
        links=role_rights_native.file_references(self.case.image[key])
        self.assertIn(previous,links)
        frozen_root=Path(self.case.basis['baseline_directory'])
        frozen={path:(frozen_root/path).read_bytes() for path,row in self.case.coverage['files'].items()
                if row['owner_ids']==[role]}
        for path in frozen:
            (self.case.working/path).unlink(missing_ok=True)
        replacement=str(uuid.uuid4())
        raw=catalog_path.read_bytes()
        self.assertIn(previous.encode(),raw)
        catalog_path.write_bytes(raw.replace(previous.encode(),replacement.encode()))
        selection=self.model.fixture.compile(True)
        proof={key:dict(owner_id=role,path=rights,role='rights',references={previous:replacement})}
        self.assertEqual(selection['resource_reference_retargets'],proof)
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(compiled['resource_reference_retargets'],proof)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(set(dto['changed_ids']),{catalog,role})
        self.assertEqual(set(role_rights_native.file_references(sent[role][2][key])),(set(links)-{previous})|{replacement})
        if hide_role:
            self.assertTrue(compiled['role_rights_context'][key]['opaque'])
            self.assertNotIn(role,compiled['changed_records'])
            self.assertEqual(sent[role][1],original_body)
        features=next(row['features'] for row in dto['verification'] if row['id']==catalog)
        self.assertIn(replacement,features)
        self.assertNotIn(previous,features)
        self.assertIn(rights+' [native references]',Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.verify_agent_content_packet(dto,compiled,{catalog,role},streams={(role,key)})
        with self.model.hide_from_export({role}) if hide_role else nullcontext():
            self.model.advance(dto,compiled)
        baseline=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(baseline/name).read_bytes() for name in frozen},frozen)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

        # The whole edited Rights.xml is the only working file of this role.
        changed_rights=frozen[rights].replace(b'<setForNewObjects>false</setForNewObjects>',
                                            b'<setForNewObjects>true</setForNewObjects>',1)
        self.assertNotEqual(changed_rights,frozen[rights])
        rights_file=self.case.working/rights
        rights_file.parent.mkdir(parents=True,exist_ok=True)
        rights_file.write_bytes(changed_rights)
        next_attribute=str(uuid.uuid4())
        catalog_path.write_bytes(catalog_path.read_bytes().replace(replacement.encode(),next_attribute.encode()))
        plan=self.model.fixture.compile(True)
        self.assertIn(role,plan['external_snapshot_ids'])
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(set(dto['changed_ids']),{catalog,role})
        self.assertEqual(set(role_rights_native.file_references(sent[role][2][key])),(set(links)-{previous})|{next_attribute})
        self.assertEqual(sent[role][1],original_body)
        with self.model.hide_from_export({role}) if hide_role else nullcontext():
            self.model.advance(dto,compiled)
        baseline=Path(self.case.basis['baseline_directory'])
        self.assertIn(b'<setForNewObjects>true</setForNewObjects>',(baseline/rights).read_bytes())
        if hide_role:
            rights_file.write_bytes(changed_rights.replace(b'<setForNewObjects>true</setForNewObjects>',
                                                          b'<setForNewObjects>false</setForNewObjects>'))
            dto,compiled=self.model.prepare()
            sent=self.model.verify_packet(dto,compiled)
            self.assertEqual(set(dto['changed_ids']),{role})
            self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(sent[role][1],original_body)
            self.assertEqual(role_rights_native.file_references(sent[role][2][key]),(set(links)-{previous})|{next_attribute})
            with self.model.hide_from_export({role}):
                self.model.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][role]['definition'])
        self.assertFalse((self.case.working/definition_path).exists())
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_frozen_form_rebinds_generated_type_of_replaced_tabular_section(self):
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.formats import xml_namespaces
        from test_partial_inline import tabular_section

        catalog=self.case.ids['Catalog']
        form=self.case.ids['CommonForm']
        self.materialize([catalog,form])
        definition=self.case.coverage['objects'][catalog]['definition']
        declaration=self.case.working/definition['path']
        raw=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        q='{'+xml_namespaces.MD+'}'
        xr='{'+xml_namespaces.READABLE+'}'
        section=tabular_section('Catalog',definition['name'])
        children=tree[0].find(q+'ChildObjects')
        children.append(section)
        declaration.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        generated=next(row for row in section.iter(xr+'GeneratedType') if row.get('category')=='TabularSection')
        old_type=generated.findtext(xr+'TypeId')
        layout_name=self.case.coverage['objects'][form]['definition']['path'][:-4]+'/Ext/Form.xml'
        layout=self.case.working/layout_name
        raw=layout.read_text(encoding='utf-8-sig')
        attributes=('<Attributes><Attribute name="Rows" id="1"><Type><v8:Type>cfg:'+generated.get('name')
                    +'</v8:Type></Type></Attribute></Attributes>')
        self.assertIn('<Attributes/>',raw)
        layout.write_text(raw.replace('<Attributes/>',attributes),encoding='utf-8')
        initial,compiled=self.model.prepare()
        self.assertEqual(set(initial['changed_ids']),{catalog,form})
        self.model.verify_packet(initial,compiled)
        self.model.advance(initial,compiled)

        key=form+'.0'
        self.assertEqual(metadata_type_references.type_ids(native_form_reader.bundle(self.case.image[key])),{old_type})
        baseline=Path(self.case.basis['baseline_directory'])
        frozen={path:(baseline/path).read_bytes() for path,row in self.case.coverage['files'].items()
                if row['owner_ids']==[form]}
        for path in frozen:
            (self.case.working/path).unlink(missing_ok=True)
        replacements={value:str(uuid.uuid4()) for node in section.iter()
                      for value in (node.get('uuid'),node.text if node.tag in (xr+'TypeId',xr+'ValueId') else None) if value}
        raw=declaration.read_bytes()
        for old,new in replacements.items():
            self.assertIn(old.encode(),raw)
            raw=raw.replace(old.encode(),new.encode())
        declaration.write_bytes(raw)
        new_type=replacements[old_type]
        selection=self.model.fixture.compile(True)
        proof={key:dict(owner_id=form,path=layout_name,types={old_type:new_type})}
        self.assertEqual(selection['form_type_retargets'],proof)
        dto,compiled=self.model.prepare()
        sent=self.model.verify_packet(dto,compiled)
        self.assertEqual(compiled['form_type_retargets'],proof)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(set(dto['changed_ids']),{catalog,form})
        self.assertEqual(metadata_type_references.type_ids(native_form_reader.bundle(sent[form][2][key])),{new_type})
        self.assertIn(layout_name+' [native types]',Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.model.advance(dto,compiled)
        baseline=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(baseline/name).read_bytes() for name in frozen},frozen)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_frozen_home_page_keeps_its_form_when_common_form_is_replaced(self):
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import partial_resource_files
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        form=self.case.ids['CommonForm']
        self.materialize([root,form])
        definition=self.case.coverage['objects'][form]['definition']
        path='Ext/HomePageWorkArea.xml'
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
        link=native_resource_references.home_page(self.case.image[key])
        self.assertIn(form,link)
        page=self.case.working/path
        saved=page.read_bytes()
        page.unlink()
        created,_=self.model.fixture.clone('CommonForm',definition['name'],register=False)
        dto,compiled=self.model.prepare()
        packet=self.model.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[created])
        self.assertEqual(dto['removed_ids'],[form])
        self.assertEqual(compiled['resource_reference_retargets'][key],
                         dict(owner_id=root,path=path,role='home-page',references={form:created}))
        self.assertEqual(native_resource_references.home_page(packet[root][2][key]),(link-{form})|{created})
        self.assertFalse(page.exists())
        self.model.advance(dto,compiled)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),saved)
        self.assertFalse(self.model.fixture.compile(True)['has_changes'])

        self.model.initialize_opaque_root('frozen-home-page-native-root',{root})
        work=self.case.working
        self.assertFalse((work/'Configuration.xml').exists())
        self.assertFalse((work/path).exists())
        saved=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
        final,_=self.model.fixture.clone('CommonForm',definition['name'],register=False)
        state,source=self.case.cache.load_state()
        template=root_registration_edits.template(self.case.coverage,source,state['platform'])
        collection=template['collections']['CommonForm']
        collection['after']=[final if oid==created else oid for oid in collection['before']]
        partial_baseline.json_file(work/root_registration_edits.PLAN_FILE,dict(schema=1,collections={'CommonForm':collection}))
        with self.model.hide_from_export({root}):
            remove_plan=work/partial_resource_files.ROOT_RESOURCE_PLAN
            version=self.case.coverage['entries'][key]['version']
            partial_baseline.json_file(remove_plan,dict(schema=1,remove={path:version}))
            try:
                deletion=self.model.fixture.compile(True)
                self.assertEqual(deletion['root_resource_removals'],[key])
                self.assertNotIn(key,deletion.get('resource_reference_retargets',{}))
                dto,compiled=self.model.prepare()
                self.assertIn(key,compiled['removed_records'])
                self.model.verify_packet(dto,compiled)
            finally:
                remove_plan.unlink()
            selection=self.model.fixture.compile(True)
            self.assertEqual(selection['opaque_root_retargets'][key],[created])
            self.assertIn(root,selection['external_snapshot_ids'])
            dto,compiled=self.model.prepare()
            packet=self.model.verify_packet(dto,compiled)
            self.assertEqual(native_resource_references.home_page(packet[root][2][key]),(link-{form})|{final})
            relation=native.metadata_relations(packet[root][0][0][14])
            self.assertNotIn(created,relation)
            self.assertEqual(relation[final],1)
            self.model.advance(dto,compiled)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),saved)
            self.assertFalse(self.model.fixture.compile(True)['has_changes'])

    def test_stationary_subsystem_keeps_its_content_when_catalog_uuid_changes(self):
        import json
        from crs_tools.build import partial_preparation

        top,middle,leaf=self.add_nested_subsystems()
        with self.model.hide_from_export({middle}):
            self.model.initialize_sparse_copy()
            self.materialize([leaf])
            path=self.case.coverage['objects'][leaf]['definition']['path']
            file=self.case.working/path
            raw=file.read_bytes()
            previous,_=self.model.fixture.clone('Catalog','ContentTarget')
            other=self.case.ids['Catalog']
            other_name=self.case.coverage['objects'][other]['definition']['name']
            content=('<Content><xr:Item xsi:type="xr:MDObjectRef">Catalog.ContentTarget</xr:Item>'
                     '<xr:Item xsi:type="xr:MDObjectRef">Catalog.'+other_name+'</xr:Item></Content>').encode()
            frozen=raw.replace(b'<Content/>',content)
            self.assertNotEqual(frozen,raw)
            file.write_bytes(frozen)
            self.model.advance(*self.model.prepare())
            ancestors={oid:self.case.image[oid] for oid in (top,middle)}

            for sparse,add_help in ((False,False),(True,False),(True,True)):
                with self.subTest(sparse=sparse,add_help=add_help):
                    if sparse:
                        file.unlink(missing_ok=True)
                        self.assertFalse(file.exists())
                    if sparse and not add_help:
                        root=self.model.fixture.root
                        saved=root.read_bytes()
                        without_registration=saved.replace(b'<Catalog>ContentTarget</Catalog>',b'')
                        self.assertNotEqual(saved,without_registration)
                        root.write_bytes(without_registration)
                        try:
                            with self.assertRaisesRegex(ValueError,'Final partial graph references deleted metadata: '+leaf):
                                self.model.prepare()
                        finally:root.write_bytes(saved)
                    if add_help:
                        self.materialize([top])
                        top_path=self.case.coverage['objects'][top]['definition']['path']
                        help_path=self.case.working/(top_path[:-4]+'/Ext/Help.xml')
                        help_path.parent.mkdir(parents=True,exist_ok=True)
                        help_path.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
                        page=help_path.with_suffix('')/'ru.html'
                        page.parent.mkdir()
                        page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>New resource</body></html>')
                    replacement,_=self.model.fixture.clone('Catalog','ContentTarget',register=False)
                    plan=self.model.fixture.compile(True)
                    proof={leaf:{previous:replacement}}
                    self.assertEqual(plan['stationary_content_retargets'],proof)
                    self.assertIn(leaf,plan['snapshot_ids'])
                    dto,compiled=self.model.prepare()
                    sent=self.model.verify_packet(dto,compiled)
                    self.assertEqual(compiled['stationary_content_retargets'],proof)
                    diff=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
                    self.assertIn(path+' [native references]',diff)
                    self.assertIn('-'+previous,diff)
                    self.assertIn('+'+replacement,diff)
                    self.assertEqual(dto['new_ids'],[replacement])
                    self.assertEqual(dto['removed_ids'],[previous])
                    self.assertIn(leaf,dto['changed_ids'])
                    relations=native.metadata_relations(sent[leaf][0][0][14])
                    self.assertNotIn(previous,relations)
                    self.assertEqual(relations[replacement],0)
                    self.assertEqual(relations[other],0)
                    self.assertEqual(relations[middle],1)
                    if add_help:
                        streams=compiled['resource_lifecycle']['new_streams']
                        self.assertEqual(streams[top+'.0']['path'],help_path.relative_to(self.case.working).as_posix())
                    if sparse and not add_help:
                        self.assertFalse(file.exists())
                        self.verify_agent_content_packet(dto,compiled,{leaf,previous})
                        review_file=Path(compiled['review_file'])
                        saved=review_file.read_bytes()
                        review=json.loads(saved)
                        review.pop('stationary_content_retargets')
                        partial_baseline.json_file(review_file,review)
                        try:
                            request=dict(self.model.request(compiled),review_sha256=repository_cache.digest(review_file.read_bytes()))
                            with self.assertRaisesRegex(ValueError,'Stored lifecycle review differs'):
                                partial_preparation.prepare(request)
                        finally:review_file.write_bytes(saved)
                    self.model.advance(dto,compiled)
                    self.assertEqual({oid:self.case.image[oid] for oid in ancestors},ancestors)
                    self.assertEqual(self.case.coverage['objects'][leaf]['definition']['path'],path)
                    self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),frozen)
                    self.assertFalse(self.model.fixture.compile(True)['has_changes'])
                    previous=replacement

    def test_rename_relocates_verified_declaration_below_an_opaque_intermediate_owner(self):
        from unittest import mock
        from crs_tools.formats import cf_records
        from crs_tools.build import partial_records

        top,middle,leaf=self.add_nested_subsystems()
        with self.model.hide_from_export({middle}):
            self.model.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][middle]['definition'])
            definition=self.case.coverage['objects'][leaf]['definition']
            path=definition['path']
            moved=path.replace('/CRSAPI_ParentSubsystem/','/RenamedMixedBranch/',1)
            original=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
            previous={oid:self.case.image[oid] for oid in (middle,leaf)}
            self.rename(top,'RenamedMixedBranch')
            target=self.case.working/moved
            carried=target.read_bytes()
            self.assertIn(b'<Picture/>',carried)
            target.write_bytes(carried.replace(b'<Picture/>',b'<Picture><xr:Ref>CommonPicture.Unrelated</xr:Ref></Picture>'))
            with self.assertRaisesRegex(ValueError,'Relocated declaration edit needs unchanged references outside Subsystem Content'):
                self.model.fixture.compile(True)
            target.write_bytes(carried)
            unrelated=target.with_name('WrongPath.xml')
            target.rename(unrelated)
            with self.assertRaisesRegex(ValueError,'Invalid path or name of a relocated declaration'):
                self.model.fixture.compile(True)
            unrelated.unlink()

            plan=self.model.fixture.compile(True)
            self.assertEqual(plan['carried_exports'],{moved:leaf})
            self.assertNotIn('branch_edits',plan)
            self.assertEqual(plan['relocated_objects'][leaf]['after']['path'],moved)
            self.assertEqual(set(plan['opaque_relocations']),{middle,leaf})
            self.assertIn(dict(name=leaf,path=moved,owner_id=leaf,option='preserve-declaration'),plan['routed_records'])

            edited=carried.replace(b'<Comment/>',b'<Comment>Edited during rename</Comment>')
            self.assertFalse(xml_compare.file_equal(moved,original,edited))
            target.write_bytes(edited)
            plan=self.model.fixture.compile(True)
            self.assertEqual(plan['branch_edits'],{leaf:moved})
            self.assertIn(dict(name=leaf,path=moved,owner_id=leaf,option='--metadata-xml'),plan['routed_records'])
            compile_records=partial_records.compile_records

            def alter_an_unselected_record(compiler,source,output,*args,**kwargs):
                compile_records(compiler,source,output,*args,**kwargs)
                image,_=cf_records.record_fingerprints(output)
                candidate=output.with_name('altered.cf')
                changed=previous[middle].replace(b'CRS nested subsystem edit',b'Unexpected compile side effect')
                self.assertNotEqual(changed,previous[middle])
                cf_records.replace_records(output,candidate,{middle:changed},expected_source=image)
                candidate.replace(output)

            with mock.patch.object(partial_records,'compile_records',alter_an_unselected_record):
                with self.assertRaisesRegex(ValueError,'Overlay changed records outside the relocated declarations'):
                    self.model.prepare()
            source=metadata_context.context_objects(self.case.data['context'])
            dto,compiled=self.model.prepare()
            self.assertIn(leaf,compiled['changed_records'])
            self.assertNotIn(middle,compiled['changed_records'])
            self.assertEqual(set(dto['review']['relocated_ids']),{top,middle,leaf})
            self.assertFalse(dto['new_ids'] or dto['removed_ids'])
            records=self.model.verify_packet(dto,compiled)
            for oid in previous:
                docs,body,streams=records[oid]
                self.assertIn('RenamedMixedBranch',native.val(docs[0][15]))
                self.assertEqual(native.metadata_relations(docs[0][14]),native.metadata_relations(source[oid][0][14]))
                self.assertFalse(streams)
                if oid==middle:self.assertEqual(body,previous[oid])
                else:self.assertIn(b'Edited during rename',body)
            self.model.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][middle]['definition'])
            self.assertEqual(self.case.coverage['objects'][leaf]['definition'],dict(definition,path=moved))
            self.assertEqual(self.case.coverage['entries'][leaf]['outputs'],[moved])
            self.assertNotIn(path,self.case.coverage['files'])
            self.assertTrue(xml_compare.file_equal(moved,(Path(self.case.basis['baseline_directory'])/moved).read_bytes(),edited))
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
            from crs_tools.build import partial_preparation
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

            from crs_tools.changes import root_registration_edits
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
        from crs_tools.changes import commit_artifacts
        from crs_tools.formats import cf_records
        from test_repository_cache import snapshot
        oid=self.case.ids['Catalog'];original=metadata_context.context_objects(self.case.data['context'])[oid]
        self.rename(oid,'RenamedCatalog');dto,compiled=self.model.prepare();sent=self.model.verify_packet(dto,compiled)
        docs,body,_=sent[oid];saved=fixtures.source_docs(docs);proof=next(row for row in dto['verification'] if row['id']==oid)
        image=cf_records.read_cf(Path(compiled['compiled_cf']));streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
        for index in (9,15):
            wrong=copy.deepcopy(saved);wrong[0][index]=copy.deepcopy(original[0][index])
            if native.val(wrong[0][index])==native.val(saved[0][index]):wrong[0][index]=native.atom('unexpected descriptor',True)
            with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,wrong,body,streams)),oid,proof)

    def test_late_edit_of_an_obsolete_path_is_not_deleted_by_rename_promotion(self):
        from crs_tools.changes import partial_refresh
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
