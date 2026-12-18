"""Exercise command interface renames with the real managed form compiler."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4

import test_configuration_commit as complete
import test_partial_rename as partial
import test_stored_interface_selector_renames as selectors
from test_partial_structure_preparation import packet_objects
from crs_tools.changes import command_name_projection
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_resource_references
from crs_tools.cache import repository_cache
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


PANEL='NavigationPanel'
Q='{'+xml_metadata_references.FORM+'}'
XR='{'+xml_namespaces.READABLE+'}'
RENAMES={kind:selectors.RENAMED[kind] for kind in ('Catalog','CommonCommand','CommandGroup','Role')}


def managed_interface(raw):
    template = (
        '<Item><Command>{command}</Command><Type>Added</Type>'
        '<CommandGroup>CommandGroup.'+selectors.GROUP+'</CommandGroup>'
        '<DefaultVisible>false</DefaultVisible>'
        '<Visible><xr:Common>false</xr:Common>'
        '<xr:Value name="Role.'+selectors.ROLE+'">true</xr:Value></Visible></Item>')
    first=template.format(command='CommonCommand.'+selectors.COMMAND)
    second=template.format(command='Catalog.'+selectors.CATALOG+'.StandardCommand.OpenList')
    interface=('<CommandInterface xmlns:xr="'+xml_namespaces.READABLE+'">'
               '<NavigationPanel>'+first+second+'</NavigationPanel>'
               '<CommandBar>'+first+'</CommandBar></CommandInterface>')
    return raw.replace(b'</Form>',interface.encode()+b'</Form>')


class ManagedFormSelectorProofTests(unittest.TestCase):
    def test_command_must_match_action_and_panel(self):
        oid=str(uuid4())
        old='Catalog.'+selectors.CATALOG
        new='Catalog.'+RENAMES['Catalog']
        names=SimpleNamespace(renamed={old:new},change=lambda name,ids:new if name==old and oid in ids else None)
        raw=managed_interface(f'<Form xmlns="{xml_metadata_references.FORM}" version="2.21"></Form>'.encode())
        path='CommonForms/Example/Ext/Form.xml'
        # A Create in NavigationPanel and OpenList in CommandBar do not
        # confirm the NavigationPanel OpenList from the original XML.
        commands=(f'{{0,1,{{3,0,{{1,{oid}}},{{0}},0,{{0}},0,0,{{0,{{0,{{"B",0}},0}}}}}}}},'
                  f'{{0,1,{{3,0,{{0,{oid}}},{{0}},0,{{0}},0,0,{{0,{{0,{{"B",0}},0}}}}}}}}')
        body=('{4,{59},"",{0},{0,0},{0,0},'+commands+',0,0}').encode()
        self.assertEqual(command_name_projection.project_file(names,raw,raw,path,path,lambda:body),(raw,raw))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ManagedFormInterfaceRenameTests(unittest.TestCase):
    def form(self,working):
        records=complete.commit.export.inventory(working)[2]
        oid,record=next((key,row) for key,row in records.items() if row['kind']=='CommonForm')
        return oid,record['path'][:-4]+'/Ext/Form.xml'

    def assert_interface(self,raw,changed=False):
        root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        navigation=root.find(Q+'CommandInterface/'+Q+PANEL)
        bar=root.find(Q+'CommandInterface/'+Q+'CommandBar')
        common='CommonCommand.'+RENAMES['CommonCommand']
        self.assertEqual([item.findtext(Q+'Command') for item in navigation],
                         [common,'Catalog.'+RENAMES['Catalog']+'.StandardCommand.OpenList'])
        self.assertEqual(bar.findtext(Q+'Item/'+Q+'Command'),common)
        group='CommandGroup.'+RENAMES['CommandGroup']
        self.assertEqual([item.findtext(Q+'CommandGroup') for item in (*navigation,*bar)],
                         [group,'FormNavigationPanelGoTo' if changed else group,group])
        for item in (*navigation,*bar):
            self.assertEqual(item.find(Q+'Visible/'+XR+'Value').get('name'),'Role.'+RENAMES['Role'])
        self.assertEqual(navigation[0].findtext(Q+'Visible/'+XR+'Common'),'true' if changed else 'false')
        self.assertEqual(bar[0].findtext(Q+'Visible/'+XR+'Common'),'false')

    def assert_native(self,raw,sources):
        panels=native_resource_references.form_command_interface_slots(raw)
        expected={'CommandGroup':{sources['CommandGroup'][0]},'Role':{sources['Role'][0]}}
        command=(0,sources['CommonCommand'][0])
        self.assertEqual(panels[PANEL],(expected,{command,(0,sources['Catalog'][0])}))
        self.assertEqual(panels['CommandBar'],(expected,{command}))

    def assert_dependencies(self,packet,oid,parent,sources):
        expected={sources[kind][0]:0 for kind in RENAMES}
        expected[parent]=1
        self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),expected)

    def edit_form(self,file,raw):
        source=raw.decode('utf-8-sig')
        root,scopes=xml_namespaces.parse(source)
        navigation=root.find(Q+'CommandInterface/'+Q+PANEL)
        navigation[0].find(Q+'Visible/'+XR+'Common').text='true'
        navigation[1].find(Q+'CommandGroup').text='FormNavigationPanelGoTo'
        edited=xml_namespaces.render(root,source,scopes).encode('utf-8')
        file.write_bytes(edited)
        return edited

    def test_complete_reuses_the_original_form_stream(self):
        self.complete_rename(changed=False)

    def test_complete_preserves_the_independent_interface_edit(self):
        self.complete_rename(changed=True)

    def complete_rename(self,changed):
        model=complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        sources,_,_=selectors.seed(model.working,model.basis,model.fixture.case.coverage,with_interface=False)
        model.prepare_and_advance(direct_cache=True)
        oid,path=self.form(model.working)
        file=model.working/path
        file.write_bytes(managed_interface(file.read_bytes()))
        _,added=model.prepare_and_advance(direct_cache=True)
        self.assert_dependencies(added,oid,model.root,sources)
        key=oid+'.0'
        previous=model.image[key]
        version=repository_cache.versions(model.image['versions'])[key]
        self.assert_native(previous,sources)
        selectors.move_sources(model.working,{kind:sources[kind] for kind in RENAMES},RENAMES)
        if changed:
            self.edit_form(file,file.read_bytes())

        dto,packet=model.prepare_and_advance(direct_cache=True)
        self.assertIn(path,dto['projected_reference_files'])
        self.assertEqual(oid in packet,changed)
        if changed:
            self.assert_dependencies(packet,oid,model.root,sources)
            self.assertNotEqual(model.image[key],previous)
        else:
            self.assertEqual(model.image[key],previous)
            self.assertEqual(repository_cache.versions(model.image['versions'])[key],version)
        self.assert_native(model.image[key],sources)
        self.assert_interface(file.read_bytes(),changed)
        self.assert_interface((Path(model.basis['baseline_directory'])/path).read_bytes(),changed)

    def test_partial_and_addressed_keep_a_visibility_edit_and_new_group(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=selectors.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        root=case.ids['Configuration']
        oid=case.ids['CommonForm']
        selected_ids={sources[kind][0] for kind in RENAMES}|{root,oid}
        model.materialize(sorted(selected_ids))
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        file.write_bytes(managed_interface(file.read_bytes()))
        model.model.advance(*model.model.prepare())
        model.materialize(sorted(selected_ids))
        moved=[model.rename(sources[kind][0],name,materialize=False)[1] for kind,name in RENAMES.items()]
        submitted=self.edit_form(file,file.read_bytes())
        key=oid+'.0'

        addressed=model.model.prepare_addressed(root,[case.working/'Configuration.xml',file,*moved],set())
        self.assert_interface(addressed['target_files'][path],changed=True)
        self.assert_native(packet_objects(addressed)[oid][2][key],sources)
        self.assert_dependencies(packet_objects(addressed),oid,root,sources)
        self.assertEqual(file.read_bytes(),submitted)

        dto,compiled=model.model.prepare()
        self.assertIn(path,compiled['projected_reference_files'])
        self.assert_native(model.model.verify_packet(dto,compiled)[oid][2][key],sources)
        self.assert_dependencies(packet_objects(dto),oid,root,sources)
        model.model.advance(dto,compiled)
        self.assert_interface(file.read_bytes(),changed=True)
