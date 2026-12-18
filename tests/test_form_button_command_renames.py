"""Exercise command projections using platform-generated button records."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from crs_tools.changes import command_name_projection
from crs_tools.changes import form_layout_properties
from crs_tools.formats import cf_records
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
import test_configuration_commit as complete
from test_partial_structure_preparation import packet_objects
import test_partial_rename as partial
import test_stored_interface_selector_renames as shared
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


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
    def test_type_id_alone_cannot_validate_field_access(self):
        from crs_tools.changes import native_input_context
        from test_form_reference_types import form

        alias='cfg:CatalogRef.Items'
        text=form(alias)
        def slots(raw):
            xml=command_name_projection.interface_xml(raw.encode(),'CommonForms/Example/Ext/Form.xml',True)
            return list(native_input_context.type_slots(xml))
        self.assertEqual(slots(text),[(alias,'Catalog','Items','Ref')])
        self.assertEqual(slots(text.replace('</Form>','<DataPath>Local.Code</DataPath></Form>')),[])
        self.assertEqual(slots(text.replace('</Form>','<DataPath>Local[0].Code</DataPath></Form>')),[])
        nested=text.replace(alias,'cfg:CatalogTabularSectionRow.Items.Rows')
        self.assertEqual(slots(nested.replace('</Form>','<DataPath>Local.Number</DataPath></Form>')),[])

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
        with self.assertRaisesRegex(ValueError,'native field or action'):
            list(command_name_projection.bound_form_commands(path,wrong,raw,{old:owner}))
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
        previous=cf_records.read_records(source,{key})[key]
        raw=button_body(previous,sources['Catalog'][0],sources['CommonCommand'][0])
        destination=folder/'button-donor.cf'
        cf_records.replace_records(source,destination,{key:raw})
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

    def assert_form_packet(self,packet,oid,parent,sources,*,typed_owner=None):
        docs,_,streams=packet[oid]
        expected={parent:1}
        if sources:
            expected.update({sources[kind][0]:0 for kind in RENAMES})
            self.assert_commands(streams[oid+'.0'],sources)
        else:
            self.assertFalse(form_layout_properties.button_command_slots(streams[oid+'.0']))
        if typed_owner:
            expected[typed_owner]=1
        self.assertEqual(native.metadata_relations(docs[0][14]),expected)
        return expected

    def test_complete_reconciles_created_and_edited_button_owners(self):
        from crs_tools.changes import metadata_references
        from crs_tools.changes import native_references

        model=complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        sources,_,_=shared.seed(model.working,model.basis,model.fixture.case.coverage,with_interface=False)
        model.prepare_and_advance(direct_cache=True)
        records=complete.commit.export.inventory(model.working)[2]
        doc=next(row for row in records.values() if row['kind']=='Document')
        parent=model.working/doc['path']
        created=model.fixture.add_owned_form(parent,'CommandEntry')
        layout=parent.with_suffix('')/'Forms/CommandEntry/Ext/Form.xml'
        layout.write_bytes(form_buttons(layout.read_bytes()))
        _,packet=model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(packet),{doc['id'],created})
        self.assert_form_packet(packet,created,doc['id'],sources)
        common=next(row for row in records.values() if row['kind']=='CommonForm')
        file=model.working/(common['path'][:-4]+'/Ext/Form.xml')
        plain=file.read_bytes()
        original_stream=model.image[common['id']+'.0']
        for raw,owners in ((form_buttons(plain),sources),(plain,{})):
            file.write_bytes(raw)
            _,packet=model.prepare_and_advance(direct_cache=True)
            self.assertEqual(set(packet),{common['id']})
            self.assert_form_packet(packet,common['id'],model.root,owners)
            if owners:
                # This independent edge has no evidence in either layout.
                index=complete.commit.compiled_graph.TypeIndex(complete.commit.export.inventory(model.working)[2],
                                                               model.image,model.state['platform'])
                request=dict(_source_types=index,_compiled_types=index,platform=model.state['platform'])
                request['_native_references']=native_references.Catalog(request,source_objects=model.objects)
                previous=native.metadata_relations(packet[common['id']][0][0][14])
                role=sources['Role'][0]
                previous[role]=0
                links=metadata_references.form_relations(plain.decode('utf-8-sig'),request,model.root,previous,
                    model.image[common['id']+'.0'],target_raw=original_stream,form_id=common['id'],
                    source_xml=raw.decode('utf-8-sig'))
                self.assertEqual(native.metadata_relations(links),{model.root:1,role:0})

    def test_addressed_and_partial_reconcile_the_same_button_owners(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        root,oid=case.ids['Configuration'],case.ids['CommonForm']
        selected={sources[kind][0] for kind in RENAMES}|{root,oid}
        model.materialize(sorted(selected))
        file=case.working/(case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml')
        plain=file.read_bytes()
        def typed(raw):
            self.assertIn(b'<Attributes/>',raw)
            attribute=(f'<Attributes><Attribute name="Reference" id="1"><Type>'
                       f'<v8:Type>cfg:CatalogRef.{shared.CATALOG}</v8:Type></Type></Attribute></Attributes>')
            return raw.replace(b'<Attributes/>',attribute.encode())

        catalog=sources['Catalog'][0]
        buttons=form_buttons(plain)
        for raw,owners,typed_owner in ((typed(plain),{},catalog),(typed(buttons),sources,catalog),
                                       (buttons,sources,None),(plain,{},None)):
            file.write_bytes(raw)
            addressed=model.model.prepare_addressed(oid,[file],set())
            dto,compiled=model.model.prepare()
            for design,packet in ((addressed,packet_objects(addressed)),(dto,model.model.verify_packet(dto,compiled))):
                self.assertEqual(set(packet),{oid})
                expected=self.assert_form_packet(packet,oid,root,owners,typed_owner=typed_owner)
                self.assertEqual(design['verification'][0]['relations'],expected)
            model.model.advance(dto,compiled)
            model.materialize(sorted(selected))

    def test_addressed_buttons_use_native_owners_without_exporting_their_declarations(self):
        from crs_tools.changes import native_owner_paths
        from crs_tools.changes import native_references

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        hidden={sources[kind][0] for kind in RENAMES}
        owner=next(k for k,v in case.coverage['objects'].items()
                   if v['definition'] and v['definition']['kind']=='Document')
        model.materialize([owner])
        parent=case.working/case.coverage['objects'][owner]['definition']['path']
        oid=model.model.add_owned_form(parent,'CommandEntry')
        form=parent.with_suffix('')/'Forms/CommandEntry'
        layout=form/'Ext/Form.xml'
        readable=form_buttons(layout.read_bytes())
        layout.write_bytes(readable)
        paths=[parent,form.with_suffix('.xml'),layout]
        registered=native_owner_paths.declarations
        def absent(*args,**kw):
            return iter(()) if kw['label']=='Form command' else registered(*args,**kw)
        with mock.patch.object(native_owner_paths,'declarations',side_effect=absent):
            with self.assertRaisesRegex(ValueError,'differs from its native registration'):
                model.model.prepare_addressed(owner,paths,hidden)
        dto=model.model.prepare_addressed(owner,paths,hidden)
        packet=packet_objects(dto)
        self.assertEqual(set(packet),{owner,oid})
        self.assert_form_packet(packet,oid,owner,sources)
        # Links require graph descriptors, only the existing parent requires capture.
        self.assertTrue(hidden.issubset(row['id'] for row in dto['requested']))
        self.assertEqual({row['id'] for row in dto['source_descriptions']},{owner})
        self.assertEqual({row['id'] for row in dto['descriptions']},{owner,oid})
        self.assertIn('Catalog.'+shared.CATALOG+'.StandardCommand.Create',dto['review']['diff'])
        self.assertEqual(dto['target_files'][layout.relative_to(case.working).as_posix()],readable)
        reference=packet_objects(model.model.prepare()[0])
        for key in packet:
            self.assertEqual(packet[key][1:],reference[key][1:])

        # A command binding never proves an independent type declaration.
        attribute=(f'<Attributes><Attribute name="Ref" id="1"><Type>'
                   f'<v8:Type>cfg:CatalogRef.{shared.CATALOG}</v8:Type></Type></Attribute></Attributes>')
        self.assertIn(b'<Attributes/>',readable)
        layout.write_bytes(readable.replace(b'<Attributes/>',attribute.encode()))
        with mock.patch.object(native_references,'reference_type_id',return_value=str(uuid4())):
            with self.assertRaisesRegex(ValueError,'type|TypeId|differ|reference|export|layout'):
                model.model.prepare_addressed(owner,paths,hidden)
        typed=packet_objects(model.model.prepare_addressed(owner,paths,hidden))
        self.assert_form_packet(typed,oid,owner,sources,typed_owner=sources['Catalog'][0])
        control=packet_objects(model.model.prepare()[0])
        self.assertEqual(typed[oid][1:],control[oid][1:])

    def test_native_form_type_survives_without_xml_and_downgrades_to_button(self):
        import copy
        from crs_tools.metadata import compiled_graph
        from crs_tools.repository import metadata_context
        from crs_tools.changes import native_input_context
        from test_partial_structure_preparation import context

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        root,oid,owner=(case.ids[kind] for kind in ('Configuration','CommonForm','Catalog'))
        catalog=xml_namespaces.parse(case.materialize('Catalog').read_text(encoding='utf-8-sig'))[0][0]
        q='{'+xml_namespaces.MD+'}'
        title=catalog.findtext(q+'Properties/'+q+'Name')
        alias='cfg:CatalogRef.'+title
        types=compiled_graph.generated_type_aliases(dict(node=catalog))
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        plain=file.read_bytes()
        typed=plain.replace(b'<Attributes/>',(
            f'<Attributes><Attribute name="CatalogReference" id="1"><Type><v8:Type>{alias}</v8:Type>'
            '</Type></Attribute></Attributes>').encode())
        button=(f'<ChildItems><Button name="Run" id="1"><Type>UsualButton</Type>'
                f'<CommandName>Catalog.{title}.StandardCommand.Create</CommandName>'
                '<ExtendedTooltip name="RunExtendedTooltip" id="11"/></Button></ChildItems>').encode()
        file.write_bytes(typed)
        control=packet_objects(model.model.prepare()[0])[oid][1:]
        # A valid UUID from the very same owner but a different category must fail.
        wrong=native_input_context.Bindings(types={alias:(types['cfg:CatalogObject.'+title],owner)})
        with self.assertRaisesRegex(ValueError,'registered native identity'):
            wrong.check_types(control[1][oid+'.0'])
        with model.model.hide_from_export({owner}):
            model.model.initialize_sparse_copy()
            self.assertIsNone(case.coverage['objects'][owner]['definition'])
            for base,with_button,flag in ((typed,False,1),(typed,True,1),(plain,True,0),(plain,False,None)):
                model.materialize([oid])
                file=case.working/path
                raw=base.replace(b'<Attributes',button+b'<Attributes',1) if with_button else base
                file.write_bytes(raw)
                addressed=model.model.prepare_addressed(oid,[file],{owner})
                self.assertEqual(addressed['target_files'][path],raw)
                compiled=model.model.fixture.compile()
                request=model.model.request(compiled)
                if raw==typed:
                    stale=copy.deepcopy(metadata_context.context_objects(request['context']))
                    stale[owner][0][8]=native.atom(str(uuid4()))
                    with self.assertRaisesRegex(ValueError,'version differs'):
                        partial_preparation.prepare(dict(request,context=context(stale)))
                dto=partial_preparation.prepare(request)
                for result in (dto,addressed):
                    packet=packet_objects(result)
                    self.assertEqual(set(packet),{oid})
                    self.assertEqual({row['id'] for row in result['source_descriptions']},{oid})
                    expected={root:1} if flag is None else {root:1,owner:flag}
                    self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),expected)
                    if raw==typed:self.assertEqual(packet[oid][1:],control)
                left,right=(packet_objects(design)[oid] for design in (dto,addressed))
                self.assertEqual(left[1],right[1])
                self.assertEqual(set(left[2]),{oid+'.0'})
                self.assertEqual(set(left[2]),set(right[2]))
                if flag==0:
                    # Overlay and bootstrap differ in CRLF separators outside quoted atoms.
                    def tokens(packet):
                        return native.text_bytes(native.Parser(packet[2][oid+'.0'].decode('utf-8-sig')).documents())
                    self.assertEqual(tokens(left),tokens(right))
                else:self.assertEqual(left[2],right[2])
                if flag is not None:model.model.advance(dto,compiled)

    def test_tabular_types_bind_to_one_hidden_owner_until_last_use(self):
        import test_partial_inline

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        root,owner,oid=(case.ids[kind] for kind in ('Configuration','Catalog','CommonForm'))
        title,table=test_partial_inline.append_catalog_table(case.materialize('Catalog'))
        model.model.advance(*model.model.prepare())
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        original=file.read_bytes()

        def layout(*categories):
            items=''.join(f'<Attribute name="{name}" id="{number}"><Type><v8:Type>'
                          f'cfg:Catalog{name}.{title}.{table}</v8:Type></Type></Attribute>'
                          for number,name in categories)
            return original.replace(b'<Attributes/>',('<Attributes>'+items+'</Attributes>').encode())

        row=(2,'TabularSectionRow')
        both=layout((1,'TabularSection'),row)
        file.write_bytes(both)
        control=packet_objects(model.model.prepare()[0])[oid][1:]
        with model.model.hide_from_export({owner}):
            model.model.initialize_sparse_copy()
            self.assertIsNone(case.coverage['objects'][owner]['definition'])
            for content in (both,layout(row),original):
                model.materialize([oid])
                file=case.working/path
                file.write_bytes(content)
                addressed=model.model.prepare_addressed(oid,[file],{owner})
                dto,compiled=model.model.prepare()
                for result in (dto,addressed):
                    packet=packet_objects(result)
                    self.assertEqual(set(packet),{oid})
                    self.assertEqual({record['id'] for record in result['source_descriptions']},{oid})
                    expected={root:1} if content==original else {root:1,owner:1}
                    self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),expected)
                    if content==both:self.assertEqual(packet[oid][1:],control)
                if content!=original:model.model.advance(dto,compiled)

    def test_composite_form_type_binds_all_native_owners_in_one_attribute(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        root,oid=case.ids['Configuration'],case.ids['CommonForm']
        owners={key:row['definition'] for key,row in case.coverage['objects'].items()
                if row['parent_id']==root and row['definition']
                and row['definition']['kind'] in ('Catalog','Document','ExchangePlan')}
        self.assertEqual(len(owners),3)
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        types=''.join(sorted(f"<v8:Type>cfg:{row['kind']}Ref.{row['name']}</v8:Type>" for row in owners.values()))
        attribute=f'<Attributes><Attribute name="Combined" id="1"><Type>{types}</Type></Attribute></Attributes>'
        layout=file.read_bytes().replace(b'<Attributes/>',attribute.encode())
        file.write_bytes(layout)
        control=packet_objects(model.model.prepare()[0])[oid][1:]
        with model.model.hide_from_export(set(owners)):
            model.model.initialize_sparse_copy()
            model.materialize([oid])
            file=case.working/path
            file.write_bytes(layout)
            for result in (model.model.prepare()[0],model.model.prepare_addressed(oid,[file],set(owners))):
                packet=packet_objects(result)
                self.assertEqual(set(packet),{oid})
                self.assertEqual(packet[oid][1:],control)
                self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),dict.fromkeys(owners.keys()|{root},1))

    def test_stored_selectors_match_readable_build_and_require_current_owners(self):
        import copy
        from crs_tools.repository import metadata_context
        import test_managed_form_interface_renames as panels
        from test_partial_structure_preparation import context

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        hidden={sources[kind][0] for kind in panels.RENAMES}
        oid=case.ids['CommonForm']
        root=case.ids['Configuration']
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        layout=case.working/path
        plain=layout.read_bytes()
        readable=panels.managed_interface(form_buttons(plain))
        layout.write_bytes(readable)
        control=packet_objects(model.model.prepare()[0])[oid][1:]
        addressed=model.model.prepare_addressed(oid,[layout],hidden)
        self.assertEqual(addressed['target_files'][path],readable)
        with model.model.hide_from_export(hidden):
            model.model.initialize_sparse_copy()
            model.materialize([oid])
            self.assertTrue(all(case.coverage['objects'][key]['definition'] is None for key in hidden))
            layout=case.working/path
            layout.write_bytes(readable)
            compiled=model.model.fixture.compile()
            request=model.model.request(compiled)
            stale=copy.deepcopy(metadata_context.context_objects(request['context']))
            stale[sources['Role'][0]][0][8]=native.atom(str(uuid4()))
            with self.assertRaisesRegex(ValueError,'Native reference owner version differs from partial source'):
                partial_preparation.prepare(dict(request,context=context(stale)))
            dto=partial_preparation.prepare(request)
            check=panels.ManagedFormInterfaceRenameTests()
            for result in (dto,addressed):
                packet=packet_objects(result)
                self.assertEqual(set(packet),{oid})
                self.assertEqual({row['id'] for row in result['source_descriptions']},{oid})
                self.assertEqual(packet[oid][1:],control)
                check.assert_dependencies(packet,oid,root,sources)
                check.assert_native(packet[oid][2][oid+'.0'],sources)
                self.assert_commands(packet[oid][2][oid+'.0'],sources)
            model.model.advance(dto,compiled)
            model.materialize([oid])
            layout.write_bytes(plain)
            self.assert_form_packet(packet_objects(model.model.prepare()[0]),oid,root,{})

    def test_new_partial_form_binds_stored_panel_and_button_owners_without_xml(self):
        import test_managed_form_interface_renames as panels

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        hidden={sources[kind][0] for kind in panels.RENAMES}
        with model.model.hide_from_export(hidden):
            model.model.initialize_sparse_copy()
            owner=next(k for k,v in case.coverage['objects'].items()
                       if v['definition'] and v['definition']['kind']=='Document')
            model.materialize([owner])
            parent=case.working/case.coverage['objects'][owner]['definition']['path']
            oid=model.model.add_owned_form(parent,'CommandEntry')
            layout=parent.with_suffix('')/'Forms/CommandEntry/Ext/Form.xml'
            layout.write_bytes(panels.managed_interface(form_buttons(layout.read_bytes())))
            dto,_=model.model.prepare()
            packet=packet_objects(dto)
            self.assertEqual(set(packet),{oid,owner})
            self.assertEqual({row['id'] for row in dto['source_descriptions']},{owner})
            check=panels.ManagedFormInterfaceRenameTests()
            check.assert_dependencies(packet,oid,owner,sources)
            check.assert_native(packet[oid][2][oid+'.0'],sources)
            self.assert_commands(packet[oid][2][oid+'.0'],sources)

    def test_native_command_features_share_owner_across_button_and_panel(self):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_resource_references

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        oid=case.ids['CommonForm']
        owner=case.ids['Catalog']
        root=case.ids['Configuration']
        catalog=xml_namespaces.parse(case.materialize('Catalog').read_text(encoding='utf-8-sig'))[0][0]
        q='{'+xml_namespaces.MD+'}'
        title=catalog.findtext(q+'Properties/'+q+'Name')
        commands={node.findtext(q+'Properties/'+q+'Name'):node.get('uuid')
                  for node in catalog.findall(q+'ChildObjects/'+q+'Command')}
        first,second=list(commands)[:2]
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        plain=file.read_bytes()
        def layout(button,panel):
            prefix='Catalog.'+title+'.Command.'
            children=(f'<ChildItems><Button name="Run" id="1"><Type>UsualButton</Type>'
                      f'<CommandName>{prefix}{button}</CommandName>'
                      '<ExtendedTooltip name="RunExtendedTooltip" id="11"/></Button></ChildItems>')
            interface=('<CommandInterface><CommandBar><Item>'
                       f'<Command>{prefix}{panel}</Command><Type>Added</Type>'
                       '<DefaultVisible>false</DefaultVisible></Item></CommandBar></CommandInterface>')
            return plain.replace(b'<Attributes',children.encode()+b'<Attributes',1).replace(b'</Form>',interface.encode()+b'</Form>')

        readable=layout(first,second)
        file.write_bytes(readable)
        control=packet_objects(model.model.prepare()[0])[oid][1:]
        # A registered object alone cannot prove its embedded command identities.
        objects=metadata_context.context_objects(case.data['context'])
        objects[owner][0][13]=[native.atom(0)]
        xml=command_name_projection.interface_xml(readable,path,True)
        with self.assertRaisesRegex(ValueError,'feature map'):
            command_name_projection.form_targets(xml,{'Catalog.'+title:owner},case.image.__getitem__,case.data['platform'],objects)

        with model.model.hide_from_export({owner}):
            model.model.initialize_sparse_copy()
            self.assertIsNone(case.coverage['objects'][owner]['definition'])
            for button,panel in ((first,second),(second,first),(None,None)):
                model.materialize([oid])
                file=case.working/path
                submitted=layout(button,panel) if button else plain
                file.write_bytes(submitted)
                addressed=model.model.prepare_addressed(oid,[file],{owner})
                dto,compiled=model.model.prepare()
                self.assertEqual(addressed['target_files'][path],submitted)
                expected={root:1,owner:0} if button else {root:1}
                for result in (dto,addressed):
                    packet=packet_objects(result)
                    self.assertEqual(set(packet),{oid})
                    self.assertEqual({row['id'] for row in result['source_descriptions']},{oid})
                    docs,body,streams=packet[oid]
                    self.assertEqual(native.metadata_relations(docs[0][14]),expected)
                    self.assertEqual(set(streams),{oid+'.0'})
                    if button==first:self.assertEqual((body,streams),control)
                    raw=streams[oid+'.0']
                    self.assertEqual(form_layout_properties.button_command_slots(raw),
                                     {('1','Run'):(0,commands[button])} if button else {})
                    self.assertEqual(native_resource_references.form_command_interface_slots(raw)['CommandBar'][1],
                                     {(0,commands[panel])} if panel else set())
                if button:model.model.advance(dto,compiled)

    def test_addressed_existing_buttons_can_be_added_and_removed_with_native_only_targets(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        sources,_,_=shared.seed(case.working,case.basis,case.coverage,with_interface=False)
        model.model.advance(*model.model.prepare())
        hidden={sources[kind][0] for kind in RENAMES}
        oid=case.ids['CommonForm']
        model.materialize([oid])
        layout=case.working/(case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml')
        plain=layout.read_bytes()
        for raw,owners in ((form_buttons(plain),sources),(plain,{})):
            layout.write_bytes(raw)
            dto=model.model.prepare_addressed(oid,[layout],hidden)
            packet=packet_objects(dto)
            self.assertEqual(set(packet),{oid})
            expected=self.assert_form_packet(packet,oid,case.ids['Configuration'],owners)
            self.assertEqual(dto['verification'][0]['relations'],expected)
            self.assertEqual({row['id'] for row in dto['source_descriptions']},{oid})
            self.assertEqual({row['id'] for row in dto['descriptions']},{oid})
            model.model.advance(*model.model.prepare())
            model.materialize([oid])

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
