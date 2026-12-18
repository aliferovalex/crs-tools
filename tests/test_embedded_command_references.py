"""Verify whole rights and interface XML after an embedded command is renamed."""
import os
from pathlib import Path
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

import test_configuration_commit as complete
import test_partial_rename as partial
from test_partial_structure_preparation import packet_objects
from test_web_services import Q, register
from test_ws_reference import write
from crs_tools.exports import configuration_export
from crs_tools.formats import cf_records
from crs_tools.metadata import native_resource_references
from crs_tools.cache import repository_cache
from crs_tools.changes import role_rights_native
from crs_tools.formats import xml_namespaces


ROLE = 'ViewEmbeddedAction'
RIGHTS = f'Roles/{ROLE}/Ext/Rights.xml'
ROOT_INTERFACE = 'Ext/MainSectionCommandInterface.xml'
RENAMED = 'RenamedEmbeddedAction'
INTERFACE_NS = '{http://v8.1c.ru/8.3/xcf/extrnprops}'
READABLE_NS = '{'+xml_namespaces.READABLE+'}'


def command_names(declaration):
    root, _ = xml_namespaces.parse(declaration.read_text(encoding='utf-8-sig'))
    return {entry.findtext(Q+'Properties/'+Q+'Name'): entry.get('uuid')
            for entry in root[0].findall(Q+'ChildObjects/'+Q+'Command')}


def rendered_visibility(raw, selector):
    root = E.fromstring(raw)
    rows = root.findall(INTERFACE_NS+'CommandsVisibility/'+INTERFACE_NS+'Command')
    return next(row.findtext(INTERFACE_NS+'Visibility/'+READABLE_NS+'Common')
                for row in rows if row.get('name') == selector)


def write_role(working, selector):
    role = str(uuid4())
    register(working/'Configuration.xml', 'Role', ROLE)
    write(working, f'Roles/{ROLE}.xml',
          (f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21"><Role uuid="{role}">'
           f'<Properties><Name>{ROLE}</Name><Synonym/><Comment/></Properties></Role></MetaDataObject>').encode())
    write(working, RIGHTS,
          ('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
           ' xsi:type="Rights" version="2.21"><setForNewObjects>false</setForNewObjects>'
           '<setForAttributesByDefault>true</setForAttributesByDefault><independentRightsOfChildObjects>false'
           f'</independentRightsOfChildObjects><object><name>{selector}</name>'
           '<right><name>View</name><value>false</value></right></object></Rights>').encode())
    return role


def rename_command(declaration, name, target=RENAMED):
    original = declaration.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(original)
    commands = root[0].findall(Q+'ChildObjects/'+Q+'Command/'+Q+'Properties/'+Q+'Name')
    next(entry for entry in commands if entry.text == name).text = target
    declaration.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')
    directory = declaration.with_suffix('')/'Commands'/name
    if directory.is_dir():
        return directory.rename(directory.with_name(target))/'Ext/CommandModule.bsl'
    return None


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class EmbeddedCommandReferenceTests(unittest.TestCase):
    def test_complete_preserves_or_updates_companions_after_rename(self):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        name, command = min(command_names(model.catalog_path).items())
        catalog = configuration_export.inventory(model.working)[2][model.catalog]['name']
        selector = f'Catalog.{catalog}.Command.{name}'
        role = write_role(model.working, selector)
        write(model.working, ROOT_INTERFACE,
              ('<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"'
               f' xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
               f'<CommandsVisibility><Command name="{selector}"><Visibility><xr:Common>true</xr:Common>'
               '</Visibility></Command></CommandsVisibility></CommandInterface>').encode())
        model.prepare_and_advance(direct_cache=True)
        main_section, = (key for key in model.state['objects'][model.root]['externals'] if key.endswith('.9'))
        kept = {key: model.image[key] for key in (main_section, role+'.0', command+'.2', 'versions')}
        rename_command(model.catalog_path, name)
        dto, outgoing = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(outgoing), {model.catalog})
        self.assertEqual(set(dto['projected_reference_files']), {RIGHTS, ROOT_INTERFACE})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        old_versions = repository_cache.versions(kept.pop('versions'))
        new_versions = repository_cache.versions(model.image['versions'])
        for key, raw in kept.items():
            self.assertEqual(model.image[key], raw)
            self.assertEqual(new_versions[key], old_versions[key])
        target = f'Catalog.{catalog}.Command.{RENAMED}'.encode()
        for directory in (model.working, Path(model.basis['baseline_directory'])):
            self.assertIn(target, (directory/RIGHTS).read_bytes())
            self.assertIn(target, (directory/ROOT_INTERFACE).read_bytes())

        final = 'FinalEmbeddedAction'
        rename_command(model.catalog_path, RENAMED, final)
        rights, ui = model.working/RIGHTS, model.working/ROOT_INTERFACE
        rights.write_bytes(rights.read_bytes().replace(b'<setForNewObjects>false', b'<setForNewObjects>true'))
        source = ui.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(source)
        node = root.find(INTERFACE_NS+'CommandsVisibility/'+INTERFACE_NS+'Command')
        node.find(INTERFACE_NS+'Visibility/'+READABLE_NS+'Common').text = 'false'
        ui.write_text(xml_namespaces.render(root, source, scopes), encoding='utf-8')
        dto, outgoing = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(outgoing), {model.catalog, role, model.root})
        self.assertEqual(set(dto['projected_reference_files']), {RIGHTS, ROOT_INTERFACE})
        self.assertEqual(role_rights_native.file_references(outgoing[role][2][role+'.0']), {command})
        self.assertEqual(native_resource_references.command_interface_slots(outgoing[model.root][2][main_section])[1],
                         {(0, command)})
        self.assertEqual(rendered_visibility(ui.read_bytes(), f'Catalog.{catalog}.Command.{final}'), 'false')
        self.assertEqual(model.image[command+'.2'], kept[command+'.2'])

    def test_partial_and_addressed_keep_independent_rights_and_interface_edits(self):
        self.scoped_edits(owned_interface=True)

    def test_partial_and_addressed_update_the_main_section_interface(self):
        self.scoped_edits(owned_interface=False)

    def test_partial_projects_the_interface_at_its_renamed_subsystem_path(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        catalog, commands, definition, subsystem, _, _ = model.seed_inline_command_interface(owned_interface=True)
        root = case.ids['Configuration']
        model.materialize([root, case.ids['Catalog'], subsystem])
        name = min(commands)
        rename_command(definition, name)
        _, moved = model.rename(subsystem, 'RenamedInlineSection', materialize=False)
        interface = moved.with_suffix('')/'Ext/CommandInterface.xml'
        interface.write_bytes(interface.read_bytes().replace(b'<xr:Common>true', b'<xr:Common>false', 1))
        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertIn(subsystem+'.1', packet[subsystem][2])
        relative = interface.relative_to(case.working).as_posix()
        self.assertIn(relative, compiled['projected_reference_files'])
        model.model.advance(dto, compiled)
        self.assertEqual(rendered_visibility(interface.read_bytes(), f'Catalog.{catalog}.Command.{RENAMED}'), 'false')

    def scoped_edits(self, *, owned_interface):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        root = case.ids['Configuration']
        owner = case.ids['Catalog']
        catalog, commands, definition, interface_owner, _, interface = model.seed_inline_command_interface(
            owned_interface=owned_interface)
        name, other = sorted(commands)
        command = commands[name]
        old = f'Catalog.{catalog}.Command.{name}'
        new = f'Catalog.{catalog}.Command.{RENAMED}'
        role = write_role(case.working, old)
        model.model.advance(*model.model.prepare())
        interface_key, = (key for key, entry in case.coverage['entries'].items() if entry['outputs'] == [interface])
        self.assertEqual(role_rights_native.file_references(case.image[role+'.0']), {command})
        original_stream = case.image[command+'.2']
        model.materialize(sorted({root, owner, interface_owner, role}))
        renamed_module = rename_command(definition, name)
        rights, ui = case.working/RIGHTS, case.working/interface
        originals = {
            rights: rights.read_bytes().replace(b'<setForNewObjects>false', b'<setForNewObjects>true'),
            ui: ui.read_bytes().replace(b'<xr:Common>true', b'<xr:Common>false', 1),
        }
        for path, raw in originals.items():
            path.write_bytes(raw)
        selected = [case.working/'Configuration.xml', definition, rights, ui, renamed_module]

        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        self.assertEqual(set(packet), {owner, interface_owner, role})
        self.assertEqual(role_rights_native.file_references(packet[role][2][role+'.0']), {command})
        self.assertEqual(native_resource_references.command_interface_slots(packet[interface_owner][2][interface_key])[1],
                         {(0, oid) for oid in commands.values()})
        self.assertFalse(packet[owner][2])
        for path in (RIGHTS, interface):
            self.assertIn(new.encode(), addressed['target_files'][path])
        self.assertEqual(rendered_visibility(addressed['target_files'][interface], new), 'false')
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

        rights.write_bytes(originals[rights].replace(old.encode(), f'Catalog.{catalog}.Command.{other}'.encode()))
        addressed = model.model.prepare_addressed(root, selected, set())
        packet = packet_objects(addressed)
        self.assertEqual(role_rights_native.file_references(packet[role][2][role+'.0']), {commands[other]})
        rights.write_bytes(originals[rights])

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertEqual(set(packet), {owner, interface_owner, role})
        self.assertEqual(set(compiled['projected_reference_files']), {RIGHTS, interface})
        self.assertEqual(role_rights_native.file_references(packet[role][2][role+'.0']), {command})
        self.assertEqual(cf_records.read_records(compiled['compiled_cf'], {command+'.2'})[command+'.2'], original_stream)
        model.model.advance(dto, compiled)
        self.assertIn(new.encode(), rights.read_bytes())
        self.assertIn(new.encode(), ui.read_bytes())
        self.assertEqual(rendered_visibility(ui.read_bytes(), new), 'false')
