"""Verify typed command interface links when several stored names change together."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_configuration_commit as complete
import test_partial_rename as partial
import test_partial_structure_compilation as fixtures
from test_partial_structure_preparation import packet_objects
from test_web_services import Q, register
from test_ws_reference import write
from crs_tools.changes import command_name_projection
from crs_tools.metadata import native_resource_references
from crs_tools.cache import repository_cache
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


PAGE = 'Ext/MainSectionCommandInterface.xml'
CATALOG = 'SelectorCatalog'
ROLE = 'SelectorVisibilityRole'
GROUP = 'SelectorNavigationGroup'
COMMAND = 'SelectorCommonCommand'
SECTION = 'SelectorSection'
LEAF = 'SelectorNestedSection'
RENAMED = {kind: 'Renamed'+kind for kind in ('Catalog','Role','CommandGroup','CommonCommand','Subsystem')}


def declaration(working, kind, name, path, properties='', children=''):
    oid = str(uuid4())
    write(working, path,
          (f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21"><{kind} uuid="{oid}">'
           f'<Properties><Name>{name}</Name><Synonym/><Comment/>{properties}</Properties>'
           f'{children}</{kind}></MetaDataObject>').encode())
    return oid


def seed(working, basis, coverage, *, with_interface=True):
    helper = fixtures.PartialStoredCompilationTests()
    helper.root = working/'Configuration.xml'
    helper.case = SimpleNamespace(working=working, basis=basis, coverage=coverage)
    catalog, catalog_path = helper.clone('Catalog', CATALOG)
    rows = {
        'Role': (ROLE, 'Roles', ''),
        'CommandGroup': (GROUP, 'CommandGroups',
                         '<Representation>Auto</Representation><ToolTip/><Picture/><Category>NavigationPanel</Category>'),
        'CommonCommand': (COMMAND, 'CommonCommands',
                          '<Group>FormCommandBarImportant</Group><Representation>Auto</Representation>'
                          '<ToolTip/><Picture/><Shortcut/><IncludeHelpInContents>false</IncludeHelpInContents>'
                          '<CommandParameterType/><ParameterUseMode>Single</ParameterUseMode><ModifiesData>false</ModifiesData>'
                          '<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior>'),
    }
    sources = {'Catalog': (catalog, CATALOG, catalog_path)}
    for kind, (name, folder, props) in rows.items():
        path = working/folder/(name+'.xml')
        oid = declaration(working, kind, name, path, props)
        register(helper.root, kind, name)
        sources[kind] = oid, name, path
    if not with_interface:
        return sources,None,None
    props = ('<IncludeHelpInContents>false</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
             '<UseOneCommand>false</UseOneCommand><Explanation/><Picture/><Content/>')
    path = working/f'Subsystems/{SECTION}.xml'
    section = declaration(working, 'Subsystem', SECTION, path, props,
                          f'<ChildObjects><Subsystem>{LEAF}</Subsystem></ChildObjects>')
    register(helper.root, 'Subsystem', SECTION)
    sources['Subsystem'] = section, SECTION, path
    leaf = declaration(working, 'Subsystem', LEAF, working/f'Subsystems/{SECTION}/Subsystems/{LEAF}.xml', props)
    raw = (f'<CommandInterface xmlns="{xml_metadata_references.EXTERNAL}"'
           f' xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
           '<CommandsVisibility>'
           f'<Command name="CommonCommand.{COMMAND}"><Visibility><xr:Common>true</xr:Common>'
           f'<xr:Value name="Role.{ROLE}">false</xr:Value></Visibility></Command>'
           f'<Command name="Catalog.{CATALOG}.StandardCommand.Create"><Visibility><xr:Common>false</xr:Common>'
           '</Visibility></Command></CommandsVisibility>'
           f'<CommandsPlacement><Command name="Catalog.{CATALOG}.StandardCommand.OpenList">'
           f'<CommandGroup>CommandGroup.{GROUP}</CommandGroup><Placement>Manual</Placement></Command></CommandsPlacement>'
           f'<SubsystemsOrder><Subsystem>Subsystem.{SECTION}.Subsystem.{LEAF}</Subsystem></SubsystemsOrder>'
           f'<GroupsOrder><Group>CommandGroup.{GROUP}</Group></GroupsOrder></CommandInterface>').encode()
    write(working, PAGE, raw)
    return sources, leaf, raw


def move_sources(working, sources, replacements=RENAMED):
    config = working/'Configuration.xml'
    source = config.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(source)
    moved = []
    for kind, (_, name, path) in sources.items():
        replacement = replacements[kind]
        registration = next(row for row in root[0].findall(Q+'ChildObjects/'+Q+kind) if row.text == name)
        registration.text = replacement
        edited = path.with_name(replacement+'.xml')
        edited.write_bytes(path.read_bytes().replace(name.encode(), replacement.encode()))
        path.unlink()
        if path.with_suffix('').is_dir():
            path.with_suffix('').rename(edited.with_suffix(''))
        moved.append(edited)
    config.write_text(xml_namespaces.render(root, source, scopes), encoding='utf-8')
    return moved


def change_visibility(raw):
    return raw.replace(b'<xr:Common>true', b'<xr:Common>false', 1)


class StoredSelectorProofTests(unittest.TestCase):
    def test_standard_command_cannot_borrow_a_different_native_action(self):
        oid = str(uuid4())
        old, new = 'Catalog.'+CATALOG, 'Catalog.'+RENAMED['Catalog']
        names = SimpleNamespace(renamed={old: new}, change=lambda name, ids: new if name == old and oid in ids else None)
        raw = (f'<CommandInterface xmlns="{xml_metadata_references.EXTERNAL}" version="2.21">'
               f'<CommandsPlacement><Command name="{old}.StandardCommand.Create"/>'
               '</CommandsPlacement></CommandInterface>').encode()
        with patch.object(native_resource_references, 'command_interface_slots', return_value=({}, {(0, oid)})):
            self.assertEqual(command_name_projection.project_file(names, raw, raw, PAGE, PAGE, lambda: b''), (raw, raw))
        with patch.object(native_resource_references, 'command_interface_slots', return_value=({}, {(1, oid)})):
            _, effective = command_name_projection.project_file(names, raw, raw, PAGE, PAGE, lambda: b'')
            self.assertIn(f'{new}.StandardCommand.Create'.encode(), effective)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class StoredInterfaceSelectorRenameTests(unittest.TestCase):
    def assert_paths(self, raw, *, action='OpenList'):
        selected, _ = xml_metadata_references.read(raw.decode('utf-8-sig'))
        expected = {
            f'CommonCommand.{RENAMED["CommonCommand"]}', f'Role.{RENAMED["Role"]}',
            f'CommandGroup.{RENAMED["CommandGroup"]}', f'Subsystem.{RENAMED["Subsystem"]}.Subsystem.{LEAF}',
            f'Catalog.{RENAMED["Catalog"]}.StandardCommand.Create',
            f'Catalog.{RENAMED["Catalog"]}.StandardCommand.{action}',
        }
        self.assertEqual(selected, {(value, 'MDObjectRef') for value in expected})

    def assert_native(self, raw, sources, leaf, *, actions=(0, 1)):
        links, commands = native_resource_references.command_interface_slots(raw)
        self.assertEqual(links, {'Role': {sources['Role'][0]}, 'CommandGroup': {sources['CommandGroup'][0]},
                                 'Subsystem': {leaf}})
        self.assertEqual(commands, {(0,sources['CommonCommand'][0]),
                                    *((action,sources['Catalog'][0]) for action in actions)})

    def complete_rename(self, *, change_interface):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        sources, leaf, original = seed(model.working, model.basis, model.fixture.case.coverage)
        model.prepare_and_advance(direct_cache=True)
        stream, = (key for key in model.state['objects'][model.root]['externals'] if key.endswith('.9'))
        prior = model.image[stream]
        prior_leaf = model.image[leaf]
        version = repository_cache.versions(model.image['versions'])[stream]
        self.assert_native(prior, sources, leaf)
        move_sources(model.working, sources)
        if change_interface:
            (model.working/PAGE).write_bytes(change_visibility(original))

        dto, outgoing = model.prepare_and_advance(direct_cache=True)
        changed_owners = {oid for oid, _, _ in sources.values()}
        self.assertEqual(set(outgoing), changed_owners | {leaf} | ({model.root} if change_interface else set()))
        self.assertEqual(outgoing[leaf][1], prior_leaf)
        self.assertEqual(dto['projected_reference_files'], [PAGE])
        self.assert_native(model.image[stream], sources, leaf)
        if change_interface:
            self.assertNotEqual(model.image[stream], prior)
        else:
            self.assertEqual(model.image[stream], prior)
            self.assertEqual(repository_cache.versions(model.image['versions'])[stream], version)
        self.assert_paths((model.working/PAGE).read_bytes())
        self.assert_paths((Path(model.basis['baseline_directory'])/PAGE).read_bytes())

    def test_complete_reuses_the_interface_for_retained_links(self):
        self.complete_rename(change_interface=False)

    def test_complete_keeps_a_visibility_edit_with_renames(self):
        self.complete_rename(change_interface=True)

    def test_partial_and_addressed_keep_a_visibility_edit_and_an_explicit_action(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        sources, leaf, original = seed(case.working, case.basis, case.coverage)
        model.model.advance(*model.model.prepare())
        root = case.ids['Configuration']
        stream, = (key for key, entry in case.coverage['entries'].items() if entry['outputs'] == [PAGE])
        ids = {oid for oid, _, _ in sources.values()}
        model.materialize(sorted(ids|{root, leaf}))
        moved = [model.rename(oid, RENAMED[kind], materialize=False)[1]
                 for kind, (oid, _, _) in sources.items()]
        ui = case.working/PAGE
        submitted = change_visibility(original).replace(b'.StandardCommand.OpenList', b'.StandardCommand.Create')
        ui.write_bytes(submitted)
        child = case.working/f'Subsystems/{RENAMED["Subsystem"]}/Subsystems/{LEAF}.xml'
        selected = [case.working/'Configuration.xml', ui, child, *moved]

        addressed = model.model.prepare_addressed(root, selected, set())
        sent = packet_objects(addressed)
        self.assertEqual(set(sent), ids|{root, leaf})
        self.assert_native(sent[root][2][stream], sources, leaf, actions=(1,))
        self.assert_paths(addressed['target_files'][PAGE], action='Create')
        self.assertEqual(ui.read_bytes(), submitted)

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assertEqual(set(compiled['projected_reference_files']), {PAGE})
        self.assert_native(sent[root][2][stream], sources, leaf, actions=(1,))
        model.model.advance(dto, compiled)
        self.assert_paths(ui.read_bytes(), action='Create')
