"""Exercise command projections using platform-generated button records."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4

import command_name_projection
import form_layout_properties
import ibcmd_backend
import native_form_reader
import native_metadata as native
import partial_preparation
import repository_cache
import test_configuration_commit as complete
from test_partial_structure_preparation import packet_objects
import test_partial_rename as partial
import test_stored_interface_selector_renames as shared
import xml_metadata_references
import xml_namespaces


FIXTURE=Path(__file__).with_name('fixtures')/'native_managed_button_commands.txt'
CATALOG=b'00000000-0000-4000-8000-000000000001'
COMMAND=b'00000000-0000-4000-8000-000000000002'
Q=native_form_reader.Q
RENAMES={kind:shared.RENAMED[kind] for kind in ('Catalog','CommonCommand')}


def button_rows(catalog,command):
    template=FIXTURE.read_bytes().replace(CATALOG,catalog.encode()).replace(COMMAND,command.encode())
    return [native.Parser(line.decode('utf-8')).documents()[0] for line in template.splitlines()]


def button_body(original,catalog,command):
    form=native_form_reader.bundle(original)
    visual=form[1]
    assert native.render(visual[23])=='0'
    controls=[native.atom(3)]
    for row in button_rows(catalog,command):
        controls.extend((native.atom(form_layout_properties.BUTTON_CLASS),row))
    visual[23:24]=controls
    return native.text_bytes([form])


def form_buttons(raw):
    commands=['CommonCommand.'+shared.COMMAND,
              'Catalog.'+shared.CATALOG+'.StandardCommand.OpenList',
              'Catalog.'+shared.CATALOG+'.StandardCommand.Create']
    children=''.join(
        f'<Button name="{name}" id="{index}"><Type>UsualButton</Type><CommandName>{command}</CommandName>'
        f'<ExtendedTooltip name="{name}ExtendedTooltip" id="{10+index}"/></Button>'
        for index,(name,command) in enumerate(zip(('RunCommon','OpenItems','CreateItem'),commands),1))
    return raw.replace(b'<Attributes',('<ChildItems>'+children+'</ChildItems>').encode()+b'<Attributes',1)


class FormButtonProofTests(unittest.TestCase):
    def test_only_the_original_button_can_prove_the_exact_command(self):
        owner,command=str(uuid4()),str(uuid4())
        old='Catalog.'+shared.CATALOG
        new='Catalog.'+RENAMES['Catalog']
        names=SimpleNamespace(renamed={old:new},change=lambda label,ids:new if label==old and owner in ids else None)
        path='CommonForms/Example/Ext/Form.xml'
        original=form_buttons(f'<Form xmlns="{xml_metadata_references.FORM}" version="2.21"><Attributes/></Form>'.encode())
        # Both selectors are present in the form, but each is in the wrong button.
        wrong=original.replace(b'OpenList',b'SWAP').replace(b'.Create',b'.OpenList').replace(b'SWAP',b'Create')
        visual=[native.atom(59)]
        for row in button_rows(owner,command):
            visual.extend((native.atom(form_layout_properties.BUTTON_CLASS),row))
        raw=native.text_bytes([[native.atom(4),visual,native.atom('',True)]])
        project=lambda previous,target:command_name_projection.project_file(names,previous,target,path,path,lambda:raw)
        self.assertEqual(project(wrong,wrong),(wrong,wrong))
        unrelated=original.replace(b'id="2"',b'id="8"')
        explicit=unrelated.replace(b'.StandardCommand.Create',b'.StandardCommand.OpenList')
        _,projected=project(original,explicit)
        self.assertEqual(projected,explicit)
        renamed=original.replace(b'name="OpenItems"',b'name="OpenRenamed"')
        _,projected=project(original,renamed)
        self.assertIn(b'name="OpenRenamed"',projected)
        self.assertIn((new+'.StandardCommand.OpenList').encode(),projected)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class FormButtonCommandRenameTests(unittest.TestCase):
    def donor(self,source,folder,oid,file,sources):
        key=oid+'.0'
        previous=ibcmd_backend.read_records(source,{key})[key]
        raw=button_body(previous,sources['Catalog'][0],sources['CommonCommand'][0])
        destination=folder/'button-donor.cf'
        ibcmd_backend.replace_records(source,destination,{key:raw})
        file.write_bytes(form_buttons(file.read_bytes()))
        return destination

    def assert_form(self,raw,edited):
        root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
        self.assertEqual([node.text for node in root.iter(Q+'CommandName')],[
            'CommonCommand.'+RENAMES['CommonCommand'],
            'Catalog.'+RENAMES['Catalog']+'.StandardCommand.OpenList',
            'Catalog.'+RENAMES['Catalog']+'.StandardCommand.Create',
        ])
        self.assertEqual(root.findtext(Q+'AutoTitle'),'false' if edited else None)

    def assert_commands(self,raw,sources):
        self.assertEqual(form_layout_properties.button_command_slots(raw),{
            ('1','RunCommon'):(0,sources['CommonCommand'][0]),
            ('2','OpenItems'):(0,sources['Catalog'][0]),
            ('3','CreateItem'):(1,sources['Catalog'][0]),
        })

    def edit(self,file):
        raw=file.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
        self.assertIn(b'<AutoTitle>false',raw)
        file.write_bytes(raw)
        return raw

    def complete_rename(self,edited):
        model=complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        sources,_,_=shared.seed(model.working,model.basis,model.fixture.case.coverage,with_interface=False)
        model.prepare_and_advance(direct_cache=True)
        oid,form=next((key,row) for key,row in complete.commit.export.inventory(model.working)[2].items()
                      if row['kind']=='CommonForm')
        path=form['path'][:-4]+'/Ext/Form.xml'
        file=model.working/path
        _,source=model.cache.load_state()
        donor=self.donor(source,model.fixture.case.work,oid,file,sources)
        model.prepare_and_advance(direct_cache=True,form_cf=donor)
        key=oid+'.0'
        original=model.image[key]
        version=repository_cache.versions(model.image['versions'])[key]
        shared.move_sources(model.working,{kind:sources[kind] for kind in RENAMES},RENAMES)
        if edited:
            self.edit(file)
        dto,packet=model.prepare_and_advance(direct_cache=True)
        self.assertIn(path,dto['projected_reference_files'])
        self.assertEqual(oid in packet,edited)
        self.assert_commands(model.image[key],sources)
        self.assert_form(file.read_bytes(),edited)
        if not edited:
            self.assertEqual(model.image[key],original)
            self.assertEqual(repository_cache.versions(model.image['versions'])[key],version)
        return model,path

    def test_complete_reuses_the_original_form_stream(self):
        self.complete_rename(edited=False)

    def test_complete_keeps_a_form_edit(self):
        self.complete_rename(edited=True)

    def test_partial_and_addressed_keep_a_form_edit(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        root,oid=case.ids['Configuration'],case.ids['CommonForm']
        selected={sources[kind][0] for kind in RENAMES}|{root,oid}
        model.materialize(sorted(selected))
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        _,source=case.cache.load_state()
        donor=self.donor(source,case.work,oid,file,sources)
        compiled=model.model.fixture.compile(form_cf=str(donor))
        model.model.advance(partial_preparation.prepare(model.model.request(compiled)),compiled)
        model.materialize(sorted(selected))
        moved=[model.rename(sources[kind][0],name,materialize=False)[1] for kind,name in RENAMES.items()]
        submitted=self.edit(file)
        key=oid+'.0'

        addressed=model.model.prepare_addressed(root,[case.working/'Configuration.xml',file,*moved],set())
        self.assert_form(addressed['target_files'][path],edited=True)
        self.assert_commands(packet_objects(addressed)[oid][2][key],sources)
        self.assertEqual(file.read_bytes(),submitted)

        dto,compiled=model.model.prepare()
        self.assertIn(path,compiled['projected_reference_files'])
        self.assert_commands(model.model.verify_packet(dto,compiled)[oid][2][key],sources)
        model.model.advance(dto,compiled)
        self.assert_form(file.read_bytes(),edited=True)
