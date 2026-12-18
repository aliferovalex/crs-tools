"""Verify Subsystem Content and home page paths during a shared rename."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as E

import test_configuration_commit as complete
import test_partial_rename as partial
from test_partial_structure_preparation import packet_objects
from test_stored_interface_selector_renames import declaration, move_sources
from test_web_services import Q, register
from crs_tools.exports import configuration_export
from crs_tools.metadata import native_object_reader
from crs_tools.metadata.native_resource_references import home_page_rows
from crs_tools.changes import partial_home_page
from crs_tools.changes.partial_home_page import PATH as PAGE, Q as PAGE_NS, XR
from crs_tools.changes.partial_subsystem_content import CONTENT, ITEM
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces


ROLE = 'HomePageScopeRole'
SECTION = 'NavigationScope'
LEAF = 'NestedScope'
RENAMED = {'Catalog': 'RenamedScopeCatalog', 'CommonForm': 'RenamedScopeHome', 'Role': 'RenamedScopeRole'}
SUBSYSTEM = f'Subsystems/{SECTION}/Subsystems/{LEAF}.xml'


def seed(working, sources, document):
    root = working/'Configuration.xml'
    role_path = working/f'Roles/{ROLE}.xml'
    role = declaration(working, 'Role', ROLE, role_path)
    register(root, 'Role', ROLE)
    sources['Role'] = role, ROLE, role_path
    settings = ('<IncludeHelpInContents>false</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
                '<UseOneCommand>false</UseOneCommand><Explanation/><Picture/>')
    declaration(working, 'Subsystem', SECTION, f'Subsystems/{SECTION}.xml', settings+'<Content/>',
                f'<ChildObjects><Subsystem>{LEAF}</Subsystem></ChildObjects>')
    register(root, 'Subsystem', SECTION)
    content = (f'<Content xmlns:xr="{xml_namespaces.READABLE}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
               f'<xr:Item xsi:type="xr:MDObjectRef">Catalog.{sources["Catalog"][1]}</xr:Item>'
               f'<xr:Item xsi:type="xr:MDObjectRef">Document.{document}</xr:Item></Content>')
    leaf = declaration(working, 'Subsystem', LEAF, SUBSYSTEM, settings+content)
    page = working/PAGE
    original = page.read_text(encoding='utf-8-sig')
    tree, scopes = xml_namespaces.parse(original)
    visibility = tree.find(PAGE_NS+'Column/'+PAGE_NS+'Item/'+PAGE_NS+'Visibility')
    E.SubElement(visibility, XR+'Value', name='Role.'+ROLE).text = 'false'
    page.write_text(xml_namespaces.render(tree, original, scopes), encoding='utf-8')
    return role, leaf


def read_content(raw):
    return [node.text for node in E.fromstring(raw)[0].findall(CONTENT+'/'+ITEM)]


def read_page(raw):
    item = E.fromstring(raw).find(PAGE_NS+'Column/'+PAGE_NS+'Item')
    roles = item.findall(PAGE_NS+'Visibility/'+XR+'Value')
    return (item.findtext(PAGE_NS+'Form'), item.findtext(PAGE_NS+'Height'),
            {node.get('name'): node.text for node in roles})


class HomePageProofTests(unittest.TestCase):
    def test_role_in_another_native_row_cannot_verify_the_selector(self):
        first, second, role = ('11111111-1111-4111-8111-111111111111',
                               '22222222-2222-4222-8222-222222222222',
                               '33333333-3333-4333-8333-333333333333')
        name, final = 'Role.OldVisibility', 'Role.NewVisibility'
        ids = {'CommonForm.First': first, 'CommonForm.Second': second, name: role}
        names = SimpleNamespace(renamed={name: final}, old={label: (oid,oid,()) for label,oid in ids.items()},
                                occupied={},
                                change=lambda label, available: final if label == name and role in available else None)
        raw = (f'<HomePageWorkArea xmlns="{PAGE_NS[1:-1]}" xmlns:xr="{XR[1:-1]}" version="2.21">'
               '<Column><Item><Form>CommonForm.First</Form><Visibility>'
               f'<xr:Value name="{name}">false</xr:Value></Visibility></Item>'
               '<Item><Form>CommonForm.Second</Form></Item></Column></HomePageWorkArea>').encode()
        with patch.object(partial_home_page, 'home_page_rows', return_value=[[(first,set()),(second,{role})],[]]):
            self.assertEqual(partial_home_page.project_names(names, raw, raw, lambda: b''), (raw, raw))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class SubsystemHomePageRenameTests(unittest.TestCase):
    def assert_page(self, raw, height):
        self.assertEqual(read_page(raw), ('CommonForm.'+RENAMED['CommonForm'], height,
                                         {'Role.'+RENAMED['Role']: 'false'}))

    def test_complete_reuses_both_native_bindings_when_only_names_change(self):
        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        sources = {row['kind']: (oid, row['name'], model.working/row['path'])
                   for oid, row in records.items() if row['kind'] in ('Catalog','CommonForm')}
        document, = (row['name'] for row in records.values() if row['kind'] == 'Document')
        role, leaf = seed(model.working, sources, document)
        model.prepare_and_advance(direct_cache=True)
        page, = (key for key in model.state['objects'][model.root]['externals'] if key.endswith('.8'))
        original = {key: model.image[key] for key in (leaf, page, 'versions')}
        self.assertEqual(home_page_rows(original[page]), [[(sources['CommonForm'][0], {role})], []])
        move_sources(model.working, sources, RENAMED)
        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertNotIn(leaf, packet)
        self.assertTrue({PAGE, SUBSYSTEM} <= set(dto['projected_reference_files']))
        for key in (leaf, page):
            self.assertEqual(model.image[key], original[key])
            self.assertEqual(repository_cache.versions(model.image['versions'])[key],
                             repository_cache.versions(original['versions'])[key])
        for directory in (model.working, Path(model.basis['baseline_directory'])):
            self.assert_page((directory/PAGE).read_bytes(), '10')
            self.assertEqual(read_content((directory/SUBSYSTEM).read_bytes()),
                             ['Catalog.'+RENAMED['Catalog'], 'Document.'+document])

    def partial_seed(self):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        sources = {}
        for kind in ('Catalog','CommonForm'):
            oid = case.ids[kind]
            row = case.coverage['objects'][oid]['definition']
            sources[kind] = oid, row['name'], case.working/row['path']
        document, = (row['definition']['name'] for row in case.coverage['objects'].values()
                     if row['definition'] and row['definition']['kind'] == 'Document')
        role, leaf = seed(case.working, sources, document)
        model.model.advance(*model.model.prepare())
        return model, sources, role, leaf, document

    def test_partial_updates_a_frozen_home_page_after_renaming_its_role(self):
        model, sources, role, _, _ = self.partial_seed()
        case = model.case
        key, = (key for key, entry in case.coverage['entries'].items() if entry['outputs'] == [PAGE])
        before = case.image[key]
        version = repository_cache.versions(case.image['versions'])[key]
        model.rename(role, RENAMED['Role'])
        page = case.working/PAGE
        page.unlink()
        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto, compiled)
        self.assertIn(role, packet)
        self.assertNotIn(PAGE, compiled.get('projected_reference_files',{}))
        model.model.advance(dto, compiled)
        self.assertFalse(page.exists())
        self.assertEqual(case.image[key], before)
        self.assertEqual(repository_cache.versions(case.image['versions'])[key], version)
        final = (Path(case.basis['baseline_directory'])/PAGE).read_bytes()
        self.assertEqual(read_page(final), ('CommonForm.'+sources['CommonForm'][1], '10',
                                           {'Role.'+RENAMED['Role']: 'false'}))

    def test_partial_and_addressed_keep_independent_content_and_height_edits(self):
        model, sources, role, leaf, document = self.partial_seed()
        case = model.case
        root = case.ids['Configuration']
        key, = (key for key, entry in case.coverage['entries'].items() if entry['outputs'] == [PAGE])
        changed_owners = {oid for oid, _, _ in sources.values()}
        model.materialize(sorted({root, leaf}|changed_owners))
        page = case.working/PAGE
        original_page = page.read_bytes()
        content = case.working/SUBSYSTEM
        text = content.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        entries = tree[0].find(CONTENT)
        entries.remove(next(item for item in entries if item.text == 'Document.'+document))
        edited_content = xml_namespaces.render(tree, text, scopes).encode('utf-8')
        moved = [model.rename(oid, RENAMED[kind], materialize=False)[1]
                 for kind, (oid, _, _) in sources.items()]
        edited_page = original_page.replace(b'>10<',b'>20<',1)
        page.write_bytes(edited_page)
        content.write_bytes(edited_content)
        layout = case.working/f'CommonForms/{RENAMED["CommonForm"]}/Ext/Form.xml'
        module = layout.with_suffix('')/'Module.bsl'
        selected = [case.working/'Configuration.xml', page, content, layout, *moved]
        if module.is_file():
            selected.append(module)
        addressed = model.model.prepare_addressed(root, selected, set())
        sent = packet_objects(addressed)
        self.assertTrue(changed_owners|{leaf,root} <= set(sent))
        self.assertEqual(native_object_reader.subsystem_content(sent[leaf][1]), (sources['Catalog'][0],))
        self.assertEqual(home_page_rows(sent[root][2][key]), [[(sources['CommonForm'][0], {role})], []])
        self.assert_page(addressed['target_files'][PAGE], '20')
        self.assertEqual(read_content(addressed['target_files'][SUBSYSTEM]), ['Catalog.'+RENAMED['Catalog']])
        self.assertEqual(page.read_bytes(), edited_page)

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assertTrue({PAGE,SUBSYSTEM} <= set(compiled['projected_reference_files']))
        self.assertEqual(native_object_reader.subsystem_content(sent[leaf][1]), (sources['Catalog'][0],))
        self.assertEqual(home_page_rows(sent[root][2][key]), [[(sources['CommonForm'][0], {role})], []])
        model.model.advance(dto, compiled)
        self.assert_page(page.read_bytes(), '20')
        self.assertEqual(read_content(content.read_bytes()), ['Catalog.'+RENAMED['Catalog']])
