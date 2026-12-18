"""Verify addressed command declarations, custom groups, and module streams."""
import os
import unittest
from uuid import UUID, uuid4

import test_object_resources as fixtures
import test_partial_structure_preparation as partial_fixtures
from test_partial_structure_preparation import packet_objects
from test_repository_cache import snapshot
from test_settings_storage import set_property
from test_web_services import Q, register
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.formats import xml_namespaces


GROUP = 'AddressedNavigation'
COMMAND = 'AddressedNavigationCommand'
GROUP_REF = 'CommandGroup.' + GROUP
COMMAND_PATH = f'CommonCommands/{COMMAND}.xml'
MODULE_PATH = 'Ext/CommandModule.bsl'
PICTURE_NAME = 'ProofPicture'
SUBSYSTEM_NAME = 'ProofPictureSubsystem'
PICTURE_PATH = f'CommonPictures/{PICTURE_NAME}.xml'
SUBSYSTEM_PATH = f'Subsystems/{SUBSYSTEM_NAME}.xml'


def remove_registrations(path, *kinds):
    source = path.read_text(encoding='utf-8-sig')
    tree, scopes = xml_namespaces.parse(source)
    children = tree[0].find(Q + 'ChildObjects')
    for kind, name in kinds:
        children.remove(next(node for node in children.findall(Q + kind) if node.text == name))
    path.write_text(xml_namespaces.render(tree, source, scopes), encoding='utf-8')


def write_command(directory, group_ref, picture_xml='<Picture/>'):
    command = str(uuid4())
    definition = directory / COMMAND_PATH
    definition.parent.mkdir(exist_ok=True)
    declaration = (
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
        f'<CommonCommand uuid="{command}">'
        f'<Properties><Name>{COMMAND}</Name><Synonym/><Comment/><Group>{group_ref}</Group>'
        f'<Representation>Auto</Representation><ToolTip/>{picture_xml}<Shortcut/><IncludeHelpInContents>false</IncludeHelpInContents>'
        '<CommandParameterType/><ParameterUseMode>Single</ParameterUseMode><ModifiesData>false</ModifiesData>'
        '<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior></Properties>'
        '</CommonCommand></MetaDataObject>')
    definition.write_text(declaration, encoding='utf-8')
    module = definition.with_suffix('') / MODULE_PATH
    module.parent.mkdir(parents=True)
    module.write_bytes(
        b'// Test fixture for common command\n'
        b'Procedure CommandProcessing(CommandParameter, CommandExecutionParameters)\n'
        b'    Message("Before");\nEndProcedure\n')
    register(directory / 'Configuration.xml', 'CommonCommand', COMMAND)
    return command,definition,module


def write_picture_consumers(directory):
    configuration=directory/'Configuration.xml'
    picture=str(uuid4())
    definition=directory/PICTURE_PATH
    wrapper=definition.with_suffix('')/'Ext/Picture.xml'
    binary=wrapper.with_suffix('')/'Picture.png'
    binary.parent.mkdir(parents=True)
    definition.write_text(
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
        f'<CommonPicture uuid="{picture}"><Properties><Name>{PICTURE_NAME}</Name><Synonym/><Comment/>'
        '<AvailabilityForChoice>true</AvailabilityForChoice><AvailabilityForAppearance>true</AvailabilityForAppearance>'
        '</Properties></CommonPicture></MetaDataObject>',encoding='utf-8')
    wrapper.write_text(
        f'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
        '<Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent></Picture>'
        '</ExtPicture>',encoding='utf-8')
    binary.write_bytes(fixtures.ObjectResourceTests.png((255,0,0)))
    register(configuration,'CommonPicture',PICTURE_NAME)
    picture_xml=(f'<Picture><xr:Ref>CommonPicture.{PICTURE_NAME}</xr:Ref>'
                 '<xr:LoadTransparent>false</xr:LoadTransparent></Picture>')
    command,_,_=write_command(directory,'NavigationPanelOrdinary',picture_xml)
    subsystem=str(uuid4())
    subsystem_xml=directory/SUBSYSTEM_PATH
    subsystem_xml.parent.mkdir(exist_ok=True)
    subsystem_xml.write_text(
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
        f'<Subsystem uuid="{subsystem}"><Properties><Name>{SUBSYSTEM_NAME}</Name><Synonym/><Comment/>'
        '<IncludeHelpInContents>true</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
        f'<UseOneCommand>false</UseOneCommand><Explanation/>{picture_xml}<Content/>'
        '</Properties><ChildObjects/></Subsystem></MetaDataObject>',encoding='utf-8')
    register(configuration,'Subsystem',SUBSYSTEM_NAME)
    return picture,command,subsystem


def rename_picture(directory, final_name):
    definition=directory/PICTURE_PATH
    configuration=directory/'Configuration.xml'
    prior=f'>{PICTURE_NAME}<'.encode()
    final=f'>{final_name}<'.encode()
    for path in (definition,configuration):
        path.write_bytes(path.read_bytes().replace(prior,final,1))
    definition.with_suffix('').rename(definition.with_name(final_name))
    return definition.rename(definition.with_name(final_name+'.xml'))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CommonCommandPreparationTests(unittest.TestCase):
    def test_create_edit_and_delete_command_with_user_group(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        group, _ = fixture.add_object('CommandGroup', GROUP, [
            ('Representation', 'Auto'), ('ToolTip', None), ('Picture', None), ('Category', 'NavigationPanel')])
        root = life.oid
        command,definition,module=write_command(life.working,GROUP_REF)
        sent = packet_objects(created := life.prepare())
        key = command + '.2'
        self.assertEqual(set(sent), {root, group, command})
        self.assertEqual(set(sent[command][2]), {key})
        self.assertIn(group.encode(), sent[command][1])
        self.assertIn(group, native.metadata_relations(sent[command][0][0][14]))
        life.promote_locally(created)
        original_stream = life.model.image[key]
        original_command = life.model.image[command]

        fixture.source_resource(group, set())
        group_definition = life.working / f'CommandGroups/{GROUP}.xml'
        set_property(group_definition, 'Comment', 'Addressed group edit')
        self.assertEqual(set(packet_objects(edited_group := life.prepare())), {group})
        life.promote_locally(edited_group)
        self.assertEqual(life.model.image[command], original_command)
        self.assertEqual(life.model.image[key], original_stream)

        fixture.source_resource(command, set())
        definition = life.working / COMMAND_PATH
        self.assertIn(f'<Group>{GROUP_REF}</Group>'.encode(), definition.read_bytes())
        set_property(definition, 'Comment', 'Addressed command edit')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {command})
        self.assertEqual(sent[command][2], {})
        self.assertIn(group, native.metadata_relations(sent[command][0][0][14]))
        life.promote_locally(edited)
        self.assertEqual(life.model.image[key], original_stream)

        fixture.source_resource(command, {key})
        module = (life.working / COMMAND_PATH).with_suffix('') / MODULE_PATH
        bsl = module.read_text(encoding='utf-8-sig').replace('"Before"', '"After"')
        docs = life.case.objects[command]
        row = docs[0]
        versions = [UUID(native.val(row[index])).bytes_le + bytes(4) for index in (7, 8)]
        source = packet_builder.description(row, *versions)
        source.update(version_number=int(native.val(row[5])), self_version_number=int(native.val(row[6])))
        body = life.model.image[command]
        stored = snapshot(command, docs, body, {key: original_stream})
        changed_module = module_commit.prepare(dict(object_id=command, platform=life.request['platform'],
            repository=life.case.sources['repository'], repository_version=life.case.sources['repository_version'],
            snapshot=stored, source=source, module_path=MODULE_PATH, module_text=bsl,
            compiler=dict(backend='ibcmd', executable=life.request['executable'])))
        sent = packet_objects(changed_module)
        self.assertEqual(set(sent), {command})
        self.assertEqual(sent[command][1], body)
        self.assertEqual(set(sent[command][2]), {key})
        self.assertNotEqual(sent[command][2][key], original_stream)
        life.promote_locally(changed_module)

        fixture.source_resource(command, {key})
        definition = life.working / COMMAND_PATH
        current_declaration = definition.read_bytes()
        self.assertIn(b'"After"', definition.with_suffix('').joinpath(MODULE_PATH).read_bytes())
        configuration = life.root_source()
        remove_registrations(configuration, ('CommandGroup', GROUP))
        with self.assertRaisesRegex(ValueError, 'graph references deleted metadata'):
            life.prepare()

        definition.parent.mkdir(exist_ok=True)
        definition.write_bytes(current_declaration)
        set_property(definition, 'Group', 'NavigationPanelOrdinary')
        sent = packet_objects(deleted_group := life.prepare())
        self.assertEqual(deleted_group['removed_ids'], [group])
        self.assertEqual(set(sent), {root, command})
        self.assertNotIn(group, native.metadata_relations(sent[command][0][0][14]))
        self.assertFalse(sent[command][2])
        life.promote_locally(deleted_group)

        configuration = life.root_source()
        remove_registrations(configuration, ('CommonCommand', COMMAND))
        sent = packet_objects(deleted_command := life.prepare())
        self.assertEqual(deleted_command['removed_ids'], [command])
        self.assertEqual(set(sent), {root})
        life.promote_locally(deleted_command)
        self.assertNotIn(key, life.model.image)

    def test_partial_and_addressed_packets_rebind_an_unchanged_common_picture_reference(self):
        from crs_tools.changes import native_picture
        from crs_tools.changes import partial_structure

        model=partial_fixtures.PartialStoredPreparationTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        directory=case.working
        configuration=directory/'Configuration.xml'
        root=case.ids['Configuration']
        picture,command,subsystem=write_picture_consumers(directory)
        definition=directory/PICTURE_PATH
        wrapper=definition.with_suffix('')/'Ext/Picture.xml'
        binary=wrapper.with_suffix('')/'Picture.png'
        command_xml=directory/COMMAND_PATH
        module=command_xml.with_suffix('')/MODULE_PATH
        subsystem_xml=directory/SUBSYSTEM_PATH
        model.advance(*model.prepare())
        declaration=command_xml.read_bytes()
        for path in (command_xml,module,subsystem_xml):
            path.unlink()

        with self.subTest(operation='deletion'):
            original=configuration.read_bytes()
            remove_registrations(configuration,('CommonPicture',PICTURE_NAME))
            with self.assertRaisesRegex(ValueError,'references deleted metadata'):
                model.prepare_addressed(root,[configuration],set())
            configuration.write_bytes(original)

        replacement=str(uuid4())
        definition.write_bytes(definition.read_bytes().replace(picture.encode(),replacement.encode(),1))
        addressed=model.prepare_addressed(root,[configuration,definition,wrapper,binary],set())
        partial,compiled=model.prepare()
        for packet in (addressed,partial):
            self.assertEqual(packet['new_ids'],[replacement])
            self.assertEqual(packet['removed_ids'],[picture])
            sent=packet_objects(packet)
            self.assertEqual(set(sent),{root,replacement,command,subsystem})
            for oid in (command,subsystem):
                docs,body,streams=sent[oid]
                self.assertEqual(body,case.image[oid].replace(picture.encode(),replacement.encode(),1))
                self.assertFalse(streams)
                self.assertEqual(native.metadata_relations(docs[0][14]),{root:1,replacement:0})
            key=command+'.2'
            version=UUID(case.coverage['entries'][key]['version']).bytes_le.hex()+'00000000'
            self.assertIn(dict(object_id=command,name=key,action=0,version=version),packet['externals'])
        model.verify_packet(partial,compiled)

        kind='CommonCommand'
        body=case.image[command]
        wrong=declaration.replace(f'CommonPicture.{PICTURE_NAME}'.encode(),b'StdPicture.Refresh')
        refs,_=partial_structure.stationary_xml_references(wrong,set(),set(),
            {picture:(replacement,'CommonPicture.'+PICTURE_NAME)},{},picture=picture,kind=kind)
        self.assertFalse(refs)
        damaged=native.Parser(packet_objects(partial)[command][1].decode('utf-8-sig')).documents()
        native_picture.declaration_field(damaged,kind)[6]=native.atom(1)
        with self.assertRaisesRegex(ValueError,'did not preserve its rebound picture'):
            partial_structure.verify_stationary_content({command:{picture:replacement}},{command:body},
                {command:native.text_bytes(damaged)},case.coverage['objects'],{COMMAND_PATH:declaration})

    def test_picture_rename_leaves_unchanged_consumers_out_of_all_packets(self):
        from test_configuration_commit import CompleteStandaloneTests

        final_name=PICTURE_NAME+'Renamed'
        cfg=CompleteStandaloneTests()
        cfg.setUp()
        self.addCleanup(cfg.doCleanups)
        picture,command,subsystem=write_picture_consumers(cfg.working)
        cfg.prepare_and_advance()
        old_bodies={oid:cfg.image[oid] for oid in (command,subsystem)}
        previous_versions={oid:cfg.state['objects'][oid]['local'] for oid in old_bodies}
        rename_picture(cfg.working,final_name)
        dto,sent=cfg.prepare_and_advance()
        self.assertEqual(set(sent),{picture})
        self.assertEqual(dto['changed_ids'],[picture])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        for oid in old_bodies:
            self.assertEqual(cfg.image[oid],old_bodies[oid])
            self.assertEqual(cfg.state['objects'][oid]['local'],previous_versions[oid])

        partial=partial_fixtures.PartialStoredPreparationTests()
        partial.setUp()
        self.addCleanup(partial.doCleanups)
        case=partial.case
        directory=case.working
        picture,command,subsystem=write_picture_consumers(directory)
        partial.advance(*partial.prepare())
        path=rename_picture(directory,final_name)
        resources=[item for item in path.with_suffix('').rglob('*') if item.is_file()]
        paths=[directory/name for name in ('Configuration.xml',COMMAND_PATH,SUBSYSTEM_PATH)]
        files=[*paths,path,*resources]
        prepared,_=partial.prepare()
        addressed=partial.prepare_addressed(case.ids['Configuration'],files,set())
        minimal=partial.prepare_addressed(case.ids['Configuration'],[paths[0],path,*resources],set())
        for packet in (prepared,addressed,minimal):
            self.assertEqual(set(packet_objects(packet)),{picture})
            self.assertFalse(packet['new_ids'] or packet['removed_ids'])
            outside={command,subsystem}
            self.assertTrue(outside.isdisjoint(packet['changed_ids']))
        self.assertEqual(set(addressed['review']['projected_reference_files']),{COMMAND_PATH,SUBSYSTEM_PATH})

        command_xml=directory/COMMAND_PATH
        set_property(command_xml,'Comment','Keep current picture')
        dto,compiled=partial.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{picture,command})
        self.assertIn(COMMAND_PATH,compiled['projected_reference_files'])
        self.assertIn(picture,native.metadata_relations(sent[command][0][0][14]))
        self.assertFalse(sent[command][2])

        xml=command_xml.read_bytes().replace(f'CommonPicture.{PICTURE_NAME}'.encode(),b'StdPicture.Print')
        command_xml.write_bytes(xml)
        dto,_=partial.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{picture,command})
        docs,_,streams=sent[command]
        self.assertNotIn(picture,native.metadata_relations(docs[0][14]))
        self.assertFalse(streams)
