"""Verify native packets for a filter criterion and an external data source."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E
import zlib

import test_object_resources as fixtures
from test_common_commands import remove_registrations
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context, docs
from test_settings_storage import Q, XR, set_property
from test_web_services import register
from test_ws_reference import write
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_collections, native_external_functions
from crs_tools.formats import xml_namespaces
from crs_tools.workspace import partial_workspace


def declaration(kind, name, oid, categories, properties):
    types = []
    for category in categories:
        type_id, value_id = str(uuid4()), str(uuid4())
        types.append((type_id, value_id))
    generated = ''.join(
        f'<xr:GeneratedType name="{kind}{category}.{name}" category="{category}">'
        f'<xr:TypeId>{type_id}</xr:TypeId><xr:ValueId>{value_id}</xr:ValueId></xr:GeneratedType>'
        for category, (type_id, value_id) in zip(categories, types))
    raw = (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
           ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xs="http://www.w3.org/2001/XMLSchema"'
           ' xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" version="2.21">'
           f'<{kind} uuid="{oid}"><InternalInfo>{generated}</InternalInfo><Properties><Name>{name}</Name>'
           f'<Synonym/><Comment/>{properties}</Properties><ChildObjects/></{kind}></MetaDataObject>').encode()
    return raw, {value for pair in types for value in pair}


def native_fixture(name):
    path = Path(__file__).with_name('fixtures') / (name + '.json')
    fixture = json.loads(path.read_text(encoding='utf-8'))
    return json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class FilterCriterionRenameTests(unittest.TestCase):
    former = 'CriterionDocumentProbe'
    current = 'RenamedCriterionDocumentProbe'
    criterion = 'SelectionPathProbe'
    former_form = 'Selection'
    current_form = 'RenamedSelection'
    relative = 'FilterCriteria/SelectionPathProbe.xml'

    def seed(self, working, clone, add_form):
        from test_document_collections import add_document_attribute

        document, document_file = clone('Document', self.former)
        type_xml = f'<Type><v8:Type>cfg:DocumentRef.{self.former}</v8:Type></Type>'
        field = add_document_attribute(document_file, type_xml=type_xml)
        alternate = add_document_attribute(document_file, 'AlternateCode', type_xml=type_xml)
        owner = str(uuid4())
        form_ref = f'FilterCriterion.{self.criterion}.Form.{self.former_form}'
        raw, _ = declaration('FilterCriterion', self.criterion, owner, ('Manager', 'List'),
            type_xml+'<UseStandardCommands>true</UseStandardCommands>'
            f'<Content><xr:Item xsi:type="xr:MDObjectRef">Document.{self.former}.Attribute.AddressedCode</xr:Item></Content>'
            f'<DefaultForm>{form_ref}</DefaultForm><AuxiliaryForm>{form_ref}</AuxiliaryForm>'
            '<ListPresentation/><ExtendedListPresentation/><Explanation/>')
        criterion_file = write(working, self.relative, raw)
        register(working/'Configuration.xml', 'FilterCriterion', self.criterion)
        form = add_form(criterion_file, self.former_form)
        return document, document_file, field, alternate, owner, form

    def assert_references(self, raw, owner, field, form):
        from crs_tools.changes import declaration_name_projection as projection

        lists = projection.source_slots(raw, owner, 'FilterCriterion')
        self.assertEqual(lists[projection.PROPERTIES+Q+'Content/'+XR+'Item'], {field})
        self.assertEqual(lists[projection.PROPERTIES+Q+'DefaultForm'], {form})
        self.assertEqual(lists[projection.PROPERTIES+Q+'AuxiliaryForm'], {form})

    def assert_xml(self, raw, *, edited):
        props = E.fromstring(raw)[0].find(Q+'Properties')
        self.assertEqual(props.findtext(Q+'Content/'+XR+'Item'), f'Document.{self.current}.Attribute.RenamedAddressedCode')
        self.assertEqual(props.findtext(Q+'Type/{'+xml_namespaces.CORE+'}Type'), 'cfg:DocumentRef.'+self.current)
        form_ref = f'FilterCriterion.{self.criterion}.Form.{self.current_form}'
        self.assertEqual(props.findtext(Q+'DefaultForm'), form_ref)
        self.assertEqual(props.findtext(Q+'AuxiliaryForm'), form_ref)
        self.assertEqual(props.findtext(Q+'UseStandardCommands'), 'false' if edited else 'true')

    def complete_rename(self, *, change_commands):
        from crs_tools.exports import configuration_export
        from crs_tools.changes.serialization_context import external_versions
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_structure_compilation import PartialStoredCompilationTests

        model = CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        helper = PartialStoredCompilationTests()
        helper.root = model.working/'Configuration.xml'
        helper.case = SimpleNamespace(working=model.working, basis=model.basis,
            coverage={'objects': {oid: {'definition': row} for oid, row in records.items()}, 'files': {}})
        document, document_file, field, _, owner, form = self.seed(model.working, helper.clone, model.fixture.add_owned_form)
        model.prepare_and_advance(direct_cache=True)
        before = model.image[owner]
        stream = form+'.0'
        version = external_versions(model.objects[form][0][11])[stream]
        self.assert_references(before, owner, field, form)

        root = helper.root
        root.write_bytes(root.read_bytes().replace(f'>{self.former}<'.encode(), f'>{self.current}<'.encode()))
        moved = document_file.with_name(self.current+'.xml')
        moved.write_bytes(document_file.read_bytes().replace(self.former.encode(), self.current.encode())
                          .replace(b'>AddressedCode<', b'>RenamedAddressedCode<'))
        document_file.unlink()
        path = model.working/self.relative
        forms = path.with_suffix('')/'Forms'
        (forms/self.former_form).rename(forms/self.current_form)
        original_form = forms/(self.former_form+'.xml')
        new_form = forms/(self.current_form+'.xml')
        new_form.write_bytes(original_form.read_bytes().replace(f'>{self.former_form}<'.encode(), f'>{self.current_form}<'.encode()))
        original_form.unlink()
        source = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(source)
        registration = tree[0].find(Q+'ChildObjects/'+Q+'Form')
        self.assertEqual(registration.text, self.former_form)
        registration.text = self.current_form
        path.write_text(xml_namespaces.render(tree, source, scopes), encoding='utf-8')
        if change_commands:
            set_property(path, 'UseStandardCommands', 'false')
        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(document, packet)
        self.assertIn(form, packet)
        self.assertEqual(dto['projected_reference_files'], [self.relative])
        self.assert_references(model.image[owner], owner, field, form)
        self.assertEqual(external_versions(model.objects[form][0][11])[stream], version)
        self.assertEqual(owner in packet, change_commands)
        if not change_commands:
            self.assertEqual(model.image[owner], before)
        self.assert_xml(path.read_bytes(), edited=change_commands)
        self.assert_xml((Path(model.basis['baseline_directory'])/self.relative).read_bytes(), edited=change_commands)
        return model

    def test_complete_reuses_native_criterion_after_renames(self):
        self.complete_rename(change_commands=False)

    def test_complete_projects_edited_criterion(self):
        self.complete_rename(change_commands=True)

    def test_partial_and_addressed_project_criterion_and_keep_explicit_path(self):
        from test_partial_rename import PartialRenameTests

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        document, _, field, alternate, owner, form = self.seed(case.working, model.model.fixture.clone,
                                                                model.model.add_owned_form)
        model.model.advance(*model.model.prepare())
        self.assert_references(case.image[owner], owner, field, form)
        _, moved = model.rename(document, self.current)
        moved.write_bytes(moved.read_bytes().replace(b'>AddressedCode<', b'>RenamedAddressedCode<'))
        _, renamed_form = model.rename(form, self.current_form)
        criterion_file = case.working/self.relative
        set_property(criterion_file, 'UseStandardCommands', 'false')
        original = criterion_file.read_bytes()
        selected = [case.working/'Configuration.xml', moved, criterion_file, renamed_form,
                    *[path for path in renamed_form.with_suffix('').rglob('*') if path.is_file()]]
        addressed = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        sent = packet_objects(addressed)
        self.assert_references(sent[owner][1], owner, field, form)
        self.assert_xml(addressed['target_files'][self.relative], edited=True)
        self.assertNotIn(form+'.0', sent[form][2])
        self.assertEqual(criterion_file.read_bytes(), original)

        alternate_ref = f'Document.{self.current}.Attribute.AlternateCode'.encode()
        criterion_file.write_bytes(original.replace(f'Document.{self.former}.Attribute.AddressedCode'.encode(), alternate_ref))
        explicit = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        self.assertIn(alternate_ref, explicit['target_files'][self.relative])
        self.assert_references(packet_objects(explicit)[owner][1], owner, alternate, form)
        criterion_file.write_bytes(original)

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assert_references(sent[owner][1], owner, field, form)
        self.assertEqual(set(compiled['projected_reference_files']), {self.relative})
        model.model.advance(dto, compiled)
        self.assert_xml(criterion_file.read_bytes(), edited=True)


class ExternalDefaultFormSelectorTests(unittest.TestCase):
    def test_rebinding_rejects_a_different_native_default(self):
        from crs_tools.metadata.forms.native_form_roles import rebind_default_forms

        scenario=native_fixture('native_external_default_form_replacement')
        stale=scenario['other_default']
        body=stale['body'].encode('utf-8-sig' if stale['bom'] else 'utf-8')
        with self.assertRaisesRegex(ValueError,'Native default form differs from the verified source: DefaultListForm'):
            rebind_default_forms(body,'Cube',scenario['owner'],
                                 {'DefaultListForm':(scenario['before'],scenario['after'])})

    def test_owner_comparison_distinguishes_rename_from_reassignment(self):
        from crs_tools.changes.external_form_creation import compare_owner_xml

        target=native_fixture('native_external_standalone_form_moves')['simple']
        path=target['path']
        reference='ExternalDataSource.CRSFormExternalSourceRenamed.Cube.CRSFormCubeRenamed.Form.'
        node=E.fromstring(base64.b64decode(target['target_files'][path]))
        selector=node.find(f'{Q}Cube/{Q}Properties/{Q}DefaultListForm')
        forms=node.find(f'{Q}Cube/{Q}ChildObjects')
        moved=forms.find(Q+'Form')
        E.SubElement(forms,Q+'Form').text='AnotherForm'
        moved.text='ProbeForm'
        selector.text=reference+'ProbeForm'
        original=E.tostring(node)
        name=target['form_name']
        moved.text=name
        name_changes={'ProbeForm':name}
        for value,same in ((reference+name,True),(reference+'AnotherForm',False),
                           ('',False),(reference.replace('CRSFormCubeRenamed','AnotherCube')+name,False)):
            with self.subTest(value=value):
                selector.text=value
                equal,_,_,_=compare_owner_xml(path,original,E.tostring(node),name_changes)
                self.assertEqual(equal,same)
        selector.text=reference+'ProbeForm'
        forms.findall(Q+'Form')[1].text='ProbeForm'
        name_changes['AnotherForm']='ProbeForm'
        for projected in (False,True):
            equal,_,_,_=compare_owner_xml(path,original,E.tostring(node),name_changes,projected=projected)
            self.assertFalse(equal)

    def test_owner_comparison_keeps_partial_reassignment_visible(self):
        from crs_tools.changes.external_form_creation import compare_owner_xml,default_form_names

        scenario=native_fixture('native_external_owner_default_forms')
        counts={'Table':4,'Cube':2,'DimensionTable':3}
        for owner,entry in scenario['replacement']['owners'].items():
            path,kind=entry['path'],entry['kind']
            rename=scenario['rename'][owner]
            old,new='ProbeForm',rename['form_name']
            desired=base64.b64decode(rename['target_files'][path])
            original=desired.replace(new.encode(),old.encode())
            aliases={old:new}
            with self.subTest(kind=kind):
                refs=default_form_names(path,desired)
                self.assertEqual(len(refs),counts[kind])
                self.assertEqual(set(refs.values()),{new})
                equal,_,_,_=compare_owner_xml(path,original,desired,aliases)
                self.assertTrue(equal)
                node=E.fromstring(desired)
                node.find(f'{Q}{kind}/{Q}Properties/{Q}DefaultListForm').text=''
                for projected in (False,True):
                    equal,_,_,_=compare_owner_xml(path,original,E.tostring(node),aliases,projected=projected)
                    self.assertFalse(equal)


class ExternalFormIndexTests(unittest.TestCase):
    def test_index_restores_only_unedited_recovered_subsystem_bytes(self):
        from tempfile import TemporaryDirectory

        from crs_tools.exports.external_form_export import indexed_paths

        with TemporaryDirectory() as temporary:
            directory=Path(temporary)
            unchanged='Subsystems/Unchanged.xml'
            edited='Subsystems/Edited.xml'
            write(directory,unchanged,b'qualified')
            write(directory,edited,b'explicit edit')
            proof={name:(b'short',b'qualified') for name in (unchanged,edited)}
            with self.assertRaisesRegex(RuntimeError,'compiler failed'):
                with indexed_paths(directory,{},proof):
                    self.assertEqual((directory/unchanged).read_bytes(),b'short')
                    self.assertEqual((directory/edited).read_bytes(),b'explicit edit')
                    raise RuntimeError('compiler failed')
            self.assertEqual((directory/unchanged).read_bytes(),b'qualified')
            self.assertEqual((directory/edited).read_bytes(),b'explicit edit')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class FilterAndExternalSourcePreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def install_external_source_stub(self, source):
        tree, scopes = xml_namespaces.parse(source)
        oid = tree[0].get('uuid')
        name = tree[0].findtext(Q + 'Properties/' + Q + 'Name')
        path = f'ExternalDataSources/{name}.xml'
        children = tree[0].find(Q + 'ChildObjects')
        children[:] = []
        register(self.life.root_source(), 'ExternalDataSource', name)
        write(self.life.working, path, xml_namespaces.render(tree, source, scopes).encode())
        self.life.promote_locally(self.life.prepare())
        return oid, path

    def install_external_source_functions(self):
        oracle = native_fixture('native_external_source_functions')
        source = oracle['xml']
        functions = E.fromstring(source)[0].find(Q + 'ChildObjects')
        features = [node.get('uuid') for node in functions]
        body = oracle['body'].encode('utf-8-sig' if oracle['bom'] else 'utf-8')
        oid, path = self.install_external_source_stub(source)
        self.life.model.image[oid] = body
        self.life.case.objects[oid][0][13] = [native.atom(len(features)), *map(native.atom, features)]
        fixture_context = context(self.life.case.objects)
        self.life.case.fixture['context'] = self.life.case.sources['context'] = fixture_context
        return oid, path, body, features

    def test_create_and_edit_criterion_with_defined_type_set(self):
        from test_defined_types import DefinedTypePreparationTests, TYPE_ALIAS, TYPE_NAME

        life = self.life
        configuration = life.root_source()
        root = life.oid
        type_owner, type_id, value_id, oid = (str(uuid4()) for _ in range(4))
        type_xml = DefinedTypePreparationTests().type_xml(type_owner, type_id, value_id, 25)
        register(configuration, 'DefinedType', TYPE_NAME)
        write(life.working, f'DefinedTypes/{TYPE_NAME}.xml', type_xml)
        name = 'SelectionByDefinedType'
        raw, _ = declaration('FilterCriterion', name, oid, ('Manager', 'List'),
            f'<Type><v8:TypeSet>{TYPE_ALIAS}</v8:TypeSet><v8:Type>xs:boolean</v8:Type></Type>'
            '<UseStandardCommands>true</UseStandardCommands><Content/><DefaultForm/><AuxiliaryForm/>'
            '<ListPresentation/><ExtendedListPresentation/><Explanation/>')
        register(configuration, 'FilterCriterion', name)
        path = f'FilterCriteria/{name}.xml'
        write(life.working, path, raw)
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, type_owner, oid})
        self.assertIn(type_owner, native.metadata_relations(sent[oid][0][0][14]))
        self.assertIn(type_id.encode(), sent[oid][1])
        life.promote_locally(created)

        self.fixture.source_resource(oid, set())
        set_property(life.working / path, 'Comment', 'Updated selection with a defined type')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertIn(type_owner, native.metadata_relations(sent[oid][0][0][14]))
        self.assertIn(type_id.encode(), sent[oid][1])
        self.assertFalse(sent[oid][2])
        life.promote_locally(edited)
        view = self.fixture.source_resource(oid, set())
        node = E.fromstring((view.frozen / path).read_bytes())[0]
        fields = node.find(Q+'Properties/'+Q+'Type')
        core = '{'+xml_namespaces.CORE+'}'
        self.assertEqual(fields.findtext(core+'TypeSet'), TYPE_ALIAS)
        self.assertEqual(fields.findtext(core+'Type'), 'xs:boolean')
        self.assertEqual(node.findtext(Q+'Properties/'+Q+'Comment'), 'Updated selection with a defined type')

    def test_filter_changes_keep_generated_types_and_owned_form(self):
        life = self.life
        catalog, catalog_name = next((oid, native.val(rows[0][9])) for oid, rows in life.case.objects.items()
                                     if native.val(rows[0][2]) == metadata_identifiers.class_id('Catalog'))
        document, document_name = next((oid, native.val(rows[0][9])) for oid, rows in life.case.objects.items()
                                       if native.val(rows[0][2]) == metadata_identifiers.class_id('Document'))
        view = self.fixture.source_resource(document, set())
        document_file = life.working / view.data['objects'][document]['definition']['path']
        field = str(uuid4())
        life.model.path = document_file
        life.model.inline.add_attribute(field)
        source = document_file.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(source)
        node = next(node for node in tree.iter(Q + 'Attribute') if node.get('uuid') == field)
        node.set('xmlns:cfg', 'http://v8.1c.ru/8.1/data/enterprise/current-config')
        field_type = node.find(Q + 'Properties/' + Q + 'Type')
        field_type[:] = []
        E.SubElement(field_type, '{' + xml_namespaces.CORE + '}Type').text = f'cfg:CatalogRef.{catalog_name}'
        value = node.find(Q + 'Properties/' + Q + 'FillValue')
        value.attrib.clear()
        value.set('{http://www.w3.org/2001/XMLSchema-instance}nil', 'true')
        props = node.find(Q + 'Properties')
        props.remove(props.find(Q + 'Use'))
        document_file.write_text(xml_namespaces.render(tree, source, scopes), encoding='utf-8')
        life.promote_locally(life.prepare())

        configuration = life.root_source()
        root = life.oid
        kind, name = 'FilterCriterion', 'AddressedSelection'
        oid = str(uuid4())
        reference = f'Document.{document_name}.Attribute.InlineA'
        raw, identities = declaration(kind, name, oid, ('Manager', 'List'),
            f'<Type><v8:Type>cfg:CatalogRef.{catalog_name}</v8:Type></Type><UseStandardCommands>true</UseStandardCommands>'
            f'<Content><xr:Item xsi:type="xr:MDObjectRef">{reference}</xr:Item></Content>'
            '<DefaultForm/><AuxiliaryForm/><ListPresentation/><ExtendedListPresentation/><Explanation/>')
        path = f'FilterCriteria/{name}.xml'
        owner = write(life.working, path, raw)
        register(configuration, kind, name)
        form, _ = life.add_form('Selection', owner=owner)
        assignment = f'{kind}.{name}.Form.Selection'
        set_property(owner, 'DefaultForm', assignment)

        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, oid, form})
        self.assertIn(catalog, native.metadata_relations(sent[oid][0][0][14]))
        self.assertIn(form, native.metadata_relations(sent[oid][0][0][14]))
        for identity in identities:
            self.assertIn(identity.encode(), sent[oid][1])
        life.promote_locally(created)
        retained = {name: life.model.image[name] for name in (form, form + '.0', catalog, document)}

        # Native descriptors can omit the owner of the attribute named by Content.
        descriptor = life.case.objects[oid][0]
        relations = native.metadata_relations(descriptor[14])
        relations.pop(document, None)
        descriptor[14] = [native.atom(len(relations)), *map(native.atom, relations), *map(native.atom, relations.values())]
        life.case.fixture['context'] = life.case.sources['context'] = context(life.case.objects)

        life.calls.clear()
        self.fixture.source_resource(oid, set())
        self.assertIn(document, {key for keys, _ in life.calls for key in keys})
        life.calls.clear()
        set_property(life.working / path, 'UseStandardCommands', 'false')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertEqual(set(native.metadata_relations(sent[oid][0][0][14])) & {catalog, form}, {catalog, form})
        self.assertFalse(any(row['name'] == form + '.0' for _, streams in life.calls for row in streams))
        life.promote_locally(edited)
        self.assertEqual({name: life.model.image[name] for name in retained}, retained)
        view = self.fixture.source_resource(oid, set())
        node = E.fromstring((view.frozen / path).read_bytes())[0]
        props = node.find(Q + 'Properties')
        self.assertEqual(props.findtext(Q + 'DefaultForm'), assignment)
        self.assertEqual(props.findtext(Q + 'UseStandardCommands'), 'false')
        self.assertEqual(props.findtext(Q + 'Content/' + XR + 'Item'), reference)

        configuration = life.root_source()
        remove_registrations(configuration, (kind, name))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(set(deleted['removed_ids']), {oid, form})
        self.assertEqual(set(sent), {root})
        life.promote_locally(deleted)
        self.assertEqual(life.model.image[catalog], retained[catalog])

    def test_empty_external_source_preserves_generated_types_across_lock_mode_change(self):
        life = self.life
        configuration = life.root_source()
        root = life.oid
        kind, name = 'ExternalDataSource', 'AddressedExternal'
        oid = str(uuid4())
        path = f'ExternalDataSources/{name}.xml'
        raw, identities = declaration(kind, name, oid, ('Manager', 'TablesManager', 'CubesManager'),
                                      '<DataLockControlMode>Automatic</DataLockControlMode>')
        write(life.working, path, raw)
        register(configuration, kind, name)
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, oid})
        for identity in identities:
            self.assertIn(identity.encode(), sent[oid][1])
        life.promote_locally(created)

        self.fixture.source_resource(oid, set())
        set_property(life.working / path, 'DataLockControlMode', 'Managed')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        for identity in identities:
            self.assertIn(identity.encode(), sent[oid][1])
        life.promote_locally(edited)
        view = self.fixture.source_resource(oid, set())
        node = E.fromstring((view.frozen / path).read_bytes())[0]
        self.assertEqual(node.findtext(Q + 'Properties/' + Q + 'DataLockControlMode'), 'Managed')
        self.assertEqual({item.text for item in node.findall(Q + 'InternalInfo/' + XR + 'GeneratedType/*')}, identities)

        configuration = life.root_source()
        remove_registrations(configuration, (kind, name))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [oid])
        self.assertEqual(set(sent), {root})
        life.promote_locally(deleted)
        self.assertNotIn(oid, life.model.image)

    def test_external_source_adds_a_typed_function_from_xml(self):
        life = self.life
        configuration = life.root_source()
        kind, name = 'ExternalDataSource', 'AddressedWithFunction'
        raw, _ = declaration(kind, name, str(uuid4()), ('Manager', 'TablesManager', 'CubesManager'),
                             '<DataLockControlMode>Managed</DataLockControlMode>')
        function = (f'<ChildObjects><Function uuid="{uuid4()}"><Properties><Name>Probe</Name><Synonym/><Comment/>'
                    '<ReturnValue>true</ReturnValue><Type><v8:Type>xs:boolean</v8:Type></Type>'
                    '<ExpressionInDataSource>schema.probe()</ExpressionInDataSource></Properties></Function></ChildObjects>')
        write(life.working, f'ExternalDataSources/{name}.xml', raw.replace(b'<ChildObjects/>', function.encode()))
        register(configuration, kind, name)
        dto = life.prepare()
        oid, = dto['new_ids']
        self.assertIn(b'schema.probe()', packet_objects(dto)[oid][1])
        self.assertEqual(dto['review']['compiled_external_functions'][oid]['count'],1)

    def test_existing_external_source_can_keep_or_remove_its_native_functions(self):
        life = self.life
        oid, path, raw_body, features = self.install_external_source_functions()

        self.fixture.source_resource(oid, set())
        set_property(life.working / path, 'DataLockControlMode', 'AutomaticAndManaged')
        update = life.prepare()
        sent = packet_objects(update)
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])

        def block(body):
            text = body.decode('utf-8-sig')
            node = native.Parser(text).documents()[0][4]
            return text[node.start:node.end]

        self.assertEqual(block(sent[oid][1]), block(raw_body))
        self.assertEqual(update['review']['compilation_context']['native_functions'][oid]['count'], len(features))
        life.promote_locally(update)
        saved = self.fixture.source_resource(oid, set())
        xml = (saved.frozen / path).read_bytes()
        props = E.fromstring(xml)[0].find(Q + 'Properties')
        self.assertEqual(props.findtext(Q + 'DataLockControlMode'), 'AutomaticAndManaged')

        text = xml.decode('utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        self.assertEqual([node.get('uuid') for node in children], features)
        children[0].find(Q + 'Properties/' + Q + 'ExpressionInDataSource').text = 'schema.changed()'
        write(life.working, path, xml_namespaces.render(tree, text, scopes).encode())
        edited = life.prepare()
        self.assertIn(b'schema.changed()', packet_objects(edited)[oid][1])
        self.assertNotIn(oid, edited['review']['compilation_context'].get('native_functions', {}))
        self.assertEqual(edited['review']['compiled_external_functions'][oid]['count'],len(features))

        removed=children[2].get('uuid')
        children.remove(children[2])
        added=deepcopy(children[0])
        new_id=str(uuid4())
        added.set('uuid',new_id)
        added.find(Q+'Properties/'+Q+'Name').text='NewFunction'
        children[:]=[children[1],added,children[0],*children[2:]]
        write(life.working,path,xml_namespaces.render(tree,text,scopes).encode())
        reordered=packet_objects(life.prepare())
        members=[[node.get('uuid'),node.findtext(Q+'Properties/'+Q+'Name')] for node in children]
        native_external_functions.external_function_bytes(reordered[oid][1],oid,members)
        self.assertIn(new_id.encode(),reordered[oid][1])
        self.assertNotIn(removed.encode(),reordered[oid][1])

        # An empty collection can be compiled using the stock descriptor codec.
        children[:] = []
        write(life.working, path, xml_namespaces.render(tree, text, scopes).encode())
        cleared = life.prepare()
        body = packet_objects(cleared)[oid][1]
        for feature in features:
            self.assertNotIn(feature.encode(), body)
        self.assertNotIn(oid, cleared['review']['compilation_context'].get('native_functions', {}))

    def test_addressed_external_function_donor_edits_and_recreates_the_source(self):
        from crs_tools.changes import bootstrap_context
        from crs_tools.cache import repository_cache
        from test_agent_addressed_sources import AddressedAgentSourceTests

        life = self.life
        oid, path, original, _ = self.install_external_source_functions()
        root = life.oid
        _, rows, _ = repository_cache.inventory(context(life.case.objects))
        image = dict(life.model.image)
        image['versions'] = repository_cache.service_versions(image, rows)
        old = life.case.work/'old-functions.cf'
        donor = life.case.work/'updated-functions.cf'
        cf_records.write_cf(old,image)
        changed = original.replace(b'schema.function_0(',b'schema.crs_changed(')
        self.assertNotEqual(changed,original)
        cf_records.replace_records(old,donor,{oid:changed})

        self.fixture.source_resource(oid,set())
        target = life.working/path
        target.write_bytes(target.read_bytes().replace(b'schema.function_0(',b'schema.crs_changed('))
        set_property(target,'DataLockControlMode','AutomaticAndManaged')
        desired = target.read_bytes()
        life.request['resource_cf'] = str(old)
        with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
            life.prepare()
        life.request['resource_cf'] = str(donor)
        dto = life.prepare()
        sent = packet_objects(dto)
        self.assertEqual(set(sent),{oid})
        self.assertEqual(sent[oid][2],{})
        members, _ = bootstrap_context.external_function_declarations(desired,oid)
        expected = native_external_functions.external_function_bytes(changed,oid,members)
        self.assertEqual(native_external_functions.external_function_bytes(sent[oid][1],oid,members),expected)
        self.assertEqual(dto['review']['supplied_external_functions'][oid]['count'],len(members))
        api = AddressedAgentSourceTests()
        api.life = life
        prepared,saved,streams = api.invoke(mcp_call=True,resource_cf=str(donor))
        self.assertEqual(saved['packet']['changed_ids'],[oid])
        self.assertEqual(streams,set())
        self.assertEqual(prepared['plan']['supplied_external_functions'],dto['review']['supplied_external_functions'])
        life.request.pop('resource_cf')
        compiled = life.prepare()
        self.assertEqual(packet_objects(compiled)[oid][1],sent[oid][1])
        self.assertEqual(compiled['review']['compiled_external_functions'],dto['review']['supplied_external_functions'])
        life.promote_locally(dto)

        configuration = life.root_source()
        remove_registrations(configuration,('ExternalDataSource',Path(path).stem))
        life.promote_locally(life.prepare())
        configuration = life.root_source()
        register(configuration,'ExternalDataSource',Path(path).stem)
        write(life.working,path,desired)
        unregistered = life.case.work/'unregistered-functions.cf'
        cf_records.replace_records(donor,unregistered,{root:life.model.image[root]})
        life.request['resource_cf'] = str(unregistered)
        with self.assertRaisesRegex(ValueError,'did not register'):
            life.prepare()
        life.request['resource_cf'] = str(donor)
        recreated = life.prepare()
        self.assertEqual(recreated['new_ids'],[oid])
        self.assertEqual(set(packet_objects(recreated)),{root,oid})
        self.assertEqual(native_external_functions.external_function_bytes(packet_objects(recreated)[oid][1],oid,members),expected)

        life.request.pop('resource_cf')
        compiled = life.prepare()
        self.assertEqual(compiled['new_ids'],[oid])
        self.assertEqual(native_external_functions.external_function_bytes(packet_objects(compiled)[oid][1],oid,members),expected)
        peer,_,records,originals=self.install_external_source_tree()
        configuration=life.root_source()
        configuration.unlink()
        cls=metadata_identifiers.class_id('ExternalDataSource')
        _, root_groups, _=native_collections.groups(life.model.image[root],root,'Configuration',life.request['platform'])
        before=root_groups[cls]
        registration=life.working/'Configuration.Children.json'
        registration.write_text(json.dumps(dict(schema=1,collections={
            'ExternalDataSource':dict(before=before,after=[oid,*before])})),encoding='utf-8')
        write(life.working,path,desired)
        life.request['resource_cf']=str(donor)
        life.calls.clear()
        recreated=life.prepare()
        sent=packet_objects(recreated)
        self.assertEqual(recreated['new_ids'],[oid])
        self.assertEqual(native_external_functions.external_function_bytes(sent[oid][1],oid,members),expected)
        self.assertEqual(sent[peer][1:],(originals[peer],{}))
        self.assertFalse((set(records)-{peer})&sent.keys())
        self.assertTrue(all(not streams and not (set(records)-{peer})&set(ids) for ids,streams in life.calls))
        _, groups, _=native_collections.groups(sent[root][1],root,'Configuration',life.request['platform'])
        self.assertEqual(groups[cls],[oid,*before])

    def test_function_return_type_binds_to_the_existing_catalog(self):
        from crs_tools.changes import bootstrap_context
        from crs_tools.changes import metadata_type_references
        from crs_tools.workspace import repository_baseline
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_resources import PartialResourceFamilyTests

        oid,path,_,_=self.install_external_source_functions()
        life=self.life
        catalog,name=next((key,native.val(row[0][9])) for key,row in life.case.objects.items()
                          if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.fixture.source_resource(oid,set())
        target=life.working/path
        text=target.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        props=tree[0].find(Q+'ChildObjects/'+Q+'Function/'+Q+'Properties')
        props.find(Q+'ReturnValue').text='true'
        type_node=props.find(Q+'Type')
        type_node.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        E.SubElement(type_node,'{'+xml_namespaces.CORE+'}Type').text='cfg:CatalogRef.'+name
        desired=xml_namespaces.render(tree,text,scopes).encode()
        target.write_bytes(desired)
        packet=life.prepare()
        sent=packet_objects(packet)
        self.assertEqual(set(sent),{oid})
        dependencies=native.metadata_relations(sent[oid][0][0][14])
        self.assertIn(catalog,dependencies)
        self.assertTrue(metadata_type_references.type_ids(native.Parser(sent[oid][1].decode('utf-8-sig')).documents()))
        members,_=bootstrap_context.external_function_declarations(desired,oid)
        expected=native_external_functions.external_function_signature(
            native_external_functions.describe_external_functions(sent[oid][1],oid,members))

        partial=PartialResourceFamilyTests()
        partial.life=life
        partial.initialize(oid)
        (partial.working/path).write_bytes(desired)
        prepared,_=partial.prepare(compiler='ibcmd-bootstrap-metadata')
        partial_sent=packet_objects(prepared)
        self.assertIn(catalog,native.metadata_relations(partial_sent[oid][0][0][14]))
        native_external_functions.verify_external_functions(partial_sent[oid][1],oid,members,expected)

        identity,=metadata_type_references.type_ids(native.Parser(sent[oid][1].decode('utf-8-sig')).documents())
        typed=type_node.find('{'+xml_namespaces.CORE+'}Type')
        typed.tag='{'+xml_namespaces.CORE+'}TypeId'
        typed.text=identity
        tree[0].find(Q+'Properties/'+Q+'DataLockControlMode').text='AutomaticAndManaged'
        legacy=xml_namespaces.render(tree,text,scopes).encode()
        (partial.working/path).write_bytes(legacy)
        prepared,compiled=partial.prepare(compiler='ibcmd-bootstrap-metadata')
        legacy_sent=packet_objects(prepared)
        self.assertEqual(native.metadata_relations(legacy_sent[oid][0][0][14]),
                         native.metadata_relations(partial_sent[oid][0][0][14]))
        self.assertEqual(compiled['verified_return_types'],{oid:{identity:'cfg:CatalogRef.'+name}})
        native_external_functions.verify_external_functions(legacy_sent[oid][1],oid,members,expected)

        from crs_tools.build import partial_preparation
        from crs_tools.cache import repository_cache
        review_file=Path(compiled['review_file'])
        review=json.loads(review_file.read_bytes())
        review['verified_return_types'][oid][identity]='cfg:CatalogObject.'+name
        review_file.write_text(json.dumps(review),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'return type differs from its verified provider'):
            partial_preparation.prepare(partial.preparation_request(review_file,repository_cache.digest(review_file.read_bytes())))

        complete=CompleteStandaloneTests()
        complete.objects=deepcopy(life.case.objects)
        complete.cache=partial.cache
        complete.executable=life.request['executable']
        state,_=partial.cache.load_state()
        complete.basis=repository_baseline.initialize(dict(cache_directory=str(partial.cache.directory),
            generation=state['generation'],executable=complete.executable,
            working_directory=str(life.case.work/'complete-function-with-reference')))
        complete.working=Path(complete.basis['working_directory'])
        (complete.working/path).write_bytes(desired)
        _,complete_sent=complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(complete_sent),{oid})
        self.assertIn(catalog,native.metadata_relations(complete_sent[oid][0][0][14]))
        native_external_functions.verify_external_functions(complete_sent[oid][1],oid,members,expected)

        life.promote_locally(packet)
        target.write_bytes(legacy)
        addressed=packet_objects(life.prepare())
        native_external_functions.verify_external_functions(addressed[oid][1],oid,members,expected)
        (complete.working/path).write_bytes(legacy)
        _,complete_sent=complete.prepare_and_advance(direct_cache=True)
        native_external_functions.verify_external_functions(complete_sent[oid][1],oid,members,expected)

    def test_external_source_functions_survive_partial_basis_and_review_is_rechecked(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.build import partial_preparation
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        oid, path, body, features = self.install_external_source_functions()
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        set_property(partial.working / path, 'DataLockControlMode', 'AutomaticAndManaged')
        dto, compiled = partial.prepare(compiler='ibcmd-bootstrap-metadata')
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        block = native_external_functions.external_function_block(body, oid, len(features))[1]
        original = body.decode('utf-8-sig')[block.start:block.end]
        final_text, final_block = native_external_functions.external_function_block(sent[oid][1], oid, len(features))
        self.assertEqual(final_text[final_block.start:final_block.end], original)
        review_file = Path(compiled['review_file'])
        review, review_hash = commit_artifacts.read_document(review_file)
        self.assertEqual(review_hash, compiled['review_sha256'])
        proof = review['compilation_context']['external_source_functions'][oid]
        self.assertEqual(proof['count'], len(features))
        self.assertEqual(proof['sha256'], repository_cache.digest(original.encode('utf-8')))
        request = partial.preparation_request(review_file,review_hash)
        changed_review = deepcopy(review)
        changed_review['compilation_context']['external_source_functions'][oid]['sha256'] = '0' * 64
        review_file.write_text(json.dumps(changed_review, ensure_ascii=False), encoding='utf-8')
        request['review_sha256'] = repository_cache.digest(review_file.read_bytes())
        with self.assertRaisesRegex(ValueError, 'context differs from verified declarations'):
            partial_preparation.prepare(request)

        compiled_cf = Path(compiled['compiled_cf'])
        tampered = cf_records.read_records(compiled_cf, {oid})[oid]
        text, part = native_external_functions.external_function_block(tampered, oid, len(features))
        # A lexical change preserves the parsed functions and still changes the trusted native block.
        edit = splice(tampered, text, [(part.start + 1, part.start + 1, ' ')])
        replacement = compiled_cf.with_suffix('.tampered.cf')
        cf_records.replace_records(compiled_cf, replacement, {oid: edit})
        replacement.replace(compiled_cf)
        review['compiled_cf_sha256'] = repository_cache.digest(compiled_cf.read_bytes())
        review_file.write_text(json.dumps(review, ensure_ascii=False), encoding='utf-8')
        request['review_sha256'] = repository_cache.digest(review_file.read_bytes())
        with self.assertRaisesRegex(ValueError, 'function block differs from its verified source bytes'):
            partial_preparation.prepare(request)

    def test_partial_basis_accepts_compiled_external_functions(self):
        from crs_tools.changes import bootstrap_context
        from crs_tools.build import partial_preparation
        from crs_tools.cache import repository_cache
        from crs_tools.changes.root_registration_edits import PLAN_FILE
        from test_partial_resources import PartialResourceFamilyTests

        life = self.life
        oid, path, body, _ = self.install_external_source_functions()
        partial = PartialResourceFamilyTests()
        partial.life = life
        partial.initialize(oid)
        root = partial.state['root_id']
        _, stale = partial.cache.load_state()
        donor = life.case.work / 'partial-function-donor.cf'
        changed = body.replace(b'schema.function_0(', b'schema.crs_changed(')
        self.assertNotEqual(changed, body)
        cf_records.replace_records(stale, donor, {oid: changed})
        target = partial.working / path
        target.write_bytes(target.read_bytes().replace(b'schema.function_0(', b'schema.crs_changed('))
        set_property(target, 'DataLockControlMode', 'AutomaticAndManaged')
        desired = target.read_bytes()
        with self.assertRaisesRegex(ValueError, 'ExternalDataSources/'):
            partial.prepare(stored=True, resource_cf=str(stale))
        members, _ = bootstrap_context.external_function_declarations(desired, oid)
        proof = native_external_functions.external_function_signature(native_external_functions.describe_external_functions(changed, oid, members))
        compiled_only,_ = partial.prepare(compiler='ibcmd-bootstrap-metadata')
        native_external_functions.verify_external_functions(packet_objects(compiled_only)[oid][1], oid, members, proof)
        language, = (key for key, row in partial.coverage['objects'].items()
                     if (row['definition'] or {}).get('kind') == 'Language')
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'], object_ids=[language]))
        language_path = partial.coverage['objects'][language]['definition']['path']
        set_property(partial.working / language_path, 'Comment', 'Changed alongside external functions')
        dto, compiled = partial.prepare(stored=True, resource_cf=str(donor))
        self.assertEqual(dto['review']['supplied_external_functions'], {oid: proof})
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid, language})
        self.assertFalse(sent[oid][2])
        native_external_functions.verify_external_functions(sent[oid][1], oid, members, proof)

        review_file = Path(compiled['review_file'])
        review = json.loads(review_file.read_text(encoding='utf-8'))
        for row in (review['supplied_external_functions'][oid],
                    review['compilation_context']['external_source_functions'][oid]):
            row['sha256'] = '0' * 64
        review_file.write_text(json.dumps(review), encoding='utf-8')
        request = partial.preparation_request(review_file,repository_cache.digest(review_file.read_bytes()))
        with self.assertRaisesRegex(ValueError, 'function block differs from its verified source bytes'):
            partial_preparation.prepare(request)

        remove_registrations(life.root_source(), ('ExternalDataSource', Path(path).stem))
        life.promote_locally(life.prepare())
        peer, _, _, _ = self.install_external_source_tree()
        cls = metadata_identifiers.class_id('ExternalDataSource')
        for opaque in (False, True):
            with self.subTest(opaque_root=opaque):
                if opaque:
                    self.hide_declarations(root)
                partial.initialize(root, working_name=f'partial-create-source-with-functions-{opaque}')
                if opaque:
                    self.assertIsNone(partial.coverage['objects'][root]['definition'])
                    registration = partial.working / PLAN_FILE
                    registration.write_text(json.dumps(dict(schema=1, collections={
                        'ExternalDataSource': dict(before=[peer], after=[peer, oid])})), encoding='utf-8')
                else:
                    register(partial.working / 'Configuration.xml', 'ExternalDataSource', Path(path).stem)
                write(partial.working, path, desired)
                created, _ = partial.prepare(stored=True, resource_cf=str(donor))
                self.assertEqual(created['new_ids'], [oid])
                self.assertEqual(created['review']['supplied_external_functions'], {oid: proof})
                sent = packet_objects(created)
                self.assertEqual(set(sent), {root, oid})
                native_external_functions.verify_external_functions(sent[oid][1], oid, members, proof)
                _, groups, _ = native_collections.groups(sent[root][1], root, 'Configuration', life.request['platform'])
                self.assertEqual(groups[cls], [peer, oid])
                created,_=partial.prepare(stored=True)
                self.assertEqual(created['new_ids'],[oid])
                native_external_functions.verify_external_functions(packet_objects(created)[oid][1],oid,members,proof)

    def test_external_source_functions_survive_complete_basis_and_local_readback(self):
        from crs_tools.workspace import repository_baseline
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_resources import PartialResourceFamilyTests

        oid, path, body, features = self.install_external_source_functions()
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        complete = CompleteStandaloneTests()
        complete.objects = deepcopy(self.life.case.objects)
        complete.cache = partial.cache
        complete.executable = self.life.request['executable']
        state, _ = partial.cache.load_state()
        complete.basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(partial.cache.directory),
            generation=state['generation'], executable=complete.executable,
            working_directory=str(self.life.case.work / 'complete-external-source')))
        complete.working = Path(complete.basis['working_directory'])
        set_property(complete.working / path, 'DataLockControlMode', 'AutomaticAndManaged')
        dto, sent = complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'], [oid])
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        original, left = native_external_functions.external_function_block(body, oid, len(features))
        final, right = native_external_functions.external_function_block(sent[oid][1], oid, len(features))
        self.assertEqual(final[right.start:right.end], original[left.start:left.end])
        exported = E.parse(Path(complete.basis['baseline_directory']) / path).getroot()[0]
        self.assertEqual(exported.findtext(Q + 'Properties/' + Q + 'DataLockControlMode'), 'AutomaticAndManaged')
        self.assertEqual([node.get('uuid') for node in exported.findall(Q + 'ChildObjects/' + Q + 'Function')], features)

        from crs_tools.changes import bootstrap_context
        from crs_tools.changes import xml_compare

        _, stale = complete.cache.load_state()
        donor = self.life.case.work / 'complete-function-donor.cf'
        changed = body.replace(b'schema.function_0(', b'schema.crs_changed(')
        self.assertNotEqual(changed, body)
        cf_records.replace_records(stale, donor, {oid: changed})
        source = complete.working / path
        source.write_bytes(source.read_bytes().replace(b'schema.function_0(', b'schema.crs_changed('))
        desired = source.read_bytes()
        root = complete.working / 'Configuration.xml'
        set_property(root, 'Comment', 'Requested with external functions')
        with self.assertRaisesRegex(ValueError, 'ExternalDataSources/'):
            complete.prepare_and_advance(direct_cache=True, resource_cf=stale)
        members, _ = bootstrap_context.external_function_declarations(desired, oid)
        expected = native_external_functions.describe_external_functions(changed, oid, members)
        dto, sent = complete.prepare_and_advance(direct_cache=True, resource_cf=donor)
        self.assertEqual(set(sent), {oid, partial.state['root_id']})
        proof = native_external_functions.external_function_signature(expected)
        self.assertEqual(dto['supplied_external_functions'], {oid: proof})
        native_external_functions.verify_external_functions(sent[oid][1], oid, members, proof)
        self.assertFalse(sent[oid][2])
        verified = Path(complete.basis['baseline_directory'])
        self.assertTrue(xml_compare.file_equal(path, desired, (verified / path).read_bytes()))
        self.assertEqual(E.parse(verified / 'Configuration.xml').getroot()[0].findtext(Q+'Properties/'+Q+'Comment'),
                         'Requested with external functions')

        source.write_bytes(desired.replace(b'schema.crs_changed(',b'schema.function_0('))
        compiled,sent=complete.prepare_and_advance(direct_cache=True)
        restored=native_external_functions.describe_external_functions(body,oid,members)
        recovered=native_external_functions.external_function_signature(restored)
        self.assertEqual(compiled['compiled_external_functions'],{oid:recovered})
        native_external_functions.verify_external_functions(sent[oid][1],oid,members,recovered)
        self.assertEqual(set(sent),{oid})

        remove_registrations(root, ('ExternalDataSource', Path(path).stem))
        source.unlink()
        removed, _ = complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(removed['removed_ids'], [oid])
        register(root, 'ExternalDataSource', Path(path).stem)
        write(complete.working, path, desired)
        recreated, sent = complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(recreated['new_ids'], [oid])
        self.assertEqual(set(sent), {oid, partial.state['root_id']})
        self.assertEqual(recreated['compiled_external_functions'], dto['supplied_external_functions'])
        native_external_functions.verify_external_functions(sent[oid][1], oid, members, recreated['compiled_external_functions'][oid])

    def test_partial_basis_preserves_functions_in_the_same_packet_as_a_new_constant(self):
        from test_partial_resources import PartialResourceFamilyTests

        oid, path, body, features = self.install_external_source_functions()
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        root = partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'], object_ids=[root]))
        set_property(partial.working / path, 'DataLockControlMode', 'AutomaticAndManaged')
        new_id = str(uuid4())
        name = 'CRSAlongsideExternalSource'
        fixture_path = Path(__file__).with_name('fixtures') / 'ibcmd_document/target/Constants/CRSAPI_XML851Constant.xml'
        source = fixture_path.read_text(encoding='utf-8-sig').replace('CRSAPI_XML851Constant', name)
        tree, scopes = xml_namespaces.parse(source)
        tree[0].set('uuid', new_id)
        for element in tree[0].find(Q + 'InternalInfo').iter():
            if element.tag in (XR + 'TypeId', XR + 'ValueId'):
                element.text = str(uuid4())
        constant = xml_namespaces.render(tree, source, scopes).encode('utf-8')
        register(partial.working / 'Configuration.xml', 'Constant', name)
        write(partial.working, f'Constants/{name}.xml', constant)
        dto, compiled = partial.prepare(stored=True)
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid, new_id, root})
        self.assertEqual(dto['new_ids'], [new_id])
        self.assertEqual(set(dto['changed_ids']), {oid, root})
        self.assertFalse(sent[oid][2])
        original, left = native_external_functions.external_function_block(body, oid, len(features))
        final, right = native_external_functions.external_function_block(sent[oid][1], oid, len(features))
        self.assertEqual(final[right.start:right.end], original[left.start:left.end])
        self.assertEqual(compiled['compilation_context']['external_source_functions'][oid]['count'], len(features))

    def install_external_source_tree(self, *, overrides=None):
        life = self.life
        oracle = native_fixture('native_external_source_tree')
        oid, path = self.install_external_source_stub(oracle['xml'])
        root = life.oid
        records = oracle['records'] | (overrides or {})
        positions = {child: index for row in records.values() for children in row['children'].values()
                     for index, child in enumerate(children)}
        def descriptor_path(key):
            row = records[key]
            prefix = '' if key == oid else descriptor_path(row['parent_id'])
            return prefix+row['class_id']+'.'+row['name']

        originals = {}
        for key, row in records.items():
            parent = root if key == oid else row['parent_id']
            streams = {name: base64.b64decode(raw) for name, raw in row['streams'].items()}
            payload = row['body'].encode('utf-8-sig' if row['bom'] else 'utf-8')
            life.model.image.update({key: payload, **streams})
            originals.update({key: payload, **streams})
            descriptor = life.case.objects.get(key) or docs(key, parent, streams={name: str(uuid4()) for name in streams})
            m = descriptor[0]
            m[2], m[9] = native.atom(row['class_id']), native.atom(row['name'], True)
            m[15] = native.atom(descriptor_path(key), True)
            if key != oid:
                m[10] = native.atom(positions[key])
            m[12] = [native.atom(len(row['children']))] + [
                list(map(native.atom, (cls, len(children), *children))) for cls, children in row['children'].items()]
            m[13] = list(map(native.atom, (len(row['features']), *row['features'])))
            related = {parent, *(child for children in row['children'].values() for child in children)}
            m[14] = list(map(native.atom, (len(related), *sorted(related), *([1] * len(related)))))
            life.case.objects[key] = descriptor
        life.case.fixture['context'] = life.case.sources['context'] = context(life.case.objects)
        return oid, path, records, originals

    def test_external_source_with_existing_tables_and_cubes_changes_only_owner(self):
        life = self.life
        oid, path, records, originals = self.install_external_source_tree()
        self.fixture.source_resource(oid, set())
        tree = E.fromstring((life.working / path).read_bytes())[0]
        prior = [(node.tag, node.text) for node in tree.find(Q + 'ChildObjects')]
        self.assertEqual(len(prior), 7)
        mode = tree.findtext(Q + 'Properties/' + Q + 'DataLockControlMode')
        target_mode = 'Managed' if mode != 'Managed' else 'Automatic'
        set_property(life.working / path, 'DataLockControlMode', target_mode)
        life.calls.clear()
        update = life.prepare()
        sent = packet_objects(update)
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        self.assertFalse(any(streams for _, streams in life.calls))
        expected = {key: row['class_id'] for key, row in records.items() if row['parent_id'] == oid}
        proof = native_collections.verify(originals[oid], sent[oid][1], oid, 'ExternalDataSource',
                                          life.request['platform'], expected)
        self.assertEqual(proof, update['review']['compilation_context']['native_collections'][oid])
        life.promote_locally(update)
        self.assertEqual({key: life.model.image[key] for key in originals if key != oid},
                         {key: raw for key, raw in originals.items() if key != oid})
        view = self.fixture.source_resource(oid, set())
        tree = E.fromstring((view.frozen / path).read_bytes())[0]
        self.assertEqual([(node.tag, node.text) for node in tree.find(Q + 'ChildObjects')], prior)
        self.assertEqual(tree.findtext(Q + 'Properties/' + Q + 'DataLockControlMode'), target_mode)

    def external_field_cf(self):
        return self.external_body_cf('native_external_table_fields','native-external-fields.cf')

    def external_body_cf(self, fixture, filename):
        from crs_tools.cache import repository_cache

        life = self.life
        captured = native_fixture(fixture)
        root, rows, _ = repository_cache.inventory(life.case.sources['context'])
        image = dict(life.model.image)
        bodies = {key:base64.b64decode(row['body']) for key,row in captured.items()}
        versions = {key:row['version'] for key,row in captured.items()}
        image.update(bodies)
        image['root'] = ('\ufeff{2,'+root+',}').encode('utf-8')
        stamps = repository_cache.service_versions(image,rows)
        image['versions'] = repository_cache.version_bytes(repository_cache.versions(stamps)|versions)
        donor = life.case.work/filename
        cf_records.write_cf(donor,image)
        return donor,bodies

    def edit_external_cube(self, working):
        captured=native_fixture('native_external_cube_properties')
        oid,=captured
        path=captured[oid]['path']
        write(working,path,base64.b64decode(captured[oid]['xml']))
        donor,bodies=self.external_body_cf('native_external_cube_properties','native-external-cube.cf')
        return oid,donor,bodies[oid]

    def verify_external_cube_packet(self, entry, oid, records, body):
        from crs_tools.repository import metadata_context

        docs,actual,streams=entry
        self.assertEqual(actual,body)
        self.assertIn(b'NativeMappedCube',actual)
        native_children={cls:children for cls,children in records[oid]['children'].items() if children}
        self.assertEqual(metadata_context.child_groups(docs[0]),native_children)
        self.assertFalse(streams)

    def test_addressed_external_cube_keeps_dimension_and_form(self):
        from test_agent_addressed_sources import AddressedAgentSourceTests

        _,_,records,_=self.install_external_source_tree()
        life=self.life
        oid,=native_fixture('native_external_cube_properties')
        self.fixture.source_resource(oid,set())
        _,donor,body=self.edit_external_cube(life.working)
        child=next(key for key,row in records.items()
                   if row['parent_id']==oid and row['class_id']==metadata_identifiers.class_id('DimensionTable'))
        missing=native_collections.project_members(body,oid,'Cube',life.request['platform'],records.keys()-{child})
        bad=life.case.work/'external-cube-missing-dimension.cf'
        cf_records.replace_records(donor,bad,{oid:missing})
        life.request['resource_cf']=str(bad)
        with self.assertRaisesRegex(ValueError,'Preserved native collection bytes differ'):
            life.prepare()
        life.request['resource_cf']=str(donor)
        agent=AddressedAgentSourceTests()
        agent.life=life
        result,saved,streams=agent.invoke(mcp_call=True,resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[oid])
        self.assertFalse(streams)
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(saved['packet'],data=data))
        self.assertEqual(set(sent),{oid})
        self.verify_external_cube_packet(sent[oid],oid,records,body)

    def test_partial_external_cube_body_from_native_cf(self):
        self.verify_partial_cube_body(mixed=False)

    def test_partial_external_cube_body_with_new_catalog(self):
        self.verify_partial_cube_body(mixed=True)

    def verify_partial_cube_body(self, *, mixed):
        from test_partial_resources import PartialResourceFamilyTests

        _,_,records,_=self.install_external_source_tree()
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        oid,=native_fixture('native_external_cube_properties')
        partial.initialize(oid)
        _,donor,body=self.edit_external_cube(partial.working)
        expected={oid}
        if mixed:
            expected.update({partial.clone_catalog(),partial.state['root_id']})
        result,reads,_=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[oid])
        self.assertEqual(reads['streams'],[])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=data))
        self.assertEqual(set(sent),expected)
        self.verify_external_cube_packet(sent[oid],oid,records,body)

    def test_complete_external_cube_body_with_regular_edit(self):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,records,originals=self.complete_external_tree()
        oid,donor,body=self.edit_external_cube(complete.working)
        _,_,declarations,_=configuration_export.inventory(complete.working)
        constant=next(key for key,row in declarations.items() if row['kind']=='Constant')
        set_property(complete.working/declarations[constant]['path'],'Comment','Normal edit with external cube')
        versions=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],[oid])
        self.assertEqual(set(sent),{oid,constant})
        self.verify_external_cube_packet(sent[oid],oid,records,body)
        _,image,_=complete.cache.load()
        current=repository_cache.versions(image['versions'])
        for key in originals.keys()-{oid}:
            self.assertEqual((image[key],current[key]),(originals[key],versions[key]))

    def test_addressed_external_field_preserves_field_uuid_and_registered_form(self):
        from test_agent_addressed_sources import AddressedAgentSourceTests
        from crs_tools.changes import xml_compare

        _, _, records, originals = self.install_external_source_tree()
        life = self.life
        donor,bodies = self.external_field_cf()
        other_root = life.case.work/'foreign-external-fields.cf'
        cf_records.replace_records(donor,other_root,{'root':native.text_bytes([[native.atom(2),native.atom(uuid4())]])})
        agent = AddressedAgentSourceTests()
        agent.life=life
        for kind in ('Table', 'DimensionTable'):
            with self.subTest(kind=kind):
                oid = next(key for key, row in records.items()
                           if row['class_id']==metadata_identifiers.class_id(kind) and row['children'])
                view = self.fixture.source_resource(oid, set())
                path = view.data['objects'][oid]['definition']['path']
                field, expected = self.change_external_field(life.working/path)
                life.request['resource_cf']=str(other_root)
                with self.assertRaisesRegex(ValueError,'belongs to another configuration root'):
                    life.prepare()
                life.request['resource_cf']=str(donor)
                target=life.working/path
                target.write_bytes(expected.replace(b'ExternalMappedValue',b'OtherMappedValue'))
                with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                    life.prepare()
                target.write_bytes(expected)
                result,saved,streams=agent.invoke(mcp_call=True,resource_cf=str(donor))
                encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
                dto=dict(saved['packet'],data=encoded,review=result['plan'])
                sent = packet_objects(dto)
                self.assertEqual(set(sent), {oid})
                self.assertFalse(dto['new_ids'] or dto['removed_ids'])
                self.assertEqual(dto['review']['supplied_external_tables'],[oid])
                self.assertEqual(sent[oid][1],bodies[oid])
                self.verify_external_field_packet(sent[oid], records[oid], field)
                self.assertFalse(streams)
                life.promote_locally(dto)
                self.assertEqual({key:life.model.image[key] for key in originals if key!=oid},
                                 {key:raw for key,raw in originals.items() if key!=oid})
                view = self.fixture.source_resource(oid, set())
                self.assertTrue(xml_compare.file_equal(path,expected,(view.frozen/path).read_bytes()))
                originals[oid]=sent[oid][1]

    def change_external_field(self, path):
        raw = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        owner = tree[0]
        field, = owner.find(Q+'ChildObjects').findall(Q+'Field')
        values = field.find(Q+'Properties')
        old = values.findtext(Q+'Name')
        new = 'MappedValue'
        values.find(Q+'Name').text = new
        values.find(Q+'NameInDataSource').text = 'ExternalMappedValue'
        values.find(Q+'ReadOnly').text = 'true'
        values.find(Q+'Type/{'+xml_namespaces.CORE+'}StringQualifiers/{'+xml_namespaces.CORE+'}Length').text = '64'
        for node in owner.find(Q+'Properties').iter():
            if (node.text or '').endswith('.Field.'+old):
                node.text = node.text[:-len(old)]+new
        target = xml_namespaces.render(tree,raw,scopes).encode()
        path.write_bytes(target)
        return field.get('uuid'), target

    def verify_external_field_packet(self, entry, owner, field):
        from crs_tools.repository import metadata_context

        docs, body, streams = entry
        self.assertIn(field.encode(),body)
        self.assertIn(b'ExternalMappedValue',body)
        kind=metadata_identifiers.class_labels()[owner['class_id']]
        oid=native.val(docs[0][1])
        _, registrations, _=native_collections.groups(body,oid,kind,self.life.request['platform'])
        expected={cls:list(children) for cls,children in owner['children'].items()}
        self.assertEqual(registrations,expected)
        self.assertEqual(metadata_context.child_groups(docs[0]),{cls:children for cls,children in expected.items() if children})
        self.assertEqual({native.val(value) for value in docs[0][13][1:]},set(owner['features']))
        self.assertFalse(streams)

    def complete_external_tree(self, *, overrides=None):
        from test_partial_resources import PartialResourceFamilyTests

        oid, path, records, originals = self.install_external_source_tree(overrides=overrides)
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        complete,source=self.complete_view(partial)
        return complete, source, oid, path, records, originals

    def complete_view(self,partial):
        from crs_tools.repository import metadata_context
        from crs_tools.workspace import repository_baseline
        from test_configuration_commit import CompleteStandaloneTests

        complete = CompleteStandaloneTests()
        complete.objects = metadata_context.context_objects(partial.ctx)
        complete.cache = partial.cache
        complete.executable = self.life.request['executable']
        state, source = partial.cache.load_state()
        complete.basis = repository_baseline.initialize(dict(cache_directory=str(partial.cache.directory),
            generation=state['generation'], executable=complete.executable,
            working_directory=str(self.life.case.work / 'complete-external-tree')))
        complete.working = Path(complete.basis['working_directory'])
        if (complete.working/'ConfigDumpInfo.xml').is_file():
            self.assertNotIn('version_evidence',complete.basis)
        else:
            self.assertEqual(complete.basis['version_evidence'], 'native-cf')
        return complete, source

    def partial_external_fields(self):
        from test_partial_resources import PartialResourceFamilyTests

        _,_,records,_=self.install_external_source_tree()
        donor,bodies=self.external_field_cf()
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(next(iter(bodies)))
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(bodies)))
        paths={oid:partial.working/partial.coverage['objects'][oid]['definition']['path'] for oid in bodies}
        fields={oid:self.change_external_field(path)[0] for oid,path in paths.items()}
        return partial,donor,bodies,records,fields,paths

    def test_partial_creates_external_table_with_native_owner_registration(self):
        self.verify_partial_external_table_creation('native_external_table_creation','Table')

    def test_partial_creates_cube_dimension_with_native_owner_chain(self):
        self.verify_partial_external_table_creation('native_cube_dimension_creation','DimensionTable')

    def stage_native_external_records(self, working, source, captured):
        from crs_tools.cache import repository_cache

        for name in captured.get('removed_files',()):
            (working/name).unlink()
        for name,raw in captured['files'].items():
            write(working,name,base64.b64decode(raw))
        records={name:base64.b64decode(raw) for name,raw in captured['records'].items()}
        before=cf_records.read_records(source,{'versions'})
        versions=repository_cache.versions(before['versions'])|captured['versions']
        removed=set(captured.get('removed_records',{key for oid in captured.get('retired',{}) for key in (oid,oid+'.0')}))
        for key in removed:
            versions.pop(key)
        donor=self.life.case.work/'native-external-records.cf'
        cf_records.replace_records(source,donor,records|{'versions':repository_cache.version_bytes(versions)},
            removed=removed)
        return donor,records

    def verify_cube_edit_with_branch_packet(self, sent, captured, records, form):
        cube=captured['parent_id']
        self.assertEqual(set(sent),{cube,*captured['new_ids']})
        for oid in sent:
            self.assertEqual(sent[oid][1],records[oid])
        self.assertEqual(sent[form][2],{form+'.0':records[form+'.0']})

    def test_partial_composes_cube_body_edit_with_new_dimension_and_form(self):
        from test_partial_resources import PartialResourceFamilyTests

        _,_,rows,_=self.install_external_source_tree()
        captured=native_fixture('native_cube_edit_with_dimension')
        cube=captured['parent_id']
        dimension,form=captured['new_ids']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        old_form=next(oid for oid,row in rows.items() if row['parent_id']==cube
                      and row['class_id']==metadata_identifiers.class_id('CubeForm'))
        missing=native_collections.project_members(records[cube],cube,'Cube',partial.state['platform'],
            (rows.keys()|records.keys())-{old_form})
        invalid=self.life.case.work/'native-cube-missing-existing-form.cf'
        cf_records.replace_records(donor,invalid,{cube:missing})
        with self.assertRaisesRegex(ValueError,'Supplied external body differs from the planned child registrations'):
            partial.prepare(resource_cf=invalid)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[cube])
        self.assertEqual(result['plan']['created_external_branches'],{dimension:cube})
        self.assertEqual(set(published['packet']['new_ids']),{dimension,form})
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_cube_edit_with_branch_packet(packet_objects(dict(data=data)),captured,records,form)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual(after.keys()-before.keys(),{dimension,form,form+'.0'})
        self.assertEqual({key for key in before if before[key]!=after[key]},{cube,'versions'})

    def test_complete_composes_cube_body_edit_with_new_dimension_and_form(self):
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_cube_edit_with_dimension')
        cube=captured['parent_id']
        dimension,form=captured['new_ids']
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],[cube])
        self.assertEqual(dto['created_external_branches'],{dimension:cube})
        self.assertEqual(set(dto['new_ids']),{dimension,form})
        self.verify_cube_edit_with_branch_packet(sent,captured,records,form)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        for key in originals.keys()-{cube}:
            self.assertEqual((image[key],versions[key]),(originals[key],before[key]))

    def verify_external_owner_forms_packet(self, sent, branches, records):
        self.assertEqual(set(sent),set(branches.values())|branches.keys())
        for oid in sent:
            self.assertEqual(sent[oid][1],records[oid])
            if oid in branches:
                self.assertEqual(sent[oid][2],{oid+'.0':records[oid+'.0']})

    def test_partial_composes_external_body_edits_with_direct_managed_forms(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_owner_edits_with_forms')
        cube=captured['parent_id']
        branches=captured['branches']
        owners=set(branches.values())
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(owners-{cube})))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        versions=repository_cache.versions(cf_records.read_records(donor,{'versions'})['versions'])
        stream=next(oid+'.0' for oid,owner in branches.items() if owner==cube)
        versions.pop(stream)
        invalid=self.life.case.work/'new-cube-form-without-stream.cf'
        cf_records.replace_records(donor,invalid,{'versions':repository_cache.version_bytes(versions)},removed={stream})
        with self.assertRaisesRegex(ValueError,'differs from verified managed form stream inventory'):
            partial.prepare(resource_cf=invalid)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted(owners))
        self.assertEqual(result['plan']['created_external_branches'],branches)
        self.assertEqual(set(published['packet']['new_ids']),branches.keys())
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_external_owner_forms_packet(packet_objects(dict(data=data)),branches,records)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual(after.keys()-before.keys(),branches.keys()|{oid+'.0' for oid in branches})
        self.assertEqual({key for key in before if before[key]!=after[key]},owners|{'versions'})

    def test_complete_composes_external_body_edits_with_direct_managed_forms(self):
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_owner_edits_with_forms')
        branches=captured['branches']
        owners=set(branches.values())
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted(owners))
        self.assertEqual(dto['created_external_branches'],branches)
        self.assertEqual(set(dto['new_ids']),branches.keys())
        self.verify_external_owner_forms_packet(sent,branches,records)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        for key in originals.keys()-owners:
            self.assertEqual((image[key],versions[key]),(originals[key],before[key]))

    def test_partial_composes_external_body_edits_with_form_removal_and_replacement(self):
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_form_removals')
        branches=captured['branches']
        retired=captured['retired']
        owners=set(retired.values())
        cube,=branches.values()
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted((owners-{cube})|retired.keys())))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        old_stream=next(iter(retired))+'.0'
        stale=self.life.case.work/'external-form-retained-by-donor.cf'
        cf_records.replace_records(donor,stale,cf_records.read_records(source,{old_stream}))
        with self.assertRaisesRegex(ValueError,'Supplied external CF retains a removed branch record'):
            partial.prepare(resource_cf=stale)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted(owners))
        self.assertEqual(result['plan']['created_external_branches'],branches)
        self.assertEqual(set(published['packet']['new_ids']),branches.keys())
        self.assertEqual(set(published['packet']['removed_ids']),retired.keys())
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=data))
        self.assertEqual(set(sent),owners|branches.keys())
        for oid in owners|branches.keys():
            self.assertEqual(sent[oid][1],records[oid])
        for oid in branches:
            self.assertEqual(sent[oid][2],{oid+'.0':records[oid+'.0']})
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys()-after.keys(),retired.keys()|{oid+'.0' for oid in retired})
        self.assertEqual(after.keys()-before.keys(),branches.keys()|{oid+'.0' for oid in branches})
        self.assertEqual({key for key in before.keys()&after.keys() if before[key]!=after[key]},owners|{'versions'})

    def test_complete_composes_external_body_edits_with_form_removal_and_replacement(self):
        self.verify_complete_native_form_removals(mixed=False)

    def verify_external_form_rename_packet(self, sent, captured, records, *, extras=()):
        owners={captured['cube'],captured['table']}
        edited,unchanged=(captured[key] for key in ('edited','unchanged'))
        self.assertEqual(set(sent),owners|{edited,unchanged}|set(extras))
        for oid in owners|{edited,unchanged}:
            self.assertEqual(sent[oid][1],records[oid])
        self.assertEqual(sent[edited][2],{edited+'.0':records[edited+'.0']})
        self.assertFalse(sent[unchanged][2])

    def test_partial_composes_external_body_edits_with_existing_form_renames(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_form_renames')
        cube,table,edited,unchanged=(captured[key] for key in ('cube','table','edited','unchanged'))
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[table,edited,unchanged]))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        stream=edited+'.0'
        versions=repository_cache.versions(cf_records.read_records(donor,{'versions'})['versions'])
        versions.pop(stream)
        missing=self.life.case.work/'relocated-external-form-without-layout.cf'
        cf_records.replace_records(donor,missing,{'versions':repository_cache.version_bytes(versions)},removed={stream})
        with self.assertRaisesRegex(ValueError,'omitted an edited form stream'):
            partial.prepare(resource_cf=missing)
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted({cube,table}))
        self.assertTrue({edited,unchanged}<=set(reads['snapshot_ids']))
        self.assertFalse(published['packet']['new_ids'] or published['packet']['removed_ids'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_external_form_rename_packet(packet_objects(dict(data=data)),captured,records)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys(),after.keys())
        self.assertEqual({key for key in before if before[key]!=after[key]},{cube,table,edited,unchanged,stream,'versions'})
        kept=unchanged+'.0'
        self.assertEqual(repository_cache.versions(prior['versions'])[kept],repository_cache.versions(current['versions'])[kept])

    def test_complete_composes_external_body_edits_with_existing_form_renames(self):
        self.verify_complete_native_form_renames(mixed=False)

    def test_complete_composes_existing_form_renames_with_regular_edit(self):
        self.verify_complete_native_form_renames(mixed=True)

    def verify_existing_external_form_packet(self, sent, captured, records, before, *, extras=()):
        from crs_tools.changes.partial_form_files import verify_module_only

        forms=captured['forms']
        self.assertEqual(set(sent),set(captured['owners'])|set(forms.values())|set(extras))
        for oid in (*captured['owners'],forms['declaration']):
            self.assertEqual(sent[oid][1:],(records[oid],{}))
        for oid in (forms['layout'],forms['module']):
            self.assertEqual(sent[oid][1:],(before[oid],{oid+'.0':records[oid+'.0']}))
        module=next(name for name in captured['files'] if name.endswith('/Module.bsl'))
        key=forms['module']+'.0'
        verify_module_only(before[key],sent[forms['module']][2][key],module,base64.b64decode(captured['files'][module]))

    def test_partial_composes_external_body_edits_with_existing_form_files(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_existing_form_edits')
        forms=captured['forms']
        cube=captured['cube']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted((set(captured['owners'])-{cube})|set(forms.values()))))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        stale=self.life.case.work/'native-external-form-with-original-module.cf'
        original_stream=cf_records.read_records(source,{forms['module']+'.0'})
        cf_records.replace_records(donor,stale,original_stream)
        with self.assertRaisesRegex(ValueError,'differs from whole target file: .*Module.bsl'):
            partial.prepare(resource_cf=stale)
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted(captured['owners']))
        self.assertTrue(set(forms.values())<=set(reads['snapshot_ids']))
        self.assertFalse(published['packet']['new_ids'] or published['packet']['removed_ids'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        originals=cf_records.read_records(source,set(records))
        self.verify_existing_external_form_packet(packet_objects(dict(data=data)),captured,records,originals)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys(),after.keys())
        edited=set(captured['owners'])|{forms['declaration'],forms['layout']+'.0',forms['module']+'.0'}
        self.assertEqual({key for key in before if before[key]!=after[key]},edited|{'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions if old_versions[key]!=new_versions[key]},edited)

    def test_complete_composes_external_body_edits_with_existing_form_files(self):
        self.verify_complete_native_existing_form_files(mixed=False)

    def verify_external_owner_rename_packet(self, sent, captured, records, before, *, extras=()):
        from test_partial_structure_preparation import source_docs

        form=captured['forms'][0]
        self.assertEqual(set(sent),set(captured['owners'])|set(captured['forms'])|set(extras))
        for oid in captured['owners']:
            self.assertEqual(sent[oid][1:],(records[oid],{}))
        self.assertEqual(sent[form][1:],(before[form],{form+'.0':records[form+'.0']}))
        for oid in captured['forms'][1:]:
            self.assertEqual(sent[oid][1:],(before[oid],{}))
            self.assertEqual(native.render(source_docs(sent[oid][0])[0][11]),
                native.render(self.life.case.objects[oid][0][11]))
        for oid,name in zip(captured['forms'],('CRSNativeRenamedCube','CRSNativeRenamedTable','CRSNativeRenamedDimension')):
            self.assertIn(name,native.val(sent[oid][0][0][15]))

    def test_partial_renames_external_owners_with_a_nested_module_edit(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_owner_renames')
        cube=captured['cube']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        materialized={*captured['owners'],*captured['forms'],captured['source_id']}-{cube}
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(materialized)))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted(captured['owners']))
        self.assertFalse(published['packet']['new_ids'] or published['packet']['removed_ids'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        originals=cf_records.read_records(source,set(captured['forms']))
        self.verify_external_owner_rename_packet(packet_objects(dict(data=data)),captured,records,originals)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys(),after.keys())
        self.assertEqual({key for key in before if before[key]!=after[key]},records.keys()|{'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions if old_versions[key]!=new_versions[key]},records.keys())

    def test_complete_renames_external_owners_with_a_nested_module_edit(self):
        self.verify_complete_native_external_owner_renames(mixed=False)

    def verify_renamed_external_owner_lifecycle_packet(self, sent, captured, records, before, *, extras=()):
        changed_owners=set(captured['owners'])|set(captured['new_ids'])
        form=captured['form']
        self.assertEqual(set(sent),changed_owners|{form}|set(extras))
        for oid in changed_owners:
            streams={oid+'.0':records[oid+'.0']} if oid+'.0' in records else {}
            self.assertEqual(sent[oid][1:],(records[oid],streams))
        self.assertEqual(sent[form][1:],(before[form],{form+'.0':records[form+'.0']}))

    def test_partial_renames_external_owners_and_changes_child_membership(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_renamed_owner_lifecycle')
        cube=captured['cube']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        materialized={*captured['owners'],*captured['retired'],captured['form'],captured['source_id']}-{cube}
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(materialized)))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        dimension,=(oid for oid,parent in captured['branches'].items() if parent==cube)
        form,=set(captured['new_ids'])-captured['branches'].keys()
        missing=native_collections.project_members(records[dimension],dimension,'DimensionTable',
            partial.state['platform'],set())
        invalid=self.life.case.work/'renamed-external-owner-without-form-registration.cf'
        cf_records.replace_records(donor,invalid,{dimension:missing})
        with self.assertRaisesRegex(ValueError,'omitted a selected external table registration: '+form):
            partial.prepare(resource_cf=invalid)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],sorted(captured['owners']))
        self.assertEqual(result['plan']['created_external_branches'],captured['branches'])
        self.assertEqual(set(published['packet']['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(published['packet']['removed_ids']),captured['retired'].keys())
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        originals=cf_records.read_records(source,{captured['form']})
        self.verify_renamed_external_owner_lifecycle_packet(packet_objects(dict(data=data)),captured,records,originals)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        deleted={key for oid in captured['retired'] for key in (oid,oid+'.0')}
        self.assertEqual(before.keys()-after.keys(),deleted)
        self.assertEqual(after.keys()-before.keys(),records.keys()-before.keys())
        edited=records.keys()&before.keys()
        self.assertEqual({key for key in before.keys()&after.keys() if before[key]!=after[key]},edited|{'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions.keys()&new_versions.keys() if old_versions[key]!=new_versions[key]},edited)

    def test_complete_renames_external_owners_and_changes_child_membership(self):
        self.verify_complete_native_renamed_owner_lifecycle(mixed=False)

    def test_complete_changes_renamed_external_membership_with_regular_edit(self):
        self.verify_complete_native_renamed_owner_lifecycle(mixed=True)

    def verify_complete_native_renamed_owner_lifecycle(self, *, mixed):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_renamed_owner_lifecycle')
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with renamed external membership')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted(captured['owners']))
        self.assertEqual(dto['created_external_branches'],captured['branches'])
        self.assertEqual(set(dto['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(dto['removed_ids']),captured['retired'].keys())
        self.verify_renamed_external_owner_lifecycle_packet(sent,captured,records,originals,extras=extras)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        deleted={key for oid in captured['retired'] for key in (oid,oid+'.0')}
        self.assertTrue(deleted.isdisjoint(image.keys()|versions.keys()))
        for key in originals.keys()-records.keys()-deleted:
            self.assertEqual(image[key],originals[key])
            if key not in sent:
                self.assertEqual(versions[key],before[key])

    def verify_dimension_branch_removal_packet(self, sent, captured, records, before, *, extras=()):
        cube=captured['cube']
        form=captured['cube_form']
        renamed={form} if captured['branches'] else set()
        self.assertEqual(set(sent),{cube,*captured['new_ids']}|renamed|set(extras))
        for oid in (cube,*captured['new_ids']):
            streams={oid+'.0':records[oid+'.0']} if oid+'.0' in records else {}
            self.assertEqual(sent[oid][1:],(records[oid],streams))
        if renamed:
            self.assertEqual(sent[form][1:],(before[form],{}))

    def test_partial_removes_external_dimension_with_its_form(self):
        self.verify_partial_dimension_branch_removal('remove')

    def test_partial_replaces_external_dimension_branch_under_renamed_cube(self):
        self.verify_partial_dimension_branch_removal('replace')

    def verify_partial_dimension_branch_removal(self, mode):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_dimension_removals')[mode]
        cube=captured['cube']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        materialized={*captured['retired'],captured['cube_form'],captured['source_id']}
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(materialized)))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        if mode=='remove':
            stale=self.life.case.work/'native-dimension-with-orphan-form-stream.cf'
            removed_stream,=(key for key in captured['removed_records'] if key.endswith('.0'))
            cf_records.replace_records(donor,stale,cf_records.read_records(source,{removed_stream}))
            with self.assertRaisesRegex(ValueError,'retains a removed branch record'):
                partial.prepare(resource_cf=stale)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[cube])
        self.assertEqual(result['plan'].get('created_external_branches',{}),captured['branches'])
        self.assertEqual(set(published['packet']['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(published['packet']['removed_ids']),captured['retired'].keys())
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        originals=cf_records.read_records(source,{captured['cube_form']})
        self.verify_dimension_branch_removal_packet(packet_objects(dict(data=data)),captured,records,originals)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys()-after.keys(),set(captured['removed_records']))
        self.assertEqual(after.keys()-before.keys(),records.keys()-before.keys())
        self.assertEqual({key for key in before.keys()&after.keys() if before[key]!=after[key]},{cube,'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions.keys()&new_versions.keys() if old_versions[key]!=new_versions[key]},{cube})

    def test_complete_removes_external_dimension_with_its_form(self):
        self.verify_complete_dimension_branch_removal('remove')

    def test_complete_replaces_external_dimension_branch_under_renamed_cube(self):
        self.verify_complete_dimension_branch_removal('replace')

    def test_complete_replaces_external_dimension_branch_with_regular_edit(self):
        self.verify_complete_dimension_branch_removal('replace',mixed=True)

    def verify_complete_dimension_branch_removal(self, mode, *, mixed=False):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_dimension_removals')[mode]
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external dimension replacement')
            extras.add(oid)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],[captured['cube']])
        self.assertEqual(dto.get('created_external_branches',{}),captured['branches'])
        self.assertEqual(set(dto['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(dto['removed_ids']),captured['retired'].keys())
        self.verify_dimension_branch_removal_packet(sent,captured,records,originals,extras=extras)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        deleted=set(captured['removed_records'])
        self.assertTrue(deleted.isdisjoint(image.keys()|versions.keys()))
        for key in originals.keys()-records.keys()-deleted:
            self.assertEqual(image[key],originals[key])

    def test_partial_removes_external_table_and_cube_without_resource_cf(self):
        self.verify_projected_external_removal('provider',materialized=False)

    def test_partial_removes_external_dimension_without_resource_cf(self):
        self.verify_projected_external_removal('dimension',materialized=True)

    def verify_projected_removal_packet(self, sent, target, originals, *, extras=()):
        owner,kind=target['owner'],target['kind']
        platform=self.life.request['platform']
        prior=native_collections.groups(originals[owner],owner,kind,platform)[1]
        current=native_collections.groups(sent[owner][1],owner,kind,platform)[1]
        self.assertEqual(current,target['orders'])
        positions={oid:index for cls,children in current.items() for index,oid in enumerate(children)
                   if prior[cls].index(oid)!=index}
        self.assertEqual(set(sent),{owner,*positions,*extras})
        for oid,index in positions.items():
            self.assertEqual(int(native.val(sent[oid][0][0][10])),index)
            self.assertEqual(sent[oid][1:],(originals[oid],{}))
        return positions

    def verify_projected_external_removal(self, mode, *, materialized):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        _,_,_,originals=self.install_external_source_tree()
        target=native_fixture('native_external_removal_without_resource_cf')[mode]
        owner=target['owner']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(owner)
        if materialized:
            partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
                baseline_id=partial.basis['baseline_id'],object_ids=target['removed']))
        else:
            self.assertTrue(all(not (partial.working/path).exists() for path in target['files']))
        for path in target['files']:
            (partial.working/path).unlink(missing_ok=True)
        write(partial.working,target['path'],base64.b64decode(target['xml']))
        _,source=partial.cache.load_state()
        result,reads,published=partial.agent_prepare()
        self.assertFalse(result['plan'].get('supplied_external_bodies'))
        self.assertFalse(published['packet']['new_ids'])
        self.assertEqual(set(published['packet']['removed_ids']),set(target['removed']))
        self.assertTrue(set(target['removed'])<=set(reads['snapshot_ids']))
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        positions=self.verify_projected_removal_packet(packet_objects(dict(data=data)),target,originals)
        compiled=Path(result['packet_file']).parent/'compiled'
        review=json.loads((compiled/'review.json').read_bytes())
        self.assertEqual(review.get('collection_position_ids',[]),sorted(positions))
        before=cf_records.read_cf(source)
        after=cf_records.read_cf(compiled/'compiled.cf')
        self.assertEqual(before.keys()-after.keys(),set(target['records']))
        self.assertEqual({key for key in after if before[key]!=after[key]},{owner,'versions'})
        versions=repository_cache.versions(before['versions'])
        current_versions=repository_cache.versions(after['versions'])
        self.assertTrue(set(target['records']).isdisjoint(current_versions))
        self.assertEqual({key for key in current_versions if current_versions[key]!=versions[key]},{owner})

    def test_complete_removes_external_table_and_cube_without_resource_cf(self):
        self.verify_complete_projected_external_removal('provider')

    def test_complete_removes_external_dimension_with_regular_edit_without_resource_cf(self):
        self.verify_complete_projected_external_removal('dimension',mixed=True)

    def verify_complete_projected_external_removal(self, mode, *, mixed=False):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,_,_,_,_,originals=self.complete_external_tree()
        target=native_fixture('native_external_removal_without_resource_cf')[mode]
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[constant]['path'],'Comment','Normal edit with external dimension removal')
            extras.add(constant)
        for path in target['files']:
            (complete.working/path).unlink()
        write(complete.working,target['path'],base64.b64decode(target['xml']))
        dto,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertFalse(dto['new_ids'] or dto.get('supplied_external_bodies'))
        self.assertEqual(set(dto['removed_ids']),set(target['removed']))
        self.verify_projected_removal_packet(sent,target,originals,extras=extras)
        _,image,_=complete.cache.load()
        self.assertTrue(set(target['records']).isdisjoint(image.keys()|repository_cache.versions(image['versions'])))
        for key in originals.keys()-{target['owner']}-set(target['records']):
            self.assertEqual(image[key],originals[key])

    def stage_external_removal_and_rename(self, working, target):
        for path in target['files']:
            (working/path).unlink(missing_ok=True)
        old,new=(working/target[key] for key in ('old_form','new_form'))
        old.with_suffix('').rename(new.with_suffix(''))
        old.unlink()
        for path,raw in target['target_files'].items():
            write(working,path,base64.b64decode(raw))

    def verify_external_removal_and_rename_packet(self, sent, target, *, extras=()):
        owner,form=target['owner'],target['form']
        self.assertEqual(set(sent),{owner,form,*extras})
        header,body,streams=sent[form]
        self.assertEqual(native.val(header[0][9]),target['form_name'])
        self.assertIn(target['form_name'].encode(),body)
        self.assertEqual(set(streams),{form+'.0'} if target.get('edited_layout') else set())
        self.assertEqual(native_collections.groups(sent[owner][1],owner,target['kind'],self.life.request['platform'])[1],
            target['orders'])

    def test_partial_removes_external_dimension_and_renames_retained_form(self):
        self.verify_partial_external_removal_and_rename('native_external_removal_and_rename')

    def test_partial_removes_external_dimension_and_edits_renamed_form_layout(self):
        self.verify_partial_external_removal_and_rename('native_external_removal_rename_layout')

    def verify_partial_external_removal_and_rename(self, fixture):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        target=native_fixture(fixture)
        owner,form=target['owner'],target['form']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(owner)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[form,*target['removed']]))
        self.stage_external_removal_and_rename(partial.working,target)
        _,source=partial.cache.load_state()
        result,_,published=partial.agent_prepare()
        self.assertEqual(set(published['packet']['removed_ids']),set(target['removed']))
        self.assertFalse(published['packet']['new_ids'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_external_removal_and_rename_packet(packet_objects(dict(data=data)),target)
        before=cf_records.read_cf(source)
        after=cf_records.read_cf(Path(result['packet_file']).parent/'compiled/compiled.cf')
        self.assertEqual(before.keys()-after.keys(),set(target['records']))
        changed={owner,form}
        if target.get('edited_layout'):
            stream=form+'.0'
            self.assertEqual(native.val(native_form_reader.bundle(before[stream])[2]),
                native.val(native_form_reader.bundle(after[stream])[2]))
            changed.add(stream)
        self.assertEqual({key for key in after if before[key]!=after[key]},changed|{'versions'})
        original_versions=repository_cache.versions(before['versions'])
        final_versions=repository_cache.versions(after['versions'])
        self.assertEqual({key for key in final_versions if final_versions[key]!=original_versions[key]},changed)

    def test_complete_removes_external_dimension_and_renames_retained_form(self):
        self.verify_complete_external_removal_and_rename('native_external_removal_and_rename')

    def test_complete_removes_external_dimension_and_edits_renamed_form_layout(self):
        self.verify_complete_external_removal_and_rename('native_external_removal_rename_layout')

    def verify_complete_external_removal_and_rename(self, fixture):
        from crs_tools.exports import configuration_export
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        target=native_fixture(fixture)
        _,_,declarations,_=configuration_export.inventory(complete.working)
        oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
        set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external dimension removal and rename')
        self.stage_external_removal_and_rename(complete.working,target)
        dto,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(dto['removed_ids']),set(target['removed']))
        self.assertFalse(dto['new_ids'])
        self.verify_external_removal_and_rename_packet(sent,target,extras={oid})
        _,image,_=complete.cache.load()
        stream=target['form']+'.0'
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        after=repository_cache.versions(image['versions'])
        if target.get('edited_layout'):
            self.assertNotEqual(image[stream],originals[stream])
            self.assertNotEqual(after[stream],before[stream])
            self.assertEqual(native.val(native_form_reader.bundle(originals[stream])[2]),
                native.val(native_form_reader.bundle(image[stream])[2]))
        else:
            self.assertEqual((image[stream],after[stream]),(originals[stream],before[stream]))

    def test_complete_renames_external_form_and_edits_layout(self):
        self.verify_complete_standalone_form_move('simple')

    def test_complete_reorders_forms_with_rename_layout_and_owner_edit(self):
        self.verify_complete_standalone_form_move('mixed')

    def stage_external_default_form_rename(self, working, target):
        self.stage_external_removal_and_rename(working,target)
        reference='ExternalDataSource.CRSFormExternalSourceRenamed.Cube.CRSFormCubeRenamed.Form.'
        set_property(working/target['path'],'DefaultListForm',reference+target['form_name'])

    def external_default_form_replacement(self, *, other_default=False):
        target=native_fixture('native_external_default_form_replacement')
        owner_record=target['other_default'] if other_default else target['override']
        overrides=native_fixture('native_external_child_order')['source']|{target['owner']:owner_record}
        return target,overrides

    def verify_default_form_replacement_packet(self, sent, target, records):
        owner,new=target['owner'],target['after']
        self.assertEqual(set(sent),{owner,new})
        self.assertEqual(sent[owner][1:],(records[owner],{}))
        self.assertEqual(sent[new][1:],(records[new],{new+'.0':records[new+'.0']}))

    def test_complete_replaces_default_external_cube_form_under_same_name(self):
        target,overrides=self.external_default_form_replacement()
        complete,source,_,_,_,originals=self.complete_external_tree(overrides=overrides)
        owner=complete.working/target['path']
        unchanged=owner.read_bytes()
        self.assertIn(b'.Form.CRSNewCubeForm</DefaultListForm>',unchanged)
        donor,records=self.stage_native_external_records(complete.working,source,target)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(owner.read_bytes(),unchanged)
        self.assertEqual(dto['new_ids'],[target['after']])
        self.assertEqual(dto['removed_ids'],[target['before']])
        self.verify_default_form_replacement_packet(sent,target,records)
        _,image,_=complete.cache.load()
        for key in originals.keys()-{target['owner']}-set(target['removed_records']):
            self.assertEqual(originals[key],image[key])

    def test_partial_replaces_default_external_cube_form_under_same_name(self):
        from test_partial_resources import PartialResourceFamilyTests

        target,overrides=self.external_default_form_replacement()
        self.install_external_source_tree(overrides=overrides)
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(target['owner'])
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[target['before']]))
        owner=partial.working/target['path']
        unchanged=owner.read_bytes()
        self.assertIn(b'.Form.CRSNewCubeForm</DefaultListForm>',unchanged)
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,target)
        oid,previous,replacement=(target[key] for key in ('owner','before','after'))
        saved=cf_records.read_records(source,{oid})[oid]
        platform=self.life.request['platform']
        _,groups,_=native_collections.groups(saved,oid,'Cube',platform)
        cls=metadata_identifiers.class_id('CubeForm')
        expected={child:kind for kind,children in groups.items() for child in children}
        order=[replacement if member==previous else member for member in groups[cls]]
        stale=native_collections.replace_members(saved,oid,'Cube',platform,expected,{cls:order},{replacement:cls})
        stale_donor=self.life.case.work/'stale-default-form.cf'
        cf_records.replace_records(donor,stale_donor,{oid:stale})
        with self.assertRaisesRegex(ValueError,'Compiler failed to represent selected owner record: '+oid):
            partial.prepare(resource_cf=stale_donor)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(owner.read_bytes(),unchanged)
        self.assertEqual(published['packet']['new_ids'],[target['after']])
        self.assertEqual(published['packet']['removed_ids'],[target['before']])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_default_form_replacement_packet(packet_objects(dict(data=data)),target,records)

    def test_complete_replaces_neighbor_of_default_external_cube_form_from_xml(self):
        target,overrides=self.external_default_form_replacement(other_default=True)
        complete,_,_,_,_,_=self.complete_external_tree(overrides=overrides)
        owner=complete.working/target['path']
        unchanged=owner.read_bytes()
        self.assertIn(b'.Form.ProbeForm</DefaultListForm>',unchanged)
        for path,raw in target['files'].items():
            write(complete.working,path,base64.b64decode(raw))
        dto,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['new_ids'],[target['after']])
        self.assertEqual(dto['removed_ids'],[target['before']])
        self.assertEqual(owner.read_bytes(),unchanged)
        self.assertEqual(set(sent),{target['owner'],target['after']})

    def test_complete_renames_default_forms_of_external_owners(self):
        self.verify_default_forms_of_external_owners(partial_mode=False,replace=False)

    def test_complete_replaces_default_forms_of_external_owners(self):
        self.verify_default_forms_of_external_owners(partial_mode=False,replace=True)

    def test_partial_renames_default_forms_of_external_owners(self):
        self.verify_default_forms_of_external_owners(partial_mode=True,replace=False)

    def test_partial_replaces_default_forms_of_external_owners(self):
        self.verify_default_forms_of_external_owners(partial_mode=True,replace=True)

    def verify_default_forms_of_external_owners(self, *, partial_mode, replace):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        scenario=native_fixture('native_external_owner_default_forms')
        overrides=native_fixture('native_external_child_order')['source']|scenario['overrides']
        replacement=scenario['replacement']
        owners=set(replacement['owners'])
        old={row['before'] for row in replacement['owners'].values()}
        if partial_mode:
            self.install_external_source_tree(overrides=overrides)
            partial=PartialResourceFamilyTests()
            partial.life=self.life
            partial.initialize(next(iter(sorted(owners))))
            partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
                baseline_id=partial.basis['baseline_id'],object_ids=sorted(owners|old)))
            _,source=partial.cache.load_state()
            working=partial.working
        else:
            complete,source,_,_,_,_=self.complete_external_tree(overrides=overrides)
            working=complete.working
        before=cf_records.read_cf(source)
        if replace:
            for path,raw in replacement['files'].items():
                write(working,path,base64.b64decode(raw))
            records={oid:base64.b64decode(replacement['records'][oid]) for oid in owners}
        else:
            for row in scenario['rename'].values():
                self.stage_external_removal_and_rename(working,row)
        if partial_mode:
            result,_,published=partial.agent_prepare()
            packet=published['packet']
            data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent=packet_objects(dict(data=data))
            after=cf_records.read_cf(Path(result['packet_file']).parent/'compiled/compiled.cf')
        else:
            packet,sent=complete.prepare_and_advance(direct_cache=True)
            _,after,_=complete.cache.load()
        if replace:
            added={row['after'] for row in replacement['owners'].values()}
            self.assertEqual(set(packet['new_ids']),added)
            self.assertEqual(set(packet['removed_ids']),old)
            self.assertEqual(set(sent),owners|added)
            self.assertTrue(set(replacement['removed_records']).isdisjoint(after))
            for key,raw in records.items():
                self.assertEqual(after[key],raw)
        else:
            self.assertFalse(packet['new_ids'] or packet['removed_ids'])
            self.assertEqual(set(sent),old)
            versions=repository_cache.versions(before['versions'])
            final=repository_cache.versions(after['versions'])
            for oid,row in scenario['rename'].items():
                self.assertEqual(native.val(sent[row['form']][0][0][9]),row['form_name'])
                self.assertEqual(after[oid],before[oid])
                self.assertEqual(final[oid],versions[oid])
                edited=replacement['owners'][oid]['kind']=='Table'
                stream=row['form']+'.0'
                self.assertEqual(set(sent[row['form']][2]),{stream} if edited else set())
                self.assertEqual(final[stream]!=versions[stream],edited)

    def test_complete_switches_and_clears_default_external_cube_form_from_native_cf(self):
        self.verify_complete_default_external_cube_form_assignment(with_donor=True)

    def test_complete_switches_and_clears_default_external_cube_form_from_xml(self):
        self.verify_complete_default_external_cube_form_assignment(with_donor=False)

    def test_complete_changes_default_cube_form_and_owner_comment(self):
        self.verify_complete_default_external_cube_form_assignment(with_donor=False,comment='Updated cube assignment')

    def external_default_assignment_body(self, record, oid, comment, *, synonym=None):
        from crs_tools.metadata import native_identity

        raw=record['body'].encode('utf-8-sig' if record['bom'] else 'utf-8')
        if comment is None and synonym is None:
            return raw
        text=raw.decode('utf-8-sig')
        common=native_identity.common_identity(native.Parser(text).documents(),oid)
        values={4:native.atom(comment,True)} if comment is not None else {}
        if synonym is not None:
            values[3]=[native.atom(1),native.atom('ru',True),native.atom(synonym,True)]
        return splice(raw,text,[(common[slot].start,common[slot].end,native.render(value))
                                                   for slot,value in values.items()])

    def verify_complete_default_external_cube_form_assignment(self, *, with_donor, comment=None):
        from crs_tools.cache import repository_cache

        target,overrides=self.external_default_form_replacement(other_default=True)
        complete,_,_,_,_,_=self.complete_external_tree(overrides=overrides)
        oid=target['owner']
        path=complete.working/target['path']
        prefix='ExternalDataSource.CRSFormExternalSourceRenamed.Cube.CRSFormCubeRenamed.Form.'
        cleared=native_fixture('native_external_child_order')['source'][oid]
        operations=(('switch',prefix+'CRSNewCubeForm',target['override']),('clear','',cleared),
                    ('assign',prefix+'ProbeForm',target['other_default']))
        if comment is not None:
            set_property(path,'Comment',comment)
            operations=operations[:1]
        for label,value,record in operations:
            with self.subTest(operation=label):
                set_property(path,'DefaultListForm',value)
                body=self.external_default_assignment_body(record,oid,comment)
                donor=None
                if with_donor:
                    _,source=complete.cache.load_state()
                    versions=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
                    versions[oid]=str(uuid4())
                    donor=self.life.case.work/f'{label}-default-form.cf'
                    cf_records.replace_records(source,donor,{oid:body,'versions':repository_cache.version_bytes(versions)})
                dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
                if with_donor:
                    self.assertEqual(dto['supplied_external_bodies'],[oid])
                self.assertEqual(set(sent),{oid})
                self.assertEqual(sent[oid][1:],(body,{}))

    def test_partial_clears_default_external_cube_form_from_xml(self):
        self.verify_partial_default_external_cube_form_assignment(clear=True)

    def test_partial_switches_default_external_cube_form_from_xml(self):
        self.verify_partial_default_external_cube_form_assignment(clear=False)

    def test_partial_changes_default_cube_form_and_owner_header(self):
        self.verify_partial_default_external_cube_form_assignment(
            clear=False,comment='Updated cube assignment',synonym='Куб для отчёта')

    def verify_partial_default_external_cube_form_assignment(self, *, clear, comment=None,synonym=None):
        from test_partial_resources import PartialResourceFamilyTests

        target,overrides=self.external_default_form_replacement(other_default=True)
        self.install_external_source_tree(overrides=overrides)
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        oid=target['owner']
        partial.initialize(oid)
        selected='ExternalDataSource.CRSFormExternalSourceRenamed.Cube.CRSFormCubeRenamed.Form.CRSNewCubeForm'
        path=partial.working/target['path']
        set_property(path,'DefaultListForm','' if clear else selected)
        if comment is not None:
            set_property(path,'Comment',comment)
        if synonym is not None:
            text=path.read_text(encoding='utf-8-sig')
            root,scopes=xml_namespaces.parse(text)
            field=root[0].find(Q+'Properties/'+Q+'Synonym')
            field[:]=[]
            core='{'+xml_namespaces.CORE+'}'
            item=E.SubElement(field,core+'item')
            E.SubElement(item,core+'lang').text='ru'
            E.SubElement(item,core+'content').text=synonym
            path.write_bytes(xml_namespaces.render(root,text,scopes).encode())
        result,_,published=partial.agent_prepare()
        self.assertEqual(published['packet']['changed_ids'],[oid])
        payload=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=payload))
        record=native_fixture('native_external_child_order')['source'][oid] if clear else target['override']
        body=self.external_default_assignment_body(record,oid,comment,synonym=synonym)
        self.assertEqual(set(sent),{oid})
        self.assertEqual(sent[oid][1:],(body,{}))

    def test_complete_creates_and_assigns_external_cube_form(self):
        self.verify_default_external_cube_form_lifecycle(partial_mode=False,create=True)

    def test_partial_creates_and_assigns_external_cube_form(self):
        self.verify_default_external_cube_form_lifecycle(partial_mode=True,create=True)

    def test_complete_removes_and_clears_default_external_cube_form(self):
        self.verify_default_external_cube_form_lifecycle(partial_mode=False,create=False)

    def test_partial_removes_and_clears_default_external_cube_form(self):
        self.verify_default_external_cube_form_lifecycle(partial_mode=True,create=False)

    def test_complete_transfers_default_form_between_external_cubes(self):
        self.verify_default_external_cube_form_transfer(partial_mode=False)

    def test_partial_transfers_default_form_between_external_cubes(self):
        self.verify_default_external_cube_form_transfer(partial_mode=True)

    def test_complete_rebinds_existing_subsystem_during_external_cube_form_transfer(self):
        self.verify_default_external_cube_form_transfer(partial_mode=False,existing_subsystem=True)

    def test_partial_rebinds_existing_subsystem_during_external_cube_form_transfer(self):
        self.verify_default_external_cube_form_transfer(partial_mode=True,existing_subsystem=True)

    def test_complete_rebinds_unchanged_subsystem_for_same_name_external_form_replacement(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=False)

    def test_partial_rebinds_unchanged_subsystem_for_same_name_external_form_replacement(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=True)

    def test_complete_rebinds_unchanged_subsystem_for_external_form_replacement_from_resource_cf(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=False,resource_cf=True)

    def test_partial_rebinds_unchanged_subsystem_for_external_form_replacement_from_resource_cf(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=True,resource_cf=True)

    def test_complete_edits_subsystem_during_external_form_replacement_from_resource_cf(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=False,resource_cf=True,edit_subsystem=True)

    def test_partial_edits_subsystem_during_external_form_replacement_from_resource_cf(self):
        self.verify_same_name_external_form_subsystem_rebinding(partial_mode=True,resource_cf=True,edit_subsystem=True)

    def test_complete_creates_subsystem_with_external_form_from_resource_cf(self):
        self.verify_new_subsystems_with_external_form_donor(partial_mode=False)

    def test_partial_creates_subsystem_with_external_form_from_resource_cf(self):
        self.verify_new_subsystems_with_external_form_donor(partial_mode=True)

    def test_complete_composes_subsystems_with_donor_form_and_regular_removal(self):
        self.verify_new_subsystems_with_external_form_donor(partial_mode=False,remove_constant=True)

    def test_partial_composes_subsystems_with_donor_form_and_regular_removal(self):
        self.verify_new_subsystems_with_external_form_donor(partial_mode=True,remove_constant=True)

    def verify_new_subsystems_with_external_form_donor(self,*,partial_mode,remove_constant=False):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_object_reader
        from crs_tools.changes import xml_compare
        from test_partial_resources import PartialResourceFamilyTests

        scenario,overrides=self.external_default_form_replacement()
        owner,old,new=(scenario[key] for key in ('owner','before','after'))
        _,_,records,_=self.install_external_source_tree(overrides=overrides)
        cube=f'ExternalDataSource.CRSFormExternalSourceRenamed.Cube.{records[owner]["name"]}'
        selector=f'{cube}.Form.{records[old]["name"]}'
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(owner)
        root=partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[root,old]))
        if remove_constant:
            from test_partial_structure_compilation import PartialStoredCompilationTests

            helper=PartialStoredCompilationTests()
            helper.case=partial
            helper.root=partial.working/'Configuration.xml'
            constant,constant_path=helper.clone('Constant','CRSDisposableConstant')
            partial.oid=root
            created,compiled=partial.prepare(stored=True)
            partial.advance(created,compiled)
            partial.oid=owner
        initial=metadata_context.child_groups(metadata_context.context_objects(partial.ctx)[root][0])
        if partial_mode:
            working=partial.working
        else:
            complete,_=self.complete_view(partial)
            working=complete.working
        _,source=partial.cache.load_state()
        donor,bodies=self.stage_native_external_records(working,source,scenario)
        child,child_name,child_xml=self.transfer_subsystem([selector],name='CRSNestedReplacementSubsystem')
        parent,parent_name,parent_xml=self.transfer_subsystem([cube,selector],children=[child_name])
        path=f'Subsystems/{parent_name}.xml'
        child_path=f'Subsystems/{parent_name}/Subsystems/{child_name}.xml'
        register(working/'Configuration.xml','Subsystem',parent_name)
        write(working,path,parent_xml)
        write(working,child_path,child_xml)
        removed={old}
        if remove_constant:
            remove_registrations(working/'Configuration.xml',('Constant',constant_path.stem))
            for name,row in partial.coverage['files'].items():
                if row['owner_ids']==[constant]:
                    (working/name).unlink(missing_ok=True)
            removed.add(constant)
            constant_class=metadata_identifiers.class_id('Constant')
            retained=[oid for oid in initial.pop(constant_class) if oid!=constant]
            if retained:
                initial[constant_class]=retained
        if partial_mode:
            dto,compiled=partial.prepare(stored=True,resource_cf=str(donor))
            sent=packet_objects(dto)
            partial.advance(dto,compiled)
            basis=partial.basis
        else:
            dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
            basis=complete.basis
        self.assertEqual(set(dto['new_ids']),{new,parent,child})
        self.assertEqual(set(dto['removed_ids']),removed)
        self.assertEqual(set(sent),{root,owner,new,parent,child})
        cls=metadata_identifiers.class_id('Subsystem')
        expected=list(initial.get(cls,()))+[parent]
        self.assertEqual(metadata_context.child_groups(sent[root][0][0]),initial|{cls:expected})
        self.assertEqual(metadata_context.child_groups(sent[parent][0][0]),{cls:[child]})
        self.assertEqual(native_object_reader.subsystem_content(sent[parent][1]),(owner,new))
        self.assertEqual(native_object_reader.subsystem_content(sent[child][1]),(new,))
        self.assertEqual(sent[new][1:],(bodies[new],{new+'.0':bodies[new+'.0']}))
        _,updated=partial.cache.load_state()
        with cf_records.open_compiler_image(updated) as image:
            self.assertFalse(removed&image.keys())
        for name,raw in ((path,parent_xml),(child_path,child_xml)):
            saved=(Path(basis['baseline_directory'])/name).read_bytes()
            self.assertTrue(xml_compare.file_equal(name,saved,raw))

    def verify_same_name_external_form_subsystem_rebinding(self,*,partial_mode,resource_cf=False,edit_subsystem=False):
        from crs_tools.metadata import native_object_reader
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from test_partial_resources import PartialResourceFamilyTests

        scenario,overrides=self.external_default_form_replacement()
        owner,old,new=(scenario[key] for key in ('owner','before','after'))
        _,_,records,_=self.install_external_source_tree(overrides=overrides)
        cube=f'ExternalDataSource.CRSFormExternalSourceRenamed.Cube.{records[owner]["name"]}'
        selector=f'{cube}.Form.{records[old]["name"]}'
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(owner)
        root=partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[root,old]))
        subsystem,name,raw=self.transfer_subsystem([selector,cube])
        path=f'Subsystems/{name}.xml'
        register(partial.working/'Configuration.xml','Subsystem',name)
        write(partial.working,path,raw)
        unaffected,other_name,other_raw=self.transfer_subsystem([cube],name='CRSUnrelatedFormSubsystem')
        other_path=f'Subsystems/{other_name}.xml'
        register(partial.working/'Configuration.xml','Subsystem',other_name)
        write(partial.working,other_path,other_raw)
        set_property(partial.working/other_path,'Comment',old)
        partial.oid=root
        dto,compiled=partial.prepare(stored=True)
        self.assertEqual(native_object_reader.subsystem_content(packet_objects(dto)[subsystem][1]),(old,owner))
        partial.advance(dto,compiled)
        _,source=partial.cache.load_state()
        original=cf_records.read_records(source,{unaffected,subsystem,'versions'})
        partial.oid=owner
        expected_sent={owner,new,subsystem}
        declaration=partial.coverage['objects'][old]['definition']['path']
        if partial_mode:
            working=partial.working
            if not edit_subsystem:
                (working/path).unlink()
        else:
            complete,_=self.complete_view(partial)
            working=complete.working
        options={}
        if resource_cf:
            donor,records=self.stage_native_external_records(working,source,scenario)
            options['resource_cf']=str(donor)
        else:
            form=working/declaration
            form.write_bytes(form.read_bytes().replace(old.encode(),new.encode()))
        expected_xml=raw
        expected_content=(new,owner)
        if edit_subsystem:
            text=(working/path).read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            properties=tree[0].find(Q+'Properties')
            properties.find(Q+'Comment').text='Edit with supplied form records'
            content=properties.find(Q+'Content')
            content[:]=list(reversed(content))
            expected_xml=xml_namespaces.render(tree,text,scopes).encode()
            expected_content=(owner,new)
            write(working,path,expected_xml)
            constant,definition=next((oid,row['definition']) for oid,row in partial.coverage['objects'].items()
                                     if row['definition'] and row['definition']['kind']=='Constant')
            if partial_mode:
                partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
                    baseline_id=partial.basis['baseline_id'],object_ids=[constant]))
            constant_path=definition['path']
            set_property(working/constant_path,'Comment','Ordinary edit in the same package')
            expected_sent.add(constant)
        if partial_mode:
            plan,compiled=partial.prepare(stored=True,**options)
            sent=packet_objects(plan)
            partial.advance(plan,compiled)
            self.assertEqual((working/path).exists(),edit_subsystem)
            basis=partial.basis
        else:
            original_xml=(working/path).read_bytes()
            plan,sent=complete.prepare_and_advance(direct_cache=True,**options)
            self.assertEqual((working/path).read_bytes(),original_xml)
            basis=complete.basis
        self.assertEqual(plan['new_ids'],[new])
        self.assertEqual(plan['removed_ids'],[old])
        self.assertEqual(set(sent),expected_sent)
        self.assertEqual(native_object_reader.subsystem_content(sent[subsystem][1]),expected_content)
        relations=native.metadata_relations(sent[subsystem][0][0][14])
        self.assertNotIn(old,relations)
        self.assertEqual(relations[new],0)
        if not partial_mode and not edit_subsystem:
            self.assertEqual(sent[subsystem][1],original[subsystem].replace(old.encode(),new.encode()))
        if resource_cf:
            self.assertEqual(sent[owner][1],records[owner])
            self.assertEqual(sent[new][1:],(records[new],{new+'.0':records[new+'.0']}))
        _,result=partial.cache.load_state()
        updated=cf_records.read_records(result,{unaffected,'versions'})
        self.assertEqual(updated[unaffected],original[unaffected])
        self.assertEqual(repository_cache.versions(updated['versions'])[unaffected],
                         repository_cache.versions(original['versions'])[unaffected])
        saved=(Path(basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,saved,expected_xml))
        if edit_subsystem:
            constant_xml=E.parse(Path(basis['baseline_directory'])/constant_path).getroot()[0]
            self.assertEqual(constant_xml.findtext(Q+'Properties/'+Q+'Comment'),'Ordinary edit in the same package')

    def verify_default_external_cube_form_transfer(self, *, partial_mode, existing_subsystem=False):
        from crs_tools.metadata import native_object_reader
        from crs_tools.repository import repository_metadata
        from crs_tools.metadata.forms.native_form_profiles import role_profiles as profiles
        from test_partial_resources import PartialResourceFamilyTests

        scenario,overrides=self.external_default_form_replacement(other_default=True)
        old_owner=scenario['owner']
        records=native_fixture('native_external_source_tree')['records']|overrides
        new_owner,new_spec=next((oid,row) for oid,row in records.items() if row['name']=='CRSNestedCube')
        group,slot=profiles()['Cube']['properties']['DefaultListForm']
        original=native.Parser(scenario['other_default']['body']).documents()[0]
        old_form=native.val(original[group][slot])
        new_form=scenario['after']
        _,_,_,originals=self.install_external_source_tree(overrides=overrides)
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(old_owner)
        root_id=partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[root_id,new_owner,old_form]))
        old_selector=f'ExternalDataSource.CRSFormExternalSourceRenamed.Cube.{records[old_owner]["name"]}.Form.ProbeForm'
        selector=f'ExternalDataSource.CRSFormExternalSourceRenamed.Cube.{new_spec["name"]}.Form.ProbeForm'
        references=[old_selector,selector.rsplit('.Form.',1)[0]] if existing_subsystem else [selector]
        child_name='CRSUnchangedChildSubsystem'
        subsystem,name,subsystem_xml=self.transfer_subsystem(references,children=[child_name] if existing_subsystem else ())
        subsystem_path=f'Subsystems/{name}.xml'
        if existing_subsystem:
            child,_,child_xml=self.transfer_subsystem([],name=child_name)
            write(partial.working,f'Subsystems/{name}/Subsystems/{child_name}.xml',child_xml)
            register(partial.working/'Configuration.xml','Subsystem',name)
            write(partial.working,subsystem_path,subsystem_xml)
            partial.oid=root_id
            dto,compiled=partial.prepare(stored=True)
            self.assertEqual(native_object_reader.subsystem_content(packet_objects(dto)[subsystem][1]),(old_form,new_owner))
            partial.advance(dto,compiled)
            partial.oid=old_owner
        if not partial_mode:
            complete,_=self.complete_view(partial)
        working=partial.working if partial_mode else complete.working
        configuration=working/'Configuration.xml'
        old_path=working/scenario['path']
        new_path=old_path.with_name(new_spec['name']+'.xml')
        old_file=old_path.with_suffix('')/'Forms/ProbeForm.xml'
        new_file=new_path.with_suffix('')/'Forms/ProbeForm.xml'
        write(working,new_file.relative_to(working).as_posix(),old_file.read_bytes().replace(old_form.encode(),new_form.encode()))
        for asset in old_file.with_suffix('').rglob('*'):
            if asset.is_file():
                destination=new_file.with_suffix('')/asset.relative_to(old_file.with_suffix(''))
                write(working,destination.relative_to(working).as_posix(),asset.read_bytes())
                asset.unlink()
        old_file.unlink()
        remove_registrations(old_path,('Form','ProbeForm'))
        set_property(old_path,'DefaultListForm','')
        raw=new_path.read_text(encoding='utf-8-sig')
        root,scopes=xml_namespaces.parse(raw)
        children=root[0].find(Q+'ChildObjects')
        if children is None:
            children=E.SubElement(root[0],Q+'ChildObjects')
        E.SubElement(children,Q+'Form').text='ProbeForm'
        new_path.write_bytes(xml_namespaces.render(root,raw,scopes).encode())
        set_property(new_path,'DefaultListForm',selector)
        write(working,subsystem_path,subsystem_xml.replace(old_selector.encode(),selector.encode()))
        if not existing_subsystem:
            register(configuration,'Subsystem',name)
        if partial_mode:
            result,_,published=partial.agent_prepare()
            plan=published['packet']
            payload=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent=packet_objects(dict(data=payload))
        else:
            plan,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertCountEqual(plan['new_ids'],[new_form] if existing_subsystem else [new_form,subsystem])
        self.assertEqual(plan['removed_ids'],[old_form])
        retained=scenario['before']
        expected_sent={old_owner,new_owner,new_form,retained,subsystem}
        self.assertEqual(set(sent),expected_sent if existing_subsystem else expected_sent|{root_id})
        self.assertEqual(native.val(sent[new_form][0][0][3]),new_owner)
        self.assertEqual(set(sent[new_form][2]),{new_form+'.0'})
        members=(new_form,new_owner) if existing_subsystem else (new_form,)
        self.assertEqual(native_object_reader.subsystem_content(sent[subsystem][1]),members)
        relations=native.metadata_relations(sent[subsystem][0][0][14])
        self.assertTrue(all(relations[member]==0 for member in members))
        self.assertNotIn(old_form,relations)
        if existing_subsystem:
            body=native.Parser(sent[subsystem][1].decode('utf-8-sig')).documents()
            collections=native_object_reader.stored_collections(body,'Subsystem')
            self.assertEqual(list(collections[metadata_identifiers.class_id('Subsystem')]),[child])
        for oid,assignment in ((old_owner,native.ZERO),(new_owner,new_form)):
            body=native.Parser(sent[oid][1].decode('utf-8-sig')).documents()[0]
            self.assertEqual(native.val(body[group][slot]),assignment)
        self.assertEqual(sent[retained][1:],(originals[retained],{}))
        metadata=sent[retained][0][0]
        self.assertEqual(native.val(metadata[10]),'0')
        self.assertEqual(repository_metadata.version_bytes(metadata,8)[16:],
                         zlib.crc32(originals[retained]).to_bytes(4,'little'))

    def transfer_subsystem(self,references,*,name='CRSTransferredFormSubsystem',children=()):
        fixture=json.loads((Path(__file__).with_name('fixtures')/'compiled_subsystems.json').read_text(encoding='utf-8'))
        template=next(row['xml'] for row in fixture['objects'] if row['parent_id']==fixture['root_id'])
        tree,scopes=xml_namespaces.parse(template)
        subsystem=str(uuid4())
        tree[0].set('uuid',subsystem)
        registered=tree[0].find(Q+'ChildObjects')
        registered[:]=[]
        for child in children:
            E.SubElement(registered,Q+'Subsystem').text=child
        properties=tree[0].find(Q+'Properties')
        properties.find(Q+'Name').text=name
        content=properties.find(Q+'Content')
        if content is None:
            content=E.SubElement(properties,Q+'Content')
        content[:]=[]
        for reference in references:
            E.SubElement(content,XR+'Item',
                         {'{http://www.w3.org/2001/XMLSchema-instance}type':'xr:MDObjectRef'}).text=reference
        return subsystem,name,xml_namespaces.render(tree,template,scopes).encode()

    def verify_default_external_cube_form_lifecycle(self, *, partial_mode, create):
        from crs_tools.metadata import native_identity
        from crs_tools.metadata.forms.native_form_profiles import role_profiles as profiles
        from crs_tools.repository import repository_metadata
        from test_partial_resources import PartialResourceFamilyTests

        target,overrides=self.external_default_form_replacement(other_default=True)
        owner=target['owner']
        group,slot=profiles()['Cube']['properties']['DefaultListForm']
        original=native.Parser(target['other_default']['body']).documents()[0]
        previous=native.val(original[group][slot])
        if partial_mode:
            _,_,_,originals=self.install_external_source_tree(overrides=overrides)
            partial=PartialResourceFamilyTests()
            partial.life=self.life
            partial.initialize(owner)
            if not create:
                partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
                    baseline_id=partial.basis['baseline_id'],object_ids=[previous]))
            working=partial.working
        else:
            complete,_,_,_,_,originals=self.complete_external_tree(overrides=overrides)
            working=complete.working
        path=working/target['path']
        prefix='ExternalDataSource.CRSFormExternalSourceRenamed.Cube.CRSFormCubeRenamed.Form.'
        if create:
            name='CRSAssignedCubeForm'
            replacement=target['after']
            raw=path.read_text(encoding='utf-8-sig')
            root,scopes=xml_namespaces.parse(raw)
            E.SubElement(root[0].find(Q+'ChildObjects'),Q+'Form').text=name
            path.write_bytes(xml_namespaces.render(root,raw,scopes).encode())
            for filename,encoded in target['files'].items():
                raw=base64.b64decode(encoded)
                if filename.endswith('/CRSNewCubeForm.xml'):
                    raw=raw.replace(b'<Name>CRSNewCubeForm</Name>',b'<Name>CRSAssignedCubeForm</Name>')
                write(working,filename.replace('/CRSNewCubeForm','/'+name),raw)
            set_property(path,'DefaultListForm',prefix+name)
            if not partial_mode:
                set_property(path,'Comment','New standard form')
        else:
            replacement=native.ZERO
            remove_registrations(path,('Form','ProbeForm'))
            form=path.with_suffix('')/'Forms/ProbeForm.xml'
            form.unlink()
            for file in form.with_suffix('').rglob('*'):
                if file.is_file():
                    file.unlink()
            set_property(path,'DefaultListForm','')
        if partial_mode:
            result,_,published=partial.agent_prepare()
            plan=published['packet']
            payload=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent=packet_objects(dict(data=payload))
        else:
            plan,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(plan['new_ids'],[replacement] if create else [])
        self.assertEqual(plan['removed_ids'],[] if create else [previous])
        if create:
            self.assertEqual(set(sent),{owner,replacement})
        else:
            retained=target['before']
            self.assertEqual(set(sent),{owner,retained})
            metadata = sent[retained][0][0]
            self.assertEqual(native.val(metadata[10]),'0')
            expected_crc=zlib.crc32(originals[retained]).to_bytes(4,'little')
            self.assertEqual(repository_metadata.version_bytes(metadata,8)[16:],expected_crc)
            self.assertEqual(sent[retained][1:],(originals[retained],{}))
        body=native.Parser(sent[owner][1].decode('utf-8-sig')).documents()[0]
        self.assertEqual(native.val(body[group][slot]),replacement)
        if create and not partial_mode:
            self.assertEqual(native.val(native_identity.common_identity([body],owner)[4]),'New standard form')

    def test_complete_renames_default_external_cube_form(self):
        self.verify_complete_default_external_cube_form(edit_layout=True)

    def test_complete_renames_default_external_cube_form_without_layout_edit(self):
        self.verify_complete_default_external_cube_form(edit_layout=False)

    def verify_complete_default_external_cube_form(self, *, edit_layout):
        from crs_tools.cache import repository_cache

        target=native_fixture('native_external_standalone_form_moves')['simple']
        owner,form=target['owner'],target['form']
        stream=form+'.0'
        captured=native_fixture('native_external_default_form_owner')
        complete,source,_,_,_,originals=self.complete_external_tree(overrides={owner:captured})
        self.assertIn(b'.Form.ProbeForm</DefaultListForm>',(complete.working/target['path']).read_bytes())
        if not edit_layout:
            target['target_files'].pop(target['edited_layout'])
        self.stage_external_default_form_rename(complete.working,target)
        dto,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(set(sent),{form})
        self.assertEqual(native.val(sent[form][0][0][9]),target['form_name'])
        self.assertEqual(set(sent[form][2]),{stream} if edit_layout else set())
        _,image,_=complete.cache.load()
        self.assertEqual(image[owner],originals[owner])
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        after=repository_cache.versions(image['versions'])
        self.assertEqual(after[owner],before[owner])
        self.assertEqual(after[stream]!=before[stream],edit_layout)

    def test_partial_renames_default_external_cube_form(self):
        self.verify_partial_default_external_cube_form(edit_layout=True)

    def test_partial_renames_default_external_cube_form_without_layout_edit(self):
        self.verify_partial_default_external_cube_form(edit_layout=False)

    def verify_partial_default_external_cube_form(self, *, edit_layout):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        target=native_fixture('native_external_standalone_form_moves')['simple']
        owner,form=target['owner'],target['form']
        stream=form+'.0'
        self.install_external_source_tree(overrides={owner:native_fixture('native_external_default_form_owner')})
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(owner)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[form]))
        self.assertIn(b'.Form.ProbeForm</DefaultListForm>',(partial.working/target['path']).read_bytes())
        if not edit_layout:
            target['target_files'].pop(target['edited_layout'])
        self.stage_external_default_form_rename(partial.working,target)
        _,source=partial.cache.load_state()
        result,_,published=partial.agent_prepare()
        self.assertFalse(published['packet']['new_ids'] or published['packet']['removed_ids'])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=data))
        self.assertEqual(set(sent),{form})
        self.assertEqual(native.val(sent[form][0][0][9]),target['form_name'])
        self.assertEqual(set(sent[form][2]),{stream} if edit_layout else set())
        keys={owner,'versions'}
        before=cf_records.read_records(source,keys)
        after=cf_records.read_records(Path(result['packet_file']).parent/'compiled/compiled.cf',keys)
        self.assertEqual(after[owner],before[owner])
        before_versions=repository_cache.versions(before['versions'])
        after_versions=repository_cache.versions(after['versions'])
        self.assertEqual(after_versions[owner],before_versions[owner])
        self.assertEqual(after_versions[stream]!=before_versions[stream],edit_layout)

    def verify_complete_standalone_form_move(self, mode):
        from crs_tools.exports import configuration_export
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.cache import repository_cache

        overrides=native_fixture('native_external_child_order')['source'] if mode=='mixed' else None
        complete,source,_,_,_,originals=self.complete_external_tree(overrides=overrides)
        target=native_fixture('native_external_standalone_form_moves')[mode]
        owner,form=target['owner'],target['form']
        stream=form+'.0'
        expected={form}
        if mode=='mixed':
            _,_,declarations,_=configuration_export.inventory(complete.working)
            constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[constant]['path'],'Comment','Normal edit with external form reorder')
            expected.update({owner,constant})
        self.stage_external_removal_and_rename(complete.working,target)
        dto,sent=complete.prepare_and_advance(direct_cache=True)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        header,body,streams=sent[form]
        self.assertEqual(native.val(header[0][9]),target['form_name'])
        self.assertIn(target['form_name'].encode(),body)
        self.assertEqual(set(streams),{stream})
        self.assertNotEqual(streams[stream],originals[stream])
        self.assertEqual(native.val(native_form_reader.bundle(streams[stream])[2]),
            native.val(native_form_reader.bundle(originals[stream])[2]))
        platform=self.life.request['platform']
        prior=native_collections.groups(originals[owner],owner,'Cube',platform)[1]
        positions={oid:index for cls,children in target['orders'].items() for index,oid in enumerate(children)
                   if prior[cls].index(oid)!=index}
        self.assertEqual(set(sent),expected|positions.keys())
        for oid,index in positions.items():
            self.assertEqual(int(native.val(sent[oid][0][0][10])),index)
            if oid!=form:
                self.assertEqual(sent[oid][1:],(originals[oid],{}))
        if mode=='mixed':
            self.assertIn(target['comment'].encode(),sent[owner][1])
            self.assertEqual(native_collections.groups(sent[owner][1],owner,'Cube',platform)[1],target['orders'])
        _,image,_=complete.cache.load()
        for key in originals.keys()-expected-{stream}:
            self.assertEqual(image[key],originals[key])
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        after=repository_cache.versions(image['versions'])
        if mode=='simple':
            self.assertEqual(after[owner],before[owner])
        self.assertNotEqual(after[stream],before[stream])

    def verify_external_child_order_packet(self, sent, cube, target, records, before, *, extras=()):
        positions={oid:index for children in target['orders'].values() for index,oid in enumerate(children)}
        self.assertEqual(set(sent),{cube,*positions}|set(extras))
        self.assertEqual(sent[cube][1:],(records[cube],{}))
        for oid,index in positions.items():
            docs,body,streams=sent[oid]
            self.assertEqual(int(native.val(docs[0][10])),index)
            if oid in target['new_ids']:
                self.assertEqual((body,streams),(records[oid],{oid+'.0':records[oid+'.0']}))
            else:
                self.assertEqual((body,streams),(before[oid],{}))

    def test_partial_reorders_existing_external_children(self):
        self.verify_partial_external_child_order('order')

    def test_partial_reorders_external_children_and_inserts_a_form(self):
        self.verify_partial_external_child_order('mixed')

    def verify_partial_external_child_order(self, mode):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        captured=native_fixture('native_external_child_order')
        self.install_external_source_tree(overrides=captured['source'])
        cube=captured['cube']
        target=captured['targets'][mode]
        existing={oid for children in target['orders'].values() for oid in children}-set(target['new_ids'])
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(cube)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(existing)))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,target)
        if mode=='order':
            stale=self.life.case.work/'native-external-original-child-order.cf'
            cf_records.replace_records(donor,stale,cf_records.read_records(source,{cube}))
            with self.assertRaisesRegex(ValueError,'differs from the planned child registrations'):
                partial.prepare(resource_cf=stale)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[cube])
        self.assertEqual(set(published['packet']['new_ids']),set(target['new_ids']))
        self.assertFalse(published['packet']['removed_ids'])
        body=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        original=cf_records.read_records(source,existing)
        self.verify_external_child_order_packet(packet_objects(dict(data=body)),cube,target,records,original)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(after.keys()-before.keys(),records.keys()-before.keys())
        self.assertEqual({key for key in before if before[key]!=after[key]},{cube,'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions if old_versions[key]!=new_versions[key]},{cube})

    def test_complete_reorders_existing_external_children(self):
        self.verify_complete_external_child_order('order')

    def test_complete_reorders_external_children_and_inserts_a_form_with_regular_edit(self):
        self.verify_complete_external_child_order('mixed')

    def verify_complete_external_child_order(self, mode):
        from crs_tools.exports import configuration_export

        captured=native_fixture('native_external_child_order')
        complete,source,_,_,_,originals=self.complete_external_tree(overrides=captured['source'])
        cube=captured['cube']
        target=captured['targets'][mode]
        donor,records=self.stage_native_external_records(complete.working,source,target)
        extras=set()
        if mode=='mixed':
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external registration order')
            extras.add(oid)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],[cube])
        self.assertEqual(set(dto['new_ids']),set(target['new_ids']))
        self.assertFalse(dto['removed_ids'])
        self.verify_external_child_order_packet(sent,cube,target,records,originals,extras=extras)
        _,image,_=complete.cache.load()
        for key in originals.keys()-{cube}:
            self.assertEqual(image[key],originals[key])

    def verify_external_provider_lifecycle_packet(self, sent, captured, records, before, *, extras=()):
        from crs_tools.changes import bootstrap_context

        provider=captured['source_id']
        platform=self.life.request['platform']
        prior=native_collections.groups(before[provider],provider,'ExternalDataSource',platform)[1]
        final=native_collections.groups(records[provider],provider,'ExternalDataSource',platform)[1]
        positions={}
        for cls, children in final.items():
            previous={oid:index for index,oid in enumerate(prior.get(cls,()))}
            positions.update({oid:index for index,oid in enumerate(children)
                              if oid in previous and previous[oid]!=index})
        self.assertEqual(len(positions),5)
        self.assertEqual(set(sent),{provider,*captured['new_ids']}|positions.keys()|set(extras))
        for oid in (provider,*captured['new_ids']):
            streams={oid+'.0':records[oid+'.0']} if oid+'.0' in records else {}
            self.assertEqual(sent[oid][1:],(records[oid],streams))
        for oid,index in positions.items():
            docs,body,streams=sent[oid]
            self.assertEqual(int(native.val(docs[0][10])),index)
            self.assertEqual((body,streams),(before[oid],{}))
        raw=base64.b64decode(captured['files'][captured['source_path']])
        members,_=bootstrap_context.external_function_declarations(raw,provider)
        catalogue=native_fixture('native_whole_external_source')['provider']['xml']
        reference=E.fromstring(base64.b64decode(catalogue))[0].attrib['uuid']
        self.assertIn(reference,native.metadata_relations(sent[provider][0][0][14]))
        return native_external_functions.external_function_signature(
            native_external_functions.describe_external_functions(records[provider],provider,members))

    def verify_external_provider_order_packet(self, sent, provider, target, originals, *, mixed):
        platform=self.life.request['platform']
        before=native_collections.groups(originals[provider],provider,'ExternalDataSource',platform)[1]
        orders=target['orders']
        positions={oid:index for cls,children in orders.items() for index,oid in enumerate(children)
                   if before[cls].index(oid)!=index}
        self.assertEqual(len(positions),6)
        self.assertEqual(set(sent),{provider,*positions})
        body=sent[provider][1]
        self.assertEqual(native_collections.groups(body,provider,'ExternalDataSource',platform)[1],orders)
        original=originals[provider]
        if mixed:
            self.assertEqual(body,base64.b64decode(target['records'][provider]))
        else:
            ownership={oid:cls for cls,children in orders.items() for oid in children}
            self.assertEqual(body,native_collections.replace_members(
                original,provider,'ExternalDataSource',platform,ownership,orders,{}))
        for oid,index in positions.items():
            docs,body,streams=sent[oid]
            self.assertEqual(int(native.val(docs[0][10])),index)
            self.assertEqual((body,streams),(originals[oid],{}))
        return positions.keys()

    def test_partial_projects_external_provider_order(self):
        self.verify_partial_provider_order(mixed=False)

    def test_partial_validates_external_provider_order_with_property_edit(self):
        self.verify_partial_provider_order(mixed=True)

    def verify_partial_provider_order(self, *, mixed):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        provider,_,_,originals=self.install_external_source_tree()
        captured=native_fixture('native_external_provider_order')
        target=captured['variants']['mixed' if mixed else 'order']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(provider)
        _,source=partial.cache.load_state()
        options={}
        if mixed:
            donor,records=self.stage_native_external_records(partial.working,source,target)
            platform=self.life.request['platform']
            groups=native_collections.groups(originals[provider],provider,'ExternalDataSource',platform)[1]
            ownership={oid:cls for cls,children in groups.items() for oid in children}
            stale=native_collections.replace_members(records[provider],provider,'ExternalDataSource',platform,
                ownership,groups,{})
            wrong=self.life.case.work/'native-external-provider-stale-order.cf'
            cf_records.replace_records(donor,wrong,{provider:stale})
            with self.assertRaisesRegex(ValueError,'differs from the planned child registrations'):
                partial.prepare(resource_cf=wrong)
            options['resource_cf']=str(donor)
        else:
            path=captured['path']
            write(partial.working,path,base64.b64decode(target['files'][path]))
        result,_,published=partial.agent_prepare(**options)
        self.assertFalse(published['packet']['new_ids'] or published['packet']['removed_ids'])
        self.assertEqual(result['plan'].get('supplied_external_bodies',[]),[provider] if mixed else [])
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        moved=self.verify_external_provider_order_packet(packet_objects(dict(data=data)),provider,target,originals,mixed=mixed)
        compiled=Path(result['packet_file']).parent/'compiled'
        review=json.loads((compiled/'review.json').read_bytes())
        self.assertEqual(review['collection_position_ids'],sorted(moved))
        _,before=cf_records.record_fingerprints(source)
        _,after=cf_records.record_fingerprints(compiled/'compiled.cf')
        prior=repository_cache.versions(before['versions'])
        final=repository_cache.versions(after['versions'])
        self.assertEqual({key for key in prior if prior[key]!=final[key]},{provider})

    def test_complete_projects_external_provider_order(self):
        self.verify_complete_provider_order(mixed=False)

    def test_complete_validates_external_provider_order_with_property_edit(self):
        self.verify_complete_provider_order(mixed=True)

    def verify_complete_provider_order(self, *, mixed):
        complete,source,provider,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_provider_order')
        target=captured['variants']['mixed' if mixed else 'order']
        options={}
        if mixed:
            options['resource_cf'],_=self.stage_native_external_records(complete.working,source,target)
        else:
            path=captured['path']
            write(complete.working,path,base64.b64decode(target['files'][path]))
        dto,sent=complete.prepare_and_advance(direct_cache=True,**options)
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(dto.get('supplied_external_bodies',[]),[provider] if mixed else [])
        self.verify_external_provider_order_packet(sent,provider,target,originals,mixed=mixed)
        _,image,_=complete.cache.load()
        for key in originals.keys()-{provider}:
            self.assertEqual(image[key],originals[key])

    def test_partial_composes_native_external_provider_properties_functions_and_branches(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_whole_external_source_provider(native_fixture('native_whole_external_source'))
        _,_,_,originals=self.install_external_source_tree()
        captured=native_fixture('native_external_provider_lifecycle')
        provider=captured['source_id']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(provider)
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=sorted(captured['retired'])))
        _,source=partial.cache.load_state()
        donor,records=self.stage_native_external_records(partial.working,source,captured)
        stale=self.life.case.work/'native-external-provider-with-stale-comment.cf'
        desired=b'Native external source with changed functions and branches'
        self.assertIn(desired,records[provider])
        cf_records.replace_records(donor,stale,{provider:records[provider].replace(desired,b'Old comment')})
        with self.assertRaisesRegex(ValueError,'differs from whole target file: .*CRSFormExternalSourceRenamed.xml'):
            partial.prepare(resource_cf=stale)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['supplied_external_bodies'],[provider])
        self.assertFalse(result['plan'].get('supplied_external_tables'))
        self.assertEqual(result['plan']['created_external_branches'],captured['branches'])
        self.assertEqual(set(published['packet']['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(published['packet']['removed_ids']),captured['retired'].keys())
        data=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        proof=self.verify_external_provider_lifecycle_packet(packet_objects(dict(data=data)),captured,records,originals)
        self.assertEqual(result['plan']['supplied_external_functions'],{provider:proof})
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,prior=cf_records.record_fingerprints(source)
        after,current=cf_records.record_fingerprints(compiled)
        self.assertEqual(before.keys()-after.keys(),set(captured['removed_records']))
        self.assertEqual(after.keys()-before.keys(),records.keys()-before.keys())
        self.assertEqual({key for key in before.keys()&after.keys() if before[key]!=after[key]},{provider,'versions'})
        old_versions=repository_cache.versions(prior['versions'])
        new_versions=repository_cache.versions(current['versions'])
        self.assertEqual({key for key in old_versions.keys()&new_versions.keys() if old_versions[key]!=new_versions[key]},{provider})

    def test_complete_composes_native_external_provider_properties_functions_and_branches(self):
        self.verify_complete_native_external_provider_lifecycle(mixed=False)

    def test_complete_composes_native_external_provider_lifecycle_with_regular_edit(self):
        self.verify_complete_native_external_provider_lifecycle(mixed=True)

    def verify_complete_native_external_provider_lifecycle(self, *, mixed):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        self.install_whole_external_source_provider(native_fixture('native_whole_external_source'))
        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_provider_lifecycle')
        provider=captured['source_id']
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external source branches')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],[provider])
        self.assertFalse(dto.get('supplied_external_tables'))
        self.assertEqual(dto['created_external_branches'],captured['branches'])
        self.assertEqual(set(dto['new_ids']),set(captured['new_ids']))
        self.assertEqual(set(dto['removed_ids']),captured['retired'].keys())
        proof=self.verify_external_provider_lifecycle_packet(sent,captured,records,originals,extras=extras)
        self.assertEqual(dto['supplied_external_functions'],{provider:proof})
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        deleted=set(captured['removed_records'])
        self.assertTrue(deleted.isdisjoint(image.keys()|versions.keys()))
        for key in originals.keys()-{provider}-deleted:
            self.assertEqual(image[key],originals[key])
            if key not in sent:
                self.assertEqual(versions[key],before[key])

    def test_complete_renames_external_owners_with_regular_edit(self):
        self.verify_complete_native_external_owner_renames(mixed=True)

    def verify_complete_native_external_owner_renames(self, *, mixed):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_owner_renames')
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external owner renames')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted(captured['owners']))
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.verify_external_owner_rename_packet(sent,captured,records,originals,extras=extras)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        for key in originals.keys()-records.keys():
            self.assertEqual(image[key],originals[key])
            if key not in sent:
                self.assertEqual(versions[key],before[key])

    def test_complete_composes_existing_external_form_files_with_regular_edit(self):
        self.verify_complete_native_existing_form_files(mixed=True)

    def verify_complete_native_existing_form_files(self, *, mixed):
        from unittest.mock import patch

        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_existing_form_edits')
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external form files')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        prepare=ibcmd_backend.Compiler.prepare
        prepared_versions={}

        def capture_versions(compiler,*args,**kwargs):
            prepare(compiler,*args,**kwargs)
            prepared_versions.update(repository_cache.versions(compiler.after['versions']))

        with patch.object(ibcmd_backend.Compiler,'prepare',capture_versions):
            dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted(captured['owners']))
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.verify_existing_external_form_packet(sent,captured,records,originals,extras=extras)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        forms=captured['forms']
        edited=set(captured['owners'])|{forms['declaration'],forms['layout']+'.0',forms['module']+'.0'}
        for key in originals.keys()-edited:
            self.assertEqual((image[key],prepared_versions[key]),(originals[key],before[key]))
            if key not in sent:
                self.assertEqual(versions[key],before[key])

    def verify_complete_native_form_renames(self, *, mixed):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_form_renames')
        cube,table,edited,unchanged=(captured[key] for key in ('cube','table','edited','unchanged'))
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external form renames')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted({cube,table}))
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.verify_external_form_rename_packet(sent,captured,records,extras=extras)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        for key in originals.keys()-{cube,table,edited,unchanged,edited+'.0'}:
            self.assertEqual((image[key],versions[key]),(originals[key],before[key]))

    def test_complete_composes_external_form_removals_with_regular_edit(self):
        self.verify_complete_native_form_removals(mixed=True)

    def test_complete_removes_last_form_with_external_owner_edit(self):
        self.verify_complete_native_form_removals(mixed=False,replacement=False)

    def verify_complete_native_form_removals(self, *, mixed, replacement=True):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_form_removals')
        if not replacement:
            cube,=captured['branches'].values()
            table,=set(captured['retired'].values())-{cube}
            captured.update(branches={},
                retired={oid:parent for oid,parent in captured['retired'].items() if parent==table},
                files={name:raw for name,raw in captured['files'].items() if '/Tables/' in name},
                records={table:captured['records'][table]},versions={table:captured['versions'][table]})
        branches=captured['branches']
        retired=captured['retired']
        owners=set(retired.values())
        donor,records=self.stage_native_external_records(complete.working,source,captured)
        extras=set()
        if mixed:
            _,_,declarations,_=configuration_export.inventory(complete.working)
            oid=next(key for key,row in declarations.items() if row['kind']=='Constant')
            set_property(complete.working/declarations[oid]['path'],'Comment','Normal edit with external form removals')
            extras.add(oid)
        before=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['supplied_external_bodies'],sorted(owners))
        self.assertEqual(dto.get('created_external_branches',{}),branches)
        self.assertEqual(set(dto['new_ids']),branches.keys())
        self.assertEqual(set(dto['removed_ids']),retired.keys())
        self.assertEqual(set(sent),owners|branches.keys()|extras)
        for oid in owners|branches.keys():
            self.assertEqual(sent[oid][1],records[oid])
        for oid in branches:
            self.assertEqual(sent[oid][2],{oid+'.0':records[oid+'.0']})
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(image['versions'])
        deleted=retired.keys()|{oid+'.0' for oid in retired}
        self.assertTrue(deleted.isdisjoint(image.keys()|versions.keys()))
        for key in originals.keys()-owners-deleted:
            self.assertEqual((image[key],versions[key]),(originals[key],before[key]))

    def stage_external_table_with_form(self, working, owner_path, captured):
        files={name:base64.b64decode(raw) for name,raw in captured['files'].items()}
        self.stage_external_table_creation(working,owner_path,
            dict(captured,xml=captured['files'][captured['path']]),'Table')
        for name,raw in files.items():
            write(working,name,raw)
        return files

    def external_table_form_capture(self, *, with_help):
        captured=native_fixture('native_external_table_with_form')
        if with_help:
            help_fixture=native_fixture('native_external_table_form_help')
            for key,rows in help_fixture.items():
                captured[key].update(rows)
        return captured

    def test_partial_creates_external_table_with_managed_form_and_module(self):
        self.verify_partial_external_table_with_managed_form(with_help=False)

    def test_partial_creates_external_table_with_managed_form_help(self):
        self.verify_partial_external_table_with_managed_form(with_help=True)

    def verify_partial_external_table_with_managed_form(self, *, with_help):
        from crs_tools.repository import metadata_context
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=self.external_table_form_capture(with_help=with_help)
        oid,parent,form=(captured[key] for key in ('id','parent_id','form_id'))
        stream=form+'.0'
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(parent)
        owner_path=partial.coverage['objects'][parent]['definition']['path']
        files=self.stage_external_table_with_form(partial.working,owner_path,captured)
        _,source=partial.cache.load_state()
        saved=cf_records.read_cf(source)
        records={key:base64.b64decode(raw) for key,raw in captured['records'].items()}
        versions=repository_cache.versions(saved['versions'])|captured['versions']
        updates=records|{'versions':repository_cache.version_bytes(versions)}
        donor=self.life.case.work/'native-external-table-with-form.cf'
        cf_records.replace_records(source,donor,updates)
        incomplete=self.life.case.work/'table-with-form-without-layout.cf'
        del versions[stream]
        cf_records.replace_records(donor,incomplete,{'versions':repository_cache.version_bytes(versions)},{stream})
        with self.assertRaisesRegex(ValueError,'differs from verified managed form stream inventory'):
            partial.prepare(resource_cf=incomplete)
        path=captured['path']
        (partial.working/path).write_bytes(files[path].replace(b'<Form>NewTableForm</Form>',b''))
        for name in files.keys()-{path}:
            (partial.working/name).unlink()
        with self.assertRaisesRegex(ValueError,'differs from declared child registrations'):
            partial.prepare(resource_cf=donor)
        for name,raw in files.items():
            write(partial.working,name,raw)
        module=next(name for name in files if name.endswith('.bsl'))
        (partial.working/module).write_bytes(files[module].replace(b'New external table',b'Mismatched form module'))
        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
            partial.prepare(resource_cf=donor)
        (partial.working/module).write_bytes(files[module])
        if with_help:
            help_key=form+'.1'
            without_help=self.life.case.work/'table-with-form-without-help.cf'
            unversioned=self.life.case.work/'table-with-unversioned-form-help.cf'
            versions[stream]=captured['versions'][stream]
            del versions[help_key]
            version_record={'versions':repository_cache.version_bytes(versions)}
            cf_records.replace_records(donor,without_help,version_record,{help_key})
            with self.assertRaisesRegex(ValueError,'differs from verified managed form stream inventory'):
                partial.prepare(resource_cf=without_help)
            cf_records.replace_records(donor,unversioned,version_record)
            with self.assertRaisesRegex(ValueError,'stream inventory differs from its versions'):
                partial.prepare(resource_cf=unversioned)
            help_files={name:raw for name,raw in files.items() if '/Ext/Help' in name}
            for name in help_files:
                (partial.working/name).unlink()
            with self.assertRaisesRegex(ValueError,'differs from verified managed form stream inventory'):
                partial.prepare(resource_cf=donor)
            for name,raw in help_files.items():
                write(partial.working,name,raw)
            page=next(name for name in help_files if name.endswith('.html'))
            (partial.working/page).write_bytes(files[page].replace(b'table form help',b'table form text'))
            with self.assertRaisesRegex(ValueError,'differs from whole target file'):
                partial.prepare(resource_cf=donor)
            (partial.working/page).write_bytes(files[page])
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(set(published['packet']['new_ids']),{oid,form})
        self.assertEqual(reads['streams'],[])
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),{parent,oid,form})
        self.assertEqual(sent[oid][1],records[oid])
        form_streams={name:raw for name,raw in records.items() if name.startswith(form+'.')}
        self.assertEqual(sent[form][1:],(records[form],form_streams))
        self.assertIn(form,{child for child,_ in metadata_context.children(sent[oid][0][0])})
        self.assertEqual(native.val(sent[form][0][0][3]),oid)
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual(after.keys()-before.keys(),{oid,form}|form_streams.keys())
        self.assertEqual({key for key in before if before[key]!=after[key]},{parent,'versions'})

    def test_complete_creates_external_table_with_managed_form_and_module(self):
        self.verify_complete_external_table_with_managed_form(with_help=False)

    def test_complete_creates_external_table_with_managed_form_help(self):
        self.verify_complete_external_table_with_managed_form(with_help=True)

    def verify_complete_external_table_with_managed_form(self, *, with_help):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=self.external_table_form_capture(with_help=with_help)
        oid,parent,form=(captured[key] for key in ('id','parent_id','form_id'))
        _,_,declarations,_=configuration_export.inventory(complete.working)
        self.stage_external_table_with_form(complete.working,declarations[parent]['path'],captured)
        constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
        set_property(complete.working/declarations[constant]['path'],'Comment','Ordinary edit with an external table and form')
        saved=cf_records.read_cf(source)
        records={key:base64.b64decode(raw) for key,raw in captured['records'].items()}
        versions=repository_cache.versions(saved['versions'])
        donor=self.life.case.work/'native-complete-external-table-with-form.cf'
        cf_records.replace_records(source,donor,
            records|{'versions':repository_cache.version_bytes(versions|captured['versions'])})
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['created_external_branches'],{oid:parent})
        self.assertEqual(set(dto['new_ids']),{oid,form})
        self.assertEqual(set(sent),{parent,oid,form,constant})
        self.assertEqual(sent[oid][1],records[oid])
        form_streams={name:raw for name,raw in records.items() if name.startswith(form+'.')}
        self.assertEqual(sent[form][1:],(records[form],form_streams))
        _,image,_=complete.cache.load()
        current=repository_cache.versions(image['versions'])
        for key in originals.keys()-{parent}:
            self.assertEqual((image[key],current[key]),(originals[key],versions[key]))

    def stage_external_cube_branch(self, working, owner_path, captured):
        files={name:base64.b64decode(raw) for name,raw in captured['files'].items()}
        for field in ('table_id','cube_id'):
            row=captured['members'][captured[field]]
            path=row['path']
            self.stage_external_table_creation(working,owner_path,dict(path=path,xml=captured['files'][path]),row['kind'])
        for name,raw in files.items():
            write(working,name,raw)

    def external_cube_branch_donor(self, source, captured):
        from crs_tools.cache import repository_cache

        saved=cf_records.read_cf(source)
        records={key:base64.b64decode(raw) for key,raw in captured['records'].items()}
        versions=repository_cache.versions(saved['versions'])
        donor=self.life.case.work/'native-external-cube-branch.cf'
        cf_records.replace_records(source,donor,
            records|{'versions':repository_cache.version_bytes(versions|captured['versions'])})
        return donor,records,saved

    def verify_external_cube_branch_packet(self, captured, sent, records, saved, *, orders=None):
        from crs_tools.repository import metadata_context

        parent=captured['parent_id']
        branches=captured['table_id'],captured['cube_id']
        platform=self.life.request['platform']
        old=native_collections.groups(saved[parent],parent,'ExternalDataSource',platform)[1]
        registered=native_collections.groups(sent[parent][1],parent,'ExternalDataSource',platform)[1]
        if orders is None:
            orders={cls:list(children) for cls,children in old.items()}
            for oid in branches:
                cls=metadata_identifiers.class_id(captured['members'][oid]['kind'])
                orders[cls].append(oid)
        self.assertEqual(registered,orders)
        positioned={}
        retained=set()
        for cls,children in orders.items():
            prior={oid:index for index,oid in enumerate(old[cls])}
            for index,oid in enumerate(children):
                if oid in prior and prior[oid]==index:
                    continue
                positioned[oid]=index
                if oid in prior:
                    retained.add(oid)
        self.assertEqual(set(sent),{parent,*captured['members'],*retained})
        for oid,index in positioned.items():
            self.assertEqual(int(native.val(sent[oid][0][0][10])),index)
        for oid in retained:
            self.assertEqual(sent[oid][1:],(saved[oid],{}))
        for oid,row in captured['members'].items():
            docs,body,streams=sent[oid]
            self.assertEqual(body,records[oid])
            self.assertEqual(native.val(docs[0][3]),row['parent_id'])
            self.assertEqual(set(metadata_context.children(docs[0])),{
                (child,metadata_identifiers.class_id(v['kind']) if v['kind']!='Form'
                else native.val(sent[child][0][0][2]))
                for child,v in captured['members'].items() if v['parent_id']==oid})
            expected={oid+'.0':records[oid+'.0']} if row['kind']=='Form' else {}
            self.assertEqual(streams,expected)
        return retained

    def test_partial_creates_cube_branch_and_table_under_same_source(self):
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_cube_branch')
        parent,cube=captured['parent_id'],captured['cube_id']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(parent)
        self.stage_external_cube_branch(partial.working,partial.coverage['objects'][parent]['definition']['path'],captured)
        _,source=partial.cache.load_state()
        donor,records,saved=self.external_cube_branch_donor(source,captured)
        dim=next(oid for oid,row in captured['members'].items() if row['kind']=='DimensionTable')
        broken=native_collections.project_members(records[cube],cube,'Cube',partial.state['platform'],records.keys()-{dim})
        incomplete=self.life.case.work/'native-cube-without-dimension-registration.cf'
        cf_records.replace_records(donor,incomplete,{cube:broken})
        with self.assertRaisesRegex(ValueError,'omitted a selected external table registration: '+dim):
            partial.prepare(resource_cf=incomplete)
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(set(published['packet']['new_ids']),set(captured['members']))
        self.assertEqual(result['plan']['created_external_branches'],{cube:parent,captured['table_id']:parent})
        self.assertEqual(reads['streams'],[])
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        self.verify_external_cube_branch_packet(captured,packet_objects(dict(data=encoded)),records,saved)

    def test_complete_creates_cube_branch_and_table_under_same_source(self):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_cube_branch')
        parent=captured['parent_id']
        _,_,declarations,_=configuration_export.inventory(complete.working)
        self.stage_external_cube_branch(complete.working,declarations[parent]['path'],captured)
        donor,records,saved=self.external_cube_branch_donor(source,captured)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(set(dto['new_ids']),set(captured['members']))
        self.assertEqual(dto['created_external_branches'],{captured[field]:parent for field in ('cube_id','table_id')})
        self.verify_external_cube_branch_packet(captured,sent,records,saved)
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(saved['versions'])
        after=repository_cache.versions(image['versions'])
        for key in originals.keys()-{parent}:
            self.assertEqual((image[key],after[key]),(originals[key],versions[key]))

    def test_partial_creates_and_reorders_external_branches(self):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture('native_external_cube_branch')
        target=native_fixture('native_external_branch_creation_and_order')
        parent=captured['parent_id']
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(parent)
        self.stage_external_cube_branch(partial.working,target['path'],captured)
        write(partial.working,target['path'],base64.b64decode(target['xml']))
        _,source=partial.cache.load_state()
        donor,records,saved=self.external_cube_branch_donor(source,captured)
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(set(published['packet']['new_ids']),set(captured['members']))
        self.assertFalse(published['packet']['removed_ids'])
        self.assertFalse(result['plan'].get('supplied_external_bodies'))
        self.assertFalse(reads['streams'])
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        retained=self.verify_external_cube_branch_packet(captured,packet_objects(dict(data=encoded)),records,saved,
            orders=target['orders'])
        self.assertEqual(len(retained),6)
        compiled=Path(result['packet_file']).parent/'compiled'
        review=json.loads((compiled/'review.json').read_bytes())
        self.assertEqual(review['collection_position_ids'],sorted(retained))
        before=repository_cache.versions(saved['versions'])
        final=cf_records.read_cf(compiled/'compiled.cf')
        after=repository_cache.versions(final['versions'])
        self.assertEqual({key for key in saved if saved[key]!=final[key]},{parent,'versions'})
        self.assertEqual({key for key in before if before[key]!=after[key]},{parent})

    def test_complete_creates_and_reorders_external_branches(self):
        complete,source,_,_,_,originals=self.complete_external_tree()
        captured=native_fixture('native_external_cube_branch')
        target=native_fixture('native_external_branch_creation_and_order')
        self.stage_external_cube_branch(complete.working,target['path'],captured)
        write(complete.working,target['path'],base64.b64decode(target['xml']))
        donor,records,saved=self.external_cube_branch_donor(source,captured)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(set(dto['new_ids']),set(captured['members']))
        self.assertFalse(dto['removed_ids'])
        self.assertFalse(dto.get('supplied_external_bodies'))
        retained=self.verify_external_cube_branch_packet(captured,sent,records,saved,orders=target['orders'])
        self.assertEqual(len(retained),6)
        _,image,_=complete.cache.load()
        for key in originals.keys()-{captured['parent_id']}:
            self.assertEqual(image[key],originals[key])

    def stage_whole_external_source(self, working, captured, source, root, objects, *, register_root=True):
        from crs_tools.repository import metadata_context
        from crs_tools.cache import repository_cache

        oid=captured['source_id']
        path=captured['members'][oid]['path']
        if register_root:
            register(working/'Configuration.xml','ExternalDataSource',Path(path).stem)
        for name,value in captured['files'].items():
            write(working,name,base64.b64decode(value))
        saved=cf_records.read_cf(source)
        existing=dict(metadata_context.children(objects[root][0]))
        cls=metadata_identifiers.class_id('ExternalDataSource')
        groups=native_collections.groups(saved[root],root,'Configuration',self.life.request['platform'])[1]
        body=native_collections.replace_members(saved[root],root,'Configuration',self.life.request['platform'],
            existing,{cls:[*groups[cls],oid]},{oid:cls})
        records={key:base64.b64decode(raw) for key,raw in captured['records'].items()}
        versions=repository_cache.versions(saved['versions'])
        donor=self.life.case.work/'native-whole-external-source.cf'
        cf_records.replace_records(source,donor,
            records|{root:body,'versions':repository_cache.version_bytes(versions|captured['versions'])})
        return donor,records,saved

    def install_whole_external_source_provider(self, captured):
        provider=captured['provider']
        path=provider['path']
        register(self.life.root_source(),'Catalog',Path(path).stem)
        write(self.life.working,path,base64.b64decode(provider['xml']))
        self.life.promote_locally(self.life.prepare())

    def create_root_constant_with_external_source(self, working, raw, original_name, *, register_root=True):
        name='ConstantWithWholeExternalSource'
        oid=str(uuid4())
        text=raw.decode('utf-8-sig').replace(original_name,name)
        tree,scopes=xml_namespaces.parse(text)
        tree[0].set('uuid',oid)
        for element in tree[0].iter():
            if element.tag in (XR+'TypeId',XR+'ValueId'):element.text=str(uuid4())
        write(working,f'Constants/{name}.xml',xml_namespaces.render(tree,text,scopes).encode())
        if register_root:
            register(working/'Configuration.xml','Constant',name)
            set_property(working/'Configuration.xml','Version','9.0.0.1')
        return oid

    def verify_mixed_native_root(self, sent, root, constant):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_configuration_reader

        docs,body,_=sent[root]
        self.assertIn(constant,{key for key,_ in metadata_context.children(docs[0])})
        self.assertEqual(native_configuration_reader.configuration_version(
            native.Parser(body.decode('utf-8-sig')).documents(),root,self.life.request['platform']),'9.0.0.1')

    def verify_whole_external_source_packet(self, captured, sent, records, root):
        from crs_tools.repository import metadata_context

        oid=captured['source_id']
        self.assertIn(oid,{child for child,_ in metadata_context.children(sent[root][0][0])})
        for key,row in captured['members'].items():
            docs,body,streams=sent[key]
            self.assertEqual(body,records[key])
            self.assertEqual(native.val(docs[0][3]),root if key==oid else row['parent_id'])
            self.assertEqual(streams,{key+'.0':records[key+'.0']} if row['kind']=='Form' else {})

    def test_partial_creates_whole_external_source_from_native_cf(self):
        self.verify_partial_whole_external_source(mixed=False)

    def test_partial_creates_whole_external_source_and_new_constant(self):
        self.verify_partial_whole_external_source(mixed=True)

    def test_partial_creates_whole_external_source_with_root_plan(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import root_registration_edits
        from test_partial_resources import PartialResourceFamilyTests

        captured=native_fixture('native_whole_external_source')
        self.install_whole_external_source_provider(captured)
        peer,_,_,_=self.install_external_source_tree()
        root=self.life.oid
        self.hide_declarations(root, peer)
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(root)
        self.assertIsNone(partial.coverage['objects'][root]['definition'])
        self.assertIsNone(partial.coverage['objects'][peer]['definition'])
        _,source=partial.cache.load_state()
        donor,records,saved=self.stage_whole_external_source(
            partial.working,captured,source,root,self.life.case.objects,register_root=False)
        constant=next(row['definition'] for row in partial.coverage['objects'].values()
                      if (row['definition'] or {}).get('kind')=='Constant')
        raw=(Path(partial.basis['baseline_directory'])/constant['path']).read_bytes()
        new_constant=self.create_root_constant_with_external_source(
            partial.working,raw,constant['name'],register_root=False)
        oid=captured['source_id']
        platform=partial.state['platform']
        root_xml=native.Parser(saved[root].decode('utf-8-sig')).documents()
        version=native_configuration_reader.configuration_version(root_xml,root,platform)
        original=root_registration_edits.template(partial.coverage,source,platform)['collections']
        updates=dict(ExternalDataSource=oid,Constant=new_constant)
        payload=dict(schema=1,collections={kind:dict(before=original[kind]['before'],
            after=[*original[kind]['before'],added]) for kind,added in updates.items()},
            properties={'Version':dict(before=version,after='9.0.0.1')})
        (partial.working/root_registration_edits.PLAN_FILE).write_text(json.dumps(payload),encoding='utf-8')
        incomplete=self.life.case.work/'native-branch-without-root-registration.cf'
        cf_records.replace_records(donor,incomplete,{root:saved[root]})
        with self.assertRaisesRegex(ValueError,'did not register a selected external data source|omitted a selected external table registration'):
            partial.prepare(resource_cf=incomplete)
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(result['plan']['created_external_branches'],{oid:root})
        self.assertEqual(set(published['packet']['new_ids']),{new_constant,*captured['members']})
        self.assertEqual(reads['streams'],[])
        provider_id=E.fromstring(base64.b64decode(captured['provider']['xml']))[0].get('uuid')
        self.assertIn(provider_id,reads['snapshot_ids'])
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),{root,new_constant,*captured['members']})
        self.verify_whole_external_source_packet(captured,sent,records,root)
        self.verify_mixed_native_root(sent,root,new_constant)
        _,groups,_=native_collections.groups(sent[root][1],root,'Configuration',platform)
        for kind,entry in payload['collections'].items():
            self.assertEqual(groups[metadata_identifiers.class_id(kind)],entry['after'])
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual({key for key in before if before[key]!=after[key]},{root,'versions'})

    def verify_partial_whole_external_source(self, *, mixed):
        from test_partial_resources import PartialResourceFamilyTests

        captured=native_fixture('native_whole_external_source')
        self.install_whole_external_source_provider(captured)
        self.install_external_source_tree()
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        root=self.life.oid
        partial.initialize(root)
        _,source=partial.cache.load_state()
        donor,records,_=self.stage_whole_external_source(partial.working,captured,source,root,self.life.case.objects)
        extra=set()
        if mixed:
            constant=next(row['definition'] for row in partial.coverage['objects'].values()
                          if (row['definition'] or {}).get('kind')=='Constant')
            raw=(Path(partial.basis['baseline_directory'])/constant['path']).read_bytes()
            extra.add(self.create_root_constant_with_external_source(partial.working,raw,constant['name']))
        result,reads,published=partial.agent_prepare(resource_cf=str(donor))
        oid=captured['source_id']
        self.assertEqual(result['plan']['created_external_branches'],{oid:root})
        self.assertEqual(result['plan']['supplied_external_functions'][oid]['count'],1)
        self.assertEqual(set(published['packet']['new_ids']),set(captured['members'])|extra)
        self.assertEqual(reads['streams'],[])
        provider_id=E.fromstring(base64.b64decode(captured['provider']['xml']))[0].get('uuid')
        self.assertIn(provider_id,reads['snapshot_ids'])
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),{root,*captured['members']}|extra)
        self.verify_whole_external_source_packet(captured,sent,records,root)
        self.assertIn(provider_id,native.metadata_relations(sent[oid][0][0][14]))
        if mixed:
            self.verify_mixed_native_root(sent,root,next(iter(extra)))

    def test_complete_creates_whole_external_source_with_regular_edit(self):
        self.verify_complete_whole_external_source(mixed=False)

    def test_complete_creates_whole_external_source_and_new_constant(self):
        self.verify_complete_whole_external_source(mixed=True)

    def test_complete_creates_whole_external_source_and_new_subsystem(self):
        self.verify_complete_whole_external_source(mixed=False,with_subsystem=True)

    def verify_complete_whole_external_source(self, *, mixed, with_subsystem=False):
        from crs_tools.exports import configuration_export
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_object_reader
        from crs_tools.cache import repository_cache

        captured=native_fixture('native_whole_external_source')
        self.install_whole_external_source_provider(captured)
        complete,source,_,_,_,originals=self.complete_external_tree()
        root=self.life.oid
        donor,records,saved=self.stage_whole_external_source(complete.working,captured,source,root,complete.objects)
        _,_,declarations,_=configuration_export.inventory(complete.working)
        constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
        declaration=declarations[constant]
        path=complete.working/declaration['path']
        set_property(path,'Comment','Regular edit with a whole external source')
        extra=set()
        if mixed:
            extra.add(self.create_root_constant_with_external_source(complete.working,path.read_bytes(),declaration['name']))
        if with_subsystem:
            form,description=next((key,row) for key,row in captured['members'].items()
                                  if row['path'].endswith('/NewTableForm.xml'))
            form_path=Path(description['path'])
            selector=f'ExternalDataSource.{form_path.parts[1]}.Table.{form_path.parts[3]}.Form.{form_path.stem}'
            subsystem,name,raw=self.transfer_subsystem([selector])
            register(complete.working/'Configuration.xml','Subsystem',name)
            write(complete.working,f'Subsystems/{name}.xml',raw)
            extra.add(subsystem)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        oid=captured['source_id']
        self.assertEqual(dto['created_external_branches'],{oid:root})
        self.assertEqual(dto['supplied_external_functions'][oid]['count'],1)
        self.assertEqual(set(dto['new_ids']),set(captured['members'])|extra)
        self.assertEqual(set(sent),{root,constant,*captured['members']}|extra)
        self.verify_whole_external_source_packet(captured,sent,records,root)
        if mixed:
            self.verify_mixed_native_root(sent,root,next(iter(extra)))
            self.assertEqual(dto['version_code'],'9.0.0.1')
        if with_subsystem:
            self.assertEqual(native_object_reader.subsystem_content(sent[subsystem][1]),(form,))
            registrations=metadata_context.child_groups(sent[root][0][0])
            self.assertIn(oid,registrations[metadata_identifiers.class_id('ExternalDataSource')])
            self.assertIn(subsystem,registrations[metadata_identifiers.class_id('Subsystem')])
        _,image,_=complete.cache.load()
        versions=repository_cache.versions(saved['versions'])
        after=repository_cache.versions(image['versions'])
        for key in originals:
            self.assertEqual((image[key],after[key]),(originals[key],versions[key]))

    def stage_external_table_creation(self, working, parent_path, captured, table_kind):
        path=captured['path']
        parent_file=working/parent_path
        parent_xml=parent_file.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(parent_xml)
        children=tree[0].find(Q+'ChildObjects')
        last_table=list(children).index(children.findall(Q+table_kind)[-1])
        added=E.Element(Q+table_kind)
        added.text=Path(path).stem
        children.insert(last_table+1,added)
        parent_file.write_text(xml_namespaces.render(tree,parent_xml,scopes),encoding='utf-8-sig')
        raw=base64.b64decode(captured['xml'])
        write(working,path,raw)
        return raw

    def verify_partial_external_table_creation(self, fixture, table_kind):
        from crs_tools.cache import repository_cache
        from test_partial_resources import PartialResourceFamilyTests

        self.install_external_source_tree()
        captured=native_fixture(fixture)
        oid,parent,path=(captured[key] for key in ('id','parent_id','path'))
        partial=PartialResourceFamilyTests()
        partial.life=self.life
        partial.initialize(parent)
        parent_definition=partial.coverage['objects'][parent]['definition']
        parent_kind=parent_definition['kind']
        raw=self.stage_external_table_creation(partial.working,parent_definition['path'],captured,table_kind)
        _,source=partial.cache.load_state()
        saved=cf_records.read_cf(source)
        original=saved[parent]
        cls=metadata_identifiers.class_id(table_kind)
        old=native_collections.groups(original,parent,parent_kind,partial.state['platform'])[1]
        body=base64.b64decode(captured['body'])
        updates={parent:base64.b64decode(captured['parent_body']),oid:body,
            'versions':repository_cache.version_bytes(repository_cache.versions(saved['versions'])|{oid:captured['version']})}
        donor=self.life.case.work/'native-external-table-create.cf'
        cf_records.replace_records(source,donor,updates)
        other=self.life.case.work/'external-table-without-registration.cf'
        cf_records.replace_records(donor,other,{parent:original})
        with self.assertRaisesRegex(ValueError,'omitted a selected external table registration'):
            partial.prepare(resource_cf=other)
        if table_kind=='DimensionTable':
            source_id=partial.coverage['objects'][parent]['parent_id']
            no_cube=native_collections.project_members(saved[source_id],source_id,'ExternalDataSource',
                partial.state['platform'],saved.keys()-{parent})
            disconnected=self.life.case.work/'external-dimension-without-cube-chain.cf'
            cf_records.replace_records(donor,disconnected,{source_id:no_cube})
            with self.assertRaisesRegex(ValueError,'omitted a selected external table registration: '+parent):
                partial.prepare(resource_cf=disconnected)
        (partial.working/path).write_bytes(raw.replace(b'NewExternalProbe',b'OtherExternalProbe'))
        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
            partial.prepare(resource_cf=donor)
        (partial.working/path).write_bytes(raw)
        result,_,published=partial.agent_prepare(resource_cf=str(donor))
        self.assertEqual(published['packet']['new_ids'],[oid])
        self.assertEqual(result['plan']['created_external_branches'],{oid:parent})
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),{parent,oid})
        self.assertEqual(sent[oid][1],body)
        actual=native_collections.groups(sent[parent][1],parent,parent_kind,partial.state['platform'])[1]
        self.assertEqual(actual,old|{cls:[*old[cls],oid]})
        compiled=Path(result['packet_file']).parent/'compiled/compiled.cf'
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled)
        self.assertEqual(after.keys()-before.keys(),{oid})
        self.assertEqual({key for key in before if before[key]!=after[key]},{parent,'versions'})

    def test_complete_creates_external_tables_from_resource_cf(self):
        self.verify_complete_external_table_creation(mixed=False)

    def test_complete_creates_external_tables_alongside_regular_changes(self):
        self.verify_complete_external_table_creation(mixed=True)

    def verify_complete_external_table_creation(self, *, mixed):
        from crs_tools.exports import configuration_export
        from crs_tools.cache import repository_cache

        complete,source,_,_,records,originals=self.complete_external_tree()
        _,_,declarations,_=configuration_export.inventory(complete.working)
        saved=cf_records.read_cf(source)
        original_versions=repository_cache.versions(saved['versions'])
        versions=dict(original_versions)
        additions={}
        bodies={}
        donor_bodies={}
        for fixture,kind in [('native_external_table_creation','Table'),('native_cube_dimension_creation','DimensionTable')]:
            captured=native_fixture(fixture)
            oid,parent=(captured[key] for key in ('id','parent_id'))
            additions[oid]=parent
            bodies[oid]=base64.b64decode(captured['body'])
            donor_bodies[parent]=base64.b64decode(captured['parent_body'])
            versions[oid]=captured['version']
            self.stage_external_table_creation(complete.working,declarations[parent]['path'],captured,kind)
        donor=self.life.case.work/'native-two-external-table-creations.cf'
        cf_records.replace_records(source,donor,donor_bodies|bodies|
            {'versions':repository_cache.version_bytes(versions)})
        expected=set(additions)|set(additions.values())
        expected_new=set(additions)
        if mixed:
            constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
            definition=declarations[constant]
            set_property(complete.working/definition['path'],'Comment','Regular edit with registered external tables')
            clone_name='ExtraConstantWithExternalTables'
            cloned_id=str(uuid4())
            template=(complete.working/definition['path']).read_text(encoding='utf-8-sig').replace(definition['name'],clone_name)
            tree,scopes=xml_namespaces.parse(template)
            tree[0].set('uuid',cloned_id)
            for element in tree[0].iter():
                if element.tag in (XR+'TypeId',XR+'ValueId'):element.text=str(uuid4())
            write(complete.working,f'Constants/{clone_name}.xml',xml_namespaces.render(tree,template,scopes).encode())
            register(complete.working/'Configuration.xml','Constant',clone_name)
            expected.update({constant,cloned_id,native.val(complete.objects[constant][0][3])})
            expected_new.add(cloned_id)
        else:
            invalid=complete.working/captured['path']
            raw=invalid.read_bytes()
            invalid.write_bytes(raw.replace(b'NewExternalProbe',b'OtherExternalProbe'))
            with self.assertRaisesRegex(ValueError,'differs from target XML/file'):
                complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
            invalid.write_bytes(raw)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(dto['created_external_branches'],additions)
        self.assertEqual(set(dto['new_ids']),expected_new)
        self.assertEqual(set(sent),expected)
        _,image,_=complete.cache.load()
        preserved=originals.keys()-set(additions.values())
        self.assertEqual({key:image[key] for key in preserved},{key:originals[key] for key in preserved})
        new_versions=repository_cache.versions(image['versions'])
        self.assertEqual({key:new_versions[key] for key in preserved},{key:original_versions[key] for key in preserved})
        for oid,parent in additions.items():
            self.assertEqual(sent[oid][1],bodies[oid])
            parent_kind=declarations[parent]['kind']
            registration=native_collections.groups(sent[parent][1],parent,parent_kind,self.life.request['platform'])[1]
            self.assertTrue(any(oid in members for members in registration.values()))

    def test_partial_composes_external_field_donor_and_regular_object(self):
        from crs_tools.repository import metadata_context
        from crs_tools.build import partial_preparation
        from crs_tools.cache import repository_cache

        partial,donor,bodies,records,fields,paths=self.partial_external_fields()
        constant=next(oid for oid,row in partial.coverage['objects'].items()
                      if (row['definition'] or {}).get('kind')=='Constant')
        selected={constant,*bodies}
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],object_ids=[constant]))
        value=partial.working/partial.coverage['objects'][constant]['definition']['path']
        set_property(value,'Comment','Ordinary edit alongside external tables')
        path=next(iter(paths.values()))
        expected=path.read_bytes()
        path.write_bytes(expected.replace(b'ExternalMappedValue',b'OtherMappedValue'))
        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
            partial.prepare(resource_cf=donor)
        path.write_bytes(expected)
        result,reads,saved=partial.agent_prepare(resource_cf=str(donor))
        plan=result['plan']
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),selected)
        self.assertEqual(set(saved['packet']['changed_ids']),selected)
        self.assertEqual(plan['supplied_external_tables'],sorted(bodies))
        self.assertEqual(reads['streams'],[])
        before,_=cf_records.record_fingerprints(partial.cache.load_state()[1])
        after,_=cf_records.record_fingerprints(Path(result['packet_file']).parent/'compiled/compiled.cf')
        self.assertEqual({key for key in before if before[key]!=after[key]},selected|{'versions'})
        for oid in bodies:
            self.assertEqual(sent[oid][1],bodies[oid])
            self.verify_external_field_packet(sent[oid],records[oid],fields[oid])
        self.assertIn(b'Ordinary edit alongside external tables',sent[constant][1])
        objects=metadata_context.context_objects(partial.ctx)
        owner=next(oid for oid,row in records.items() if row['class_id']==metadata_identifiers.class_id('ExternalDataSource'))
        objects[owner][0][9]=native.atom('RenamedExternalSource',True)
        version=str(uuid4())
        artifact=Path(result['packet_file']).parent/'compiled'
        with self.assertRaisesRegex(ValueError,'External table path changed; refresh partial basis'):
            partial_preparation.prepare(dict(cache_directory=str(partial.cache.directory),
                compilation_directory=str(artifact),review_sha256=repository_cache.digest((artifact/'review.json').read_bytes()),
                repository_id=partial.state['repository_id'],repository='fixture',platform=partial.state['platform'],
                repository_version=version,repository_version_after=version,context=context(objects),snapshots=partial.snapshots))

    def test_partial_composes_external_field_donor_with_creation(self):
        partial,donor,bodies,records,fields,_=self.partial_external_fields()
        catalog=partial.clone_catalog()
        root=partial.state['root_id']
        result,reads,saved=partial.agent_prepare(resource_cf=str(donor))
        plan=result['plan']
        encoded=base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
        sent=packet_objects(dict(data=encoded))
        self.assertEqual(set(sent),{root,catalog,*bodies})
        self.assertEqual(saved['packet']['new_ids'],[catalog])
        self.assertEqual(plan['supplied_external_tables'],sorted(bodies))
        self.assertEqual(reads['streams'],[])
        for oid in bodies:
            self.assertEqual(sent[oid][1],bodies[oid])
            self.verify_external_field_packet(sent[oid],records[oid],fields[oid])

    def test_complete_composes_external_field_donor_and_regular_object(self):
        from crs_tools.exports import configuration_export

        complete,_,_,_,records,originals=self.complete_external_tree()
        donor,bodies=self.external_field_cf()
        _,_,declarations,_=configuration_export.inventory(complete.working)
        constant=next(oid for oid,row in declarations.items() if row['kind']=='Constant')
        paths={oid:complete.working/declarations[oid]['path'] for oid in bodies}
        fields={oid:self.change_external_field(path)[0] for oid,path in paths.items()}
        set_property(complete.working/declarations[constant]['path'],'Comment','Full edit alongside external tables')
        path=next(iter(paths.values()))
        expected=path.read_bytes()
        path.write_bytes(expected.replace(b'ExternalMappedValue',b'OtherMappedValue'))
        with self.assertRaisesRegex(ValueError,'differs from target XML/file'):
            complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        path.write_bytes(expected)
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        self.assertEqual(set(sent),{constant,*bodies})
        self.assertEqual(dto['supplied_external_tables'],sorted(bodies))
        for oid in bodies:
            self.assertEqual(sent[oid][1],bodies[oid])
            self.verify_external_field_packet(sent[oid],records[oid],fields[oid])
        self.assertIn(b'Full edit alongside external tables',sent[constant][1])
        _,image,_=complete.cache.load()
        self.assertEqual({key:image[key] for key in originals if key not in bodies},
                         {key:raw for key,raw in originals.items() if key not in bodies})

    def test_complete_composes_external_field_donor_with_creation(self):
        from crs_tools.exports import configuration_export

        complete,_,_,_,records,_=self.complete_external_tree()
        donor,bodies=self.external_field_cf()
        _,_,declarations,_=configuration_export.inventory(complete.working)
        fields={oid:self.change_external_field(complete.working/declarations[oid]['path'])[0] for oid in bodies}
        template=next(row for row in declarations.values() if row['kind']=='Constant')
        original=(complete.working/template['path']).read_text(encoding='utf-8-sig')
        name='ConstantAlongsideExternalFields'
        raw=original.replace(template['name'],name)
        tree,scopes=xml_namespaces.parse(raw)
        constant=str(uuid4())
        tree[0].set('uuid',constant)
        for element in tree[0].iter():
            if element.tag in (XR+'TypeId',XR+'ValueId'):element.text=str(uuid4())
        register(complete.working/'Configuration.xml','Constant',name)
        write(complete.working,f'Constants/{name}.xml',xml_namespaces.render(tree,raw,scopes).encode())
        dto,sent=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
        root=next(oid for oid,row in declarations.items() if row['kind']=='Configuration')
        self.assertEqual(set(sent),{root,constant,*bodies})
        self.assertEqual(dto['new_ids'],[constant])
        self.assertEqual(dto['supplied_external_tables'],sorted(bodies))
        for oid in bodies:
            self.assertEqual(sent[oid][1],bodies[oid])
            self.verify_external_field_packet(sent[oid],records[oid],fields[oid])

    def external_table_reference(self, source, records, *, owned):
        from crs_tools.changes import external_form_types

        table, definition = next((oid,row) for oid,row in records.items()
                                 if row['class_id']==metadata_identifiers.class_id('Table') and row['children'])
        name = 'cfg:ExternalDataSourceTableRef.'+records[source]['name']+'.'+definition['name']
        raw = self.life.model.image[table]
        type_id = external_form_types.generated(raw,table,definition['name'],'Table',self.life.request['platform'])['Ref']
        form = (next(oid for oid,row in records.items() if row['parent_id']==table and row['streams']) if owned else
                next(oid for oid,docs in self.life.case.objects.items()
                     if native.val(docs[0][2])==metadata_identifiers.class_id('CommonForm')))
        return form,table,type_id,name

    def verify_external_type_packet(self, dto, form, bindings):
        from crs_tools.changes.metadata_type_references import type_ids
        from crs_tools.metadata.forms.native_form_reader import interface

        self.assertEqual(dto['changed_ids'],[form])
        docs,_,streams = packet_objects(dto)[form]
        self.assertEqual(set(streams),{form+'.0'})
        self.assertLessEqual(bindings.keys(),native.metadata_relations(docs[0][14]).keys())
        self.assertEqual(type_ids(interface(streams[form+'.0'])),set(bindings.values()))

    def test_complete_rebuilds_common_and_external_forms_with_a_named_external_table_type(self):
        from crs_tools.exports.configuration_export import inventory
        from crs_tools.metadata.compiled_graph import generated_type_aliases
        from test_form_reference_types import platform_form
        from crs_tools.changes import xml_compare

        complete,_,source,_,records,_ = self.complete_external_tree()
        for owned in (False,True):
            with self.subTest(owned_by_table=owned):
                form,table,type_id,name = self.external_table_reference(source,records,owned=owned)
                _,_,declarations,_ = inventory(complete.working)
                bindings = {table:type_id}
                additional = []
                if not owned:
                    for kind,prefix in (('ExternalDataSource','ExternalDataSourceTablesManager'),
                                        ('Cube','ExternalDataSourceCubeRecordSet'),
                                        ('DimensionTable','ExternalDataSourceCubeDimensionTableRef')):
                        provider = next(row for row in declarations.values() if row['kind']==kind)
                        alias,generated = next((alias,value) for alias,value in generated_type_aliases(provider).items()
                                               if alias.startswith('cfg:'+prefix+'.'))
                        additional.append(alias)
                        bindings[provider['id']] = generated
                path = declarations[form]['path'].removesuffix('.xml')+'/Ext/Form.xml'
                target = complete.working/path
                modified = platform_form(target.read_text(encoding='utf-8-sig'),name,*additional).encode()
                self.assertIn(name.encode(),modified)
                target.write_bytes(modified)
                dto,_ = complete.prepare_and_advance(direct_cache=True)
                self.verify_external_type_packet(dto,form,bindings)
                saved = Path(complete.basis['baseline_directory'])/path
                self.assertTrue(xml_compare.file_equal(path,modified,saved.read_bytes()))

    def test_partial_and_addressed_rebuild_a_form_with_a_named_external_table_type(self):
        from test_agent_addressed_sources import AddressedAgentSourceTests
        from test_form_reference_types import platform_form
        from test_partial_resources import PartialResourceFamilyTests

        source,_,records,_ = self.install_external_source_tree()
        for owned in (False,True):
            with self.subTest(owned_by_table=owned):
                form,table,type_id,name = self.external_table_reference(source,records,owned=owned)
                partial = PartialResourceFamilyTests()
                partial.life = self.life
                partial.initialize(form,working_name='partial-external-form-'+str(owned))
                path = next(name for name in partial.coverage['entries'][form+'.0']['outputs']
                            if name.endswith('/Ext/Form.xml'))
                target = partial.working/path
                modified = platform_form(target.read_text(encoding='utf-8-sig'),name).encode()
                self.assertIn(name.encode(),modified)
                target.write_bytes(modified)
                if owned:
                    dto,compiled = partial.prepare(compiler='ibcmd-bootstrap-form')
                else:
                    control,_ = partial.prepare(compiler='ibcmd-bootstrap-form')
                    prepared,reads,packet = partial.agent_prepare()
                    compiled = prepared['plan']
                    encoded = base64.b64encode(Path(prepared['packet_file']).read_bytes()).decode()
                    dto = dict(data=encoded,changed_ids=packet['packet']['changed_ids'])
                    self.assertIn(table,reads['snapshot_ids'])
                    reference,actual = (packet_objects(value)[form] for value in (control,dto))
                    self.assertEqual(reference[1:],actual[1:])
                    self.assertEqual(native.metadata_relations(reference[0][0][14]),
                                     native.metadata_relations(actual[0][0][14]))
                self.assertIn(table,compiled['compilation_context']['external_type_owners'])
                self.verify_external_type_packet(dto,form,{table:type_id})

                self.life.working = self.life.case.work/('addressed-external-form-'+str(owned))
                self.life.working.mkdir()
                write(self.life.working,path,modified)
                addressed = AddressedAgentSourceTests()
                addressed.life = self.life
                addressed.select(form)
                result,saved,_ = addressed.invoke(mcp_call=True,revision_probe=True)
                encoded = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
                self.verify_external_type_packet(dict(data=encoded,changed_ids=saved['packet']['changed_ids']),form,{table:type_id})

    def test_complete_source_tree_preserves_nested_forms_in_owner_packet(self):
        from crs_tools.exports import configuration_export

        complete, source, oid, path, records, originals = self.complete_external_tree()

        _, frozen, declarations, _ = configuration_export.inventory(complete.basis['baseline_directory'])
        forms = {key for key, row in records.items() if row['streams']}
        self.assertEqual(len(forms), 3)
        for key in forms:
            declaration = declarations[key]
            parent = declarations[records[key]['parent_id']]
            prefix = parent['path'][:-4] + '/Forms/ProbeForm'
            self.assertEqual(declaration['path'], prefix + '.xml')
            self.assertEqual(declaration['parent_id'], parent['id'])
            self.assertIn(prefix + '/Ext/Form.xml', frozen)
            self.assertIn(prefix + '/Ext/Form/Module.bsl', frozen)

        set_property(complete.working / path, 'DataLockControlMode', 'AutomaticAndManaged')
        dto, sent = complete.prepare_and_advance(direct_cache=True, expected_route='scoped-metadata-bootstrap')
        self.assertEqual(dto['changed_ids'], [oid])
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        self.assertEqual({key:complete.image[key] for key in originals if key != oid},
                         {key:raw for key,raw in originals.items() if key != oid})
        self.assertEqual(cf_records.read_records(source, {oid})[oid], originals[oid])
        updated = E.parse(Path(complete.basis['baseline_directory']) / path).getroot()[0]
        self.assertEqual(updated.findtext(Q + 'Properties/' + Q + 'DataLockControlMode'), 'AutomaticAndManaged')

        table_form = next(row for key,row in declarations.items() if key in forms
                          and declarations[row['parent_id']]['kind']=='Table')
        form_id, form_path = table_form['id'], table_form['path']
        set_property(complete.working / form_path, 'Comment', 'CRS complete external table form')
        form_dto, form_sent = complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(form_dto['changed_ids'], [form_id])
        self.assertEqual(set(form_sent), {form_id})
        self.assertFalse(form_sent[form_id][2])
        self.assertEqual(complete.image[form_id+'.0'], originals[form_id+'.0'])
        saved_form=E.parse(Path(complete.basis['baseline_directory']) / form_path).getroot()[0]
        self.assertEqual(saved_form.findtext(Q + 'Properties/' + Q + 'Comment'), 'CRS complete external table form')

        from crs_tools.changes import partial_form_files

        prefix = form_path[:-4] + '/Ext/'
        layout_name, module_name = prefix + 'Form.xml', prefix + 'Form/Module.bsl'
        original_layout = (complete.working / layout_name).read_bytes()
        original_module = (complete.working / module_name).read_bytes()
        self.assertTrue(original_module.decode('utf-8-sig').strip())
        form_body = complete.image[form_id]
        for module in (b'', original_module):
            with self.subTest(empty=not module):
                (complete.working / module_name).write_bytes(module)
                previous = complete.image[form_id+'.0']
                module_dto, module_sent = complete.prepare_and_advance(direct_cache=True, expected_route='overlay')
                self.assertEqual(module_dto['changed_ids'], [form_id])
                self.assertEqual(module_sent[form_id][1], form_body)
                self.assertEqual(set(module_sent[form_id][2]), {form_id+'.0'})
                body = module_sent[form_id][2][form_id+'.0']
                partial_form_files.verify_module_only(previous, body, module_name, module)
                saved = Path(complete.basis['baseline_directory'])
                self.assertEqual((saved / module_name).read_bytes(), module)
                self.assertEqual((saved / layout_name).read_bytes(), original_layout)

        from crs_tools.exports import export_coverage
        from crs_tools.changes import xml_compare

        def edit_layout(key, suffix):
            name = declarations[key]['path'][:-4] + '/Ext/Form.xml'
            file = complete.working / name
            text = file.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(text)
            command = root.find('{http://v8.1c.ru/8.3/xcf/logform}AutoCommandBar')
            command.set('name', command.get('name') + suffix)
            raw = xml_namespaces.render(root, text, scopes).encode('utf-8')
            file.write_bytes(raw)
            return name, raw

        layout_name, edited_layout = edit_layout(form_id, 'CRS')
        before_layout = complete.image[form_id+'.0']
        layout_dto, layout_sent = complete.prepare_and_advance(direct_cache=True, expected_route='metadata-overlay')
        self.assertEqual(layout_dto['changed_ids'], [form_id])
        self.assertEqual(layout_sent[form_id][1], form_body)
        self.assertEqual(set(layout_sent[form_id][2]), {form_id+'.0'})
        changed_layout = layout_sent[form_id][2][form_id+'.0']
        self.assertNotEqual(changed_layout, before_layout)
        self.assertEqual(export_coverage._form_module(changed_layout), export_coverage._form_module(before_layout))
        saved = Path(complete.basis['baseline_directory'])
        self.assertTrue(xml_compare.file_equal(layout_name, (saved / layout_name).read_bytes(), edited_layout))

        batch = {key:edit_layout(key, 'Batch') for key in forms}
        (complete.working / module_name).write_bytes(b'')
        batch_dto, batch_sent = complete.prepare_and_advance(direct_cache=True, expected_route='metadata-overlay-load')
        self.assertEqual(set(batch_dto['changed_ids']), forms)
        self.assertEqual(set(batch_sent), forms)
        saved = Path(complete.basis['baseline_directory'])
        for key,(name,raw) in batch.items():
            native_key=key+'.0'
            self.assertEqual(set(batch_sent[key][2]), {native_key})
            previous = changed_layout if key == form_id else originals[native_key]
            expected_module = '' if key == form_id else export_coverage._form_module(previous)
            self.assertEqual(export_coverage._form_module(batch_sent[key][2][native_key]), expected_module)
            self.assertTrue(xml_compare.file_equal(name, (saved / name).read_bytes(), raw))
        self.assertEqual((saved / module_name).read_bytes(), b'')

        removed = {key for key in forms if declarations[declarations[key]['parent_id']]['kind'] in {'Table', 'Cube'}}
        self.assertEqual(len(removed), 2)
        owners = {declarations[key]['parent_id'] for key in removed}
        before_remove = dict(complete.image)
        def remove_form(key):
            declaration = declarations[key]
            owner = declarations[declaration['parent_id']]
            owner_file = complete.working / owner['path']
            text = owner_file.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(text)
            children = root[0].find(Q+'ChildObjects')
            registration = next(child for child in children if child.tag==Q+'Form' and child.text==declaration['name'])
            children.remove(registration)
            owner_file.write_text(xml_namespaces.render(root,text,scopes),encoding='utf-8')
            file = complete.working / declaration['path']
            for resource in file.with_suffix('').rglob('*'):
                if resource.is_file():
                    resource.unlink()
            file.unlink()

        for key in removed:
            remove_form(key)

        table_file = complete.working / declarations[table_form['parent_id']]['path']
        deletion_only = table_file.read_bytes()
        set_property(table_file, 'NameInDataSource', 'CRSNativeTable')
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected, 'stored-collection-removal-compile'):
            complete.prepare_and_advance(direct_cache=True)
        self.assertEqual(complete.image, before_remove)
        table_file.write_bytes(deletion_only)
        set_property(table_file, 'Comment', 'CRS removal and owner comment')

        last, = forms-removed
        edited_name, edited_raw = edit_layout(last, 'AfterRemoval')
        edited_module = edited_name.removesuffix('.xml') + '/Module.bsl'
        (complete.working / edited_module).write_bytes(b'')
        remove_dto, remove_sent = complete.prepare_and_advance(direct_cache=True,
            expected_route='stored-collection-removal-compile')
        self.assertEqual(set(remove_dto['removed_ids']), removed)
        self.assertEqual(set(remove_dto['changed_ids']), owners|{last})
        self.assertEqual(set(remove_sent), owners|{last})
        self.assertEqual(remove_sent[last][1], before_remove[last])
        self.assertEqual(set(remove_sent[last][2]), {last+'.0'})
        self.assertEqual(export_coverage._form_module(remove_sent[last][2][last+'.0']), '')
        deleted_records = removed | {key+'.0' for key in removed}
        self.assertEqual(before_remove.keys()-complete.image.keys(), deleted_records)
        for key in before_remove.keys()-deleted_records-owners-{'versions', last+'.0'}:
            self.assertEqual(complete.image[key], before_remove[key])
        saved = Path(complete.basis['baseline_directory'])
        self.assertEqual(E.parse(saved / table_file.relative_to(complete.working)).getroot()[0].findtext(
            Q+'Properties/'+Q+'Comment'), 'CRS removal and owner comment')
        self.assertTrue(xml_compare.file_equal(edited_name,(saved / edited_name).read_bytes(),edited_raw))
        self.assertEqual((saved / edited_module).read_bytes(), b'')
        _, _, remaining, _ = configuration_export.inventory(complete.basis['baseline_directory'])
        self.assertFalse(remaining.keys() & removed)
        self.assertIn(last, remaining)
        remove_form(last)
        final_dto, _ = complete.prepare_and_advance(direct_cache=True, expected_route='stored-collection-removal')
        self.assertEqual(final_dto['removed_ids'], [last])
        self.assertTrue((Path(complete.basis['baseline_directory']) / 'ConfigDumpInfo.xml').is_file())

    def test_complete_creates_and_replaces_new_external_source_forms(self):
        import shutil
        from crs_tools.exports import configuration_export as export
        from crs_tools.exports import export_coverage
        from crs_tools.repository import metadata_context
        from crs_tools.changes import xml_compare
        from test_form_reference_types import platform_form

        complete, source, _, _, records, originals = self.complete_external_tree()
        _, _, rows, _ = export.inventory(complete.basis['baseline_directory'])
        catalog = next(row for row in rows.values() if row['kind'] == 'Catalog')
        original_forms = {oid: rows[oid] for oid, row in records.items() if row['streams']}
        owners = {row['parent_id'] for row in original_forms.values()}
        table, = (owner for owner in owners if rows[owner]['kind'] == 'Table')
        table_path = rows[table]['path']
        prior_table_form, = (row for row in original_forms.values() if row['parent_id'] == table)
        snapshots = {}
        for form in original_forms.values():
            path = complete.working/form['path']
            snapshots[form['id']] = (path.read_text(encoding='utf-8-sig'),
                                     (path.with_suffix('')/'Ext/Form.xml').read_bytes())
        remove_registrations(complete.working/table_path, ('Form', prior_table_form['name']))
        prior_path = complete.working/prior_table_form['path']
        prior_path.unlink()
        shutil.rmtree(prior_path.with_suffix(''))
        removed_id = prior_table_form['id']
        removed_dto, _ = complete.prepare_and_advance(direct_cache=True, expected_route='stored-collection-removal')
        self.assertEqual(removed_dto['removed_ids'], [removed_id])
        deleted = {removed_id, removed_id+'.0'}
        untouched = cf_records.read_records(source, originals.keys()-owners-deleted)
        classes = {row['parent_id']: bound_class_id(row, rows) for row in original_forms.values()}
        name = 'CRSNewExternalForm'
        expected = {}
        for form in original_forms.values():
            owner = form['parent_id']
            declaration = complete.working / rows[owner]['path']
            raw = declaration.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            E.SubElement(root[0].find(Q+'ChildObjects'), Q+'Form').text = name
            declaration.write_text(xml_namespaces.render(root, raw, scopes), encoding='utf-8')
            old_path = form['path']
            new_path = Path(old_path).with_name(name+'.xml').as_posix()
            raw, form_file = snapshots[form['id']]
            root, scopes = xml_namespaces.parse(raw)
            oid = str(uuid4())
            root[0].set('uuid', oid)
            root[0].find(Q+'Properties/'+Q+'Name').text = name
            raw_xml = xml_namespaces.render(root, raw, scopes).encode('utf-8')
            if owner == table:
                plain = form_file.decode('utf-8-sig').replace('\r\n', '\n')
                with_catalog = platform_form(plain, 'cfg:CatalogRef.'+catalog['name'])
                self.assertIn('cfg:CatalogRef.'+catalog['name'], with_catalog)
                form_file = with_catalog.encode()
            prefix = new_path.removesuffix('.xml')+'/Ext/'
            module = b'' if rows[owner]['kind'] == 'Cube' else b'Procedure Probe()\r\nEndProcedure\r\n'
            assets = {new_path: raw_xml, prefix+'Form.xml': form_file,
                      prefix+'Form/Module.bsl': module}
            for path, data in assets.items():
                write(complete.working, path, data)
            expected[oid] = (owner, new_path, assets)

        def verify_packet(created, removed=()):
            dto, sent = complete.prepare_and_advance(direct_cache=True, expected_route='external-form-creation')
            self.assertEqual(set(dto['new_ids']), created.keys())
            self.assertEqual(set(dto['removed_ids']), set(removed))
            self.assertEqual(set(sent), created.keys() | owners)
            baseline = Path(complete.basis['baseline_directory'])
            for oid, (owner, path, assets) in created.items():
                docs, _, streams = sent[oid]
                self.assertEqual(native.val(docs[0][3]), owner)
                self.assertEqual(native.val(docs[0][2]), classes[owner])
                prior = [row['id'] for row in original_forms.values() if row['parent_id'] == owner != table]
                self.assertEqual(metadata_context.child_groups(sent[owner][0][0])[classes[owner]], prior+[oid])
                if owner == table:
                    self.assertIn(catalog['id'], native.metadata_relations(docs[0][14]))
                self.assertEqual(set(streams), {oid+'.0'})
                bsl = assets[path.removesuffix('.xml')+'/Ext/Form/Module.bsl']
                self.assertTrue(xml_compare.file_equal('Module.bsl', bsl,
                                                       export_coverage._form_module(streams[oid+'.0']).encode()))
                for filename, raw in assets.items():
                    self.assertTrue(xml_compare.file_equal(filename, raw, (baseline/filename).read_bytes()), filename)
                self.assertEqual(E.parse(baseline/path).getroot()[0].get('uuid'), oid)
            for oid in removed:
                self.assertNotIn(oid, complete.image)
                self.assertNotIn(oid+'.0', complete.image)
            self.assertEqual({key: complete.image[key] for key in untouched}, untouched)
            self.assertFalse(complete.image.keys() & deleted)

        verify_packet(expected)
        replacements = {}
        for owner, path, assets in expected.values():
            raw = assets[path].decode('utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            oid = str(uuid4())
            root[0].set('uuid', oid)
            replacement = assets | {path: xml_namespaces.render(root, raw, scopes).encode('utf-8')}
            write(complete.working, path, replacement[path])
            replacements[oid] = (owner, path, replacement)
        set_property(complete.working/table_path, 'Comment', 'CRS replacement and owner comment')
        verify_packet(replacements, expected)
        saved = Path(complete.basis['baseline_directory'])/table_path
        self.assertEqual(E.parse(saved).getroot()[0].findtext(Q+'Properties/'+Q+'Comment'),
                         'CRS replacement and owner comment')

    def test_partial_creates_and_replaces_external_source_forms_at_canonical_paths(self):
        import shutil
        from crs_tools.repository import metadata_context
        from crs_tools.changes import partial_form_files
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from test_form_reference_types import platform_form
        from test_partial_resources import PartialResourceFamilyTests

        _, _, native_rows, _ = self.install_external_source_tree()
        original_forms = {oid: raw for oid, raw in native_rows.items() if raw['streams']}
        owners = {raw['parent_id'] for raw in original_forms.values()}
        table, = (oid for oid in owners if native_rows[oid]['class_id'] == metadata_identifiers.class_id('Table'))
        cube, = (oid for oid in owners if native_rows[oid]['class_id'] == metadata_identifiers.class_id('Cube'))
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(table)
        params = dict(cache_directory=str(partial.cache.directory), baseline_id=partial.basis['baseline_id'])
        partial_workspace.materialize(dict(params, object_ids=sorted(owners)))
        self.assertNotEqual(partial.coverage['entries']['versions']['status'], 'failed')
        scoped = partial.coverage['objects']
        catalog = next(oid for oid, row in scoped.items() if (row['definition'] or {}).get('kind') == 'Catalog')
        catalog_name = scoped[catalog]['definition']['name']
        frozen = Path(partial.basis['manifest_file']).parent/'xml'
        created = {}
        name = 'CRSPartialNewForm'
        for old, native_row in original_forms.items():
            owner = native_row['parent_id']
            owner_path = scoped[owner]['definition']['path']
            old_path = scoped[old]['definition']['path']
            self.assertEqual(old_path, owner_path.removesuffix('.xml')+'/Forms/ProbeForm.xml')
            self.assertFalse((partial.working/old_path).exists())
            form_prefix = old_path.removesuffix('.xml')
            self.assertIn(form_prefix+'/Ext/Form/Module.bsl', partial.coverage['entries'][old+'.0']['outputs'])
            declaration = partial.working/owner_path
            raw = declaration.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            E.SubElement(root[0].find(Q+'ChildObjects'), Q+'Form').text = name
            declaration.write_text(xml_namespaces.render(root, raw, scopes), encoding='utf-8')
            new_path = Path(old_path).with_name(name+'.xml').as_posix()
            raw = (frozen/old_path).read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            oid = str(uuid4())
            root[0].set('uuid', oid)
            root[0].find(Q+'Properties/'+Q+'Name').text = name
            form_xml = (frozen/form_prefix/'Ext/Form.xml').read_bytes()
            if owner == table:
                plain = form_xml.decode('utf-8-sig').replace('\r\n', '\n')
                form_xml = platform_form(plain, 'cfg:CatalogRef.'+catalog_name).encode()
                self.assertIn(('cfg:CatalogRef.'+catalog_name).encode(), form_xml)
            prefix = new_path.removesuffix('.xml')+'/Ext/'
            assets = {new_path: xml_namespaces.render(root, raw, scopes).encode(),
                      prefix+'Form.xml': form_xml,
                      prefix+'Form/Module.bsl': b'Procedure Probe()\r\nEndProcedure\r\n'}
            if scoped[owner]['definition']['kind'] == 'Cube':
                assets[prefix+'Help.xml'] = (
                    b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
                assets[prefix+'Help/ru.html'] = xml_compare.HELP_DOCTYPE+b'<html><body>Cube form help</body></html>'
            for path, content in assets.items():
                write(partial.working, path, content)
            created[oid] = (old, owner, new_path, assets)

        plan = repository_baseline.run(dict(params, mode='plan_partial', executable=self.life.request['executable']))
        self.assertEqual(set(plan['new_ids']), created.keys())
        self.assertEqual(set(plan['owner_ids']), owners)
        self.assertEqual({row['option'] for row in plan['routed_records']},
                         {'bootstrap-external-form', 'project-external-form-registrations'})

        def verify_packet(forms, removed=(), *, with_donor=False):
            dto, compiled = partial.prepare(stored=True)
            if with_donor:
                keys = {oid+'.0' for oid in forms}
                supplied = cf_records.read_records(compiled['compiled_cf'], keys)
                dto, compiled = partial.prepare(stored=True, form_cf=compiled['compiled_cf'])
                self.assertEqual(set(compiled['supplied_form_records']), keys)
                self.assertEqual(cf_records.read_records(compiled['compiled_cf'], keys), supplied)
            self.assertEqual(set(dto['new_ids']), forms.keys())
            self.assertEqual(set(dto['removed_ids']), set(removed))
            self.assertEqual(set(dto['changed_ids']), owners)
            created_help = {oid+'.1' for oid, row in forms.items() if row[1] == cube}
            old_entries = partial.coverage['entries']
            self.assertEqual(set(compiled['added_records']), forms.keys() | {oid+'.0' for oid in forms} | created_help)
            self.assertEqual(set(compiled['removed_records']),
                             {key for key, row in old_entries.items() if row['owner_id'] in removed})
            sent = packet_objects(dto)
            for oid, (old, owner, path, _) in forms.items():
                docs, _, streams = sent[oid]
                cls = original_forms[old]['class_id']
                self.assertEqual(native.val(docs[0][3]), owner)
                self.assertEqual(native.val(docs[0][2]), cls)
                self.assertEqual(metadata_context.child_groups(sent[owner][0][0])[cls], [old, oid])
                self.assertEqual(set(streams), {oid+'.0', oid+'.1'} if owner == cube else {oid+'.0'})
                if owner == table:
                    self.assertIn(catalog, native.metadata_relations(docs[0][14]))
            partial.advance(dto, compiled)
            baseline = Path(partial.basis['baseline_directory'])
            for oid, (_, _, path, assets) in forms.items():
                self.assertEqual(partial.coverage['objects'][oid]['definition']['path'], path)
                for filename, raw in assets.items():
                    self.assertTrue(xml_compare.file_equal(filename, raw, (baseline/filename).read_bytes()), filename)

        verify_packet(created, with_donor=True)
        table_form, = (oid for oid, row in created.items() if row[1] == table)
        _, _, table_form_path, table_assets = created[table_form]
        module = table_form_path.removesuffix('.xml')+'/Ext/Form/Module.bsl'
        table_assets[module] = b'Procedure SparseEdit()\r\nEndProcedure\r\n'
        write(partial.working, module, table_assets[module])
        key = table_form+'.0'
        original_stream = cf_records.read_records(partial.cache.load_state()[1], {key})[key]
        partial.oid = table_form
        module_dto, compiled = partial.prepare(compiler='ibcmd-overlay+form-modules')
        self.assertEqual(compiled['changed_records'], [key])
        modified = packet_objects(module_dto)[table_form][2][key]
        partial_form_files.verify_module_only(original_stream, modified, module, table_assets[module])
        partial.advance(module_dto, compiled)
        partial.oid = table
        replacements = {}
        for old, owner, path, assets in created.values():
            raw = assets[path].decode()
            root, scopes = xml_namespaces.parse(raw)
            oid = str(uuid4())
            root[0].set('uuid', oid)
            replacement = assets | {path: xml_namespaces.render(root, raw, scopes).encode()}
            write(partial.working, path, replacement[path])
            replacements[oid] = (old, owner, path, replacement)
        table_path = partial.working/scoped[table]['definition']['path']
        original_table = table_path.read_bytes()
        set_property(table_path, 'NameInDataSource', 'CRSNativeTable')
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,
                                    'unknown metadata kind Table|no form wrapper for owner folder ExternalDataSources'):
            partial.prepare(stored=True)
        table_path.write_bytes(original_table)
        comment = 'CRS comment with "quotes"\nand a new line'
        set_property(table_path, 'Comment', comment)
        cube_path = partial.working/scoped[cube]['definition']['path']
        raw = cube_path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(raw)
        synonym = root[0].find(Q+'Properties/'+Q+'Synonym')
        q = '{'+xml_namespaces.CORE+'}'
        synonym[:] = []
        item = E.SubElement(synonym, q+'item')
        E.SubElement(item, q+'lang').text = 'ru'
        E.SubElement(item, q+'content').text = 'Куб "для отчёта"'
        cube_path.write_text(xml_namespaces.render(root, raw, scopes), encoding='utf-8')
        plan = repository_baseline.run(dict(params, baseline_id=partial.basis['baseline_id'], mode='plan_partial',
                                            executable=self.life.request['executable']))
        self.assertEqual({row['owner_id'] for row in plan['routed_records']
                          if row['option'] == 'overlay-external-owner-and-registrations'}, {table, cube})
        verify_packet(replacements, created)
        saved = Path(partial.basis['baseline_directory'])
        self.assertEqual(E.parse(saved/table_path.relative_to(partial.working)).getroot()[0].findtext(
            Q+'Properties/'+Q+'Comment'), comment)
        self.assertEqual(E.parse(saved/cube_path.relative_to(partial.working)).getroot()[0].findtext(
            Q+'Properties/'+Q+'Synonym/'+q+'item/'+q+'content'), 'Куб "для отчёта"')
        renamed = {}
        renamed_name = 'CRSPartialRenamedForm'
        edited_help = None
        edited_module = None
        for oid, (_, owner, path, assets) in replacements.items():
            owner_file = partial.working/scoped[owner]['definition']['path']
            raw = owner_file.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            children = root[0].find(Q+'ChildObjects')
            next(child for child in children.findall(Q+'Form') if child.text == name).text = renamed_name
            owner_file.write_text(xml_namespaces.render(root, raw, scopes), encoding='utf-8')
            target = Path(path).with_name(renamed_name+'.xml').as_posix()
            raw = (partial.working/path).read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            root[0].find(Q+'Properties/'+Q+'Name').text = renamed_name
            write(partial.working, target, xml_namespaces.render(root, raw, scopes).encode())
            (partial.working/path).unlink()
            for asset in assets.keys()-{path}:
                old_file = partial.working/asset
                new_asset = target.removesuffix('.xml')+asset[len(path.removesuffix('.xml')):]
                contents = old_file.read_bytes()
                if owner == cube and new_asset.endswith('/Ext/Help/ru.html'):
                    contents = contents.replace(b'Cube form help', b'Edited help after rename')
                    self.assertIn(b'Edited help after rename', contents)
                    edited_help = oid+'.1', new_asset, contents
                if owner == cube and new_asset.endswith('/Ext/Form/Module.bsl'):
                    contents = b'Procedure RenameWithHelp()\r\nEndProcedure\r\n'
                    edited_module = oid+'.0', new_asset, contents
                write(partial.working, new_asset, contents)
                old_file.unlink()
            renamed[oid] = (owner, target)
        self.assertIsNotNone(edited_help)
        self.assertIsNotNone(edited_module)
        help_key, help_path, help_contents = edited_help
        module_key, module_path, module_contents = edited_module
        params['baseline_id'] = partial.basis['baseline_id']
        plan = repository_baseline.run(dict(params, mode='plan_partial', executable=self.life.request['executable']))
        self.assertEqual({row['owner_id'] for row in plan['routed_records'] if row['option'] == 'overlay-external-form-name'},
                         renamed.keys())
        self.assertIn((help_key, help_path), {(row['name'], row['path']) for row in plan['routed_records']
                                             if row['option'] == 'bootstrap-opaque-help'})
        self.assertIn((module_key, module_path), {(row['name'], row['path']) for row in plan['routed_records']
                                                 if row['option'] == partial_form_files.OPAQUE_MODULE_OPTION})
        before, _ = cf_records.record_fingerprints(partial.cache.load_state()[1])
        before_versions = repository_cache.versions(
            cf_records.read_records(partial.cache.load_state()[1], {'versions'})['versions'])
        partial.oid = next(iter(renamed))
        dto, compiled = partial.prepare(stored=True)
        changed = renamed.keys() | {help_key, module_key}
        self.assertEqual(set(compiled['changed_records']), changed)
        self.assertEqual(set(dto['changed_ids']), renamed.keys())
        self.assertEqual(dto['new_ids'], [])
        self.assertEqual(dto['removed_ids'], [])
        target_versions = repository_cache.versions(
            cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertEqual({key: target_versions[key] for key in before_versions.keys()-changed},
                         {key: value for key, value in before_versions.items() if key not in changed})
        partial.advance(dto, compiled)
        partial.oid = table
        after, _ = cf_records.record_fingerprints(partial.cache.load_state()[1])
        self.assertEqual({key for key in before if before[key] != after[key]}, changed | {'versions'})
        for oid, (_, path) in renamed.items():
            self.assertEqual(partial.coverage['objects'][oid]['definition']['path'], path)
            self.assertIn(path.removesuffix('.xml')+'/Ext/Form.xml', partial.coverage['entries'][oid+'.0']['outputs'])
        self.assertIn(help_path, partial.coverage['entries'][help_key]['outputs'])
        self.assertEqual((Path(partial.basis['baseline_directory'])/help_path).read_bytes(), help_contents)
        self.assertTrue(xml_compare.file_equal(module_path, module_contents,
                                               (Path(partial.basis['baseline_directory'])/module_path).read_bytes()))
        for owner, path in renamed.values():
            remove_registrations(partial.working/scoped[owner]['definition']['path'], ('Form', renamed_name))
            declaration = partial.working/path
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
        verify_packet({}, renamed)
        for old in original_forms:
            self.assertIn(old, partial.coverage['objects'])
            self.assertIn(old+'.0', partial.coverage['entries'])
        self.assertFalse(partial.coverage['objects'].keys() & replacements.keys())
        for old, row in original_forms.items():
            path = scoped[row['parent_id']]['definition']['path']
            remove_registrations(partial.working/path, ('Form', scoped[old]['definition']['name']))
        verify_packet({}, original_forms)
        self.assertIn('ConfigDumpInfo.xml', partial.coverage['files'])

    def short_form_export(self,compiler,source,output,platform):
        from compiler_fixtures import shorten_external_forms

        try:
            report=compiler.execute('cf','export',source,output,'--platform',platform)
        except ibcmd_backend.CompilationRejected as error:
            if error.codes!={'entry_export_failed'}:raise
            return error.report
        form=shorten_external_forms(output,report)
        storage=report['export']['storage']
        versions,=(row for row in storage['entries'] if row['logical_key']=='versions')
        self.assertIn(versions['outputs'],([],['ConfigDumpInfo.xml']))
        if (output/'ConfigDumpInfo.xml').exists():
            (output/'ConfigDumpInfo.xml').unlink()
            report['export']['files_written']-=1
        storage[versions['disposition']]-=1
        storage['failed']+=1
        message=f'ConfigDumpInfo.xml not written: form {form} has no canonical metadata reference'
        versions.update(outputs=[],disposition='failed',message=message)
        report.update(ok=False,errors=[dict(code='entry_export_failed',message=message)])
        return report

    def test_recovered_export_refuses_an_occupied_path_or_incorrect_form_name(self):
        from crs_tools.exports import external_form_export
        from test_partial_resources import PartialResourceFamilyTests

        oid, path, _, _ = self.install_external_source_tree()
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        state, source = partial.cache.load_state()
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd', executable=self.life.request['executable'],
                                                       base_cf=str(source)))) as compiler:
            output = compiler.work / 'unadjusted'
            report = self.short_form_export(compiler,source,output,state['platform'])
            failed = next(row for row in report['export']['storage']['entries'] if row['disposition']=='failed')
            match = external_form_export.VERSION_FAILURE.fullmatch(failed['message'])
            self.assertIsNotNone(match)
            form = next(row for row in report['export']['storage']['entries'] if row['logical_key']==match[1])
            short, = form['outputs']
            original = (output / short).read_bytes()
            occupied = output / (path[:-4] + '/' + short)
            occupied.parent.mkdir(parents=True, exist_ok=True)
            occupied.write_bytes(original)
            report['export']['files_written'] += 1
            with self.assertRaisesRegex(ValueError, 'already occupied'):
                external_form_export.recover(source, output, state['platform'], report)
            self.assertEqual((output / short).read_bytes(), original)
            self.assertEqual(occupied.read_bytes(), original)
            occupied.unlink()
            report['export']['files_written'] -= 1
            set_property(output / short, 'Name', 'UnexpectedName')
            with self.assertRaisesRegex(ValueError, 'differs from its native registration'):
                external_form_export.recover(source, output, state['platform'], report)

    def test_partial_renames_external_forms_and_edits_whole_layout_module_and_help(self):
        from crs_tools.exports import export_coverage
        from crs_tools.changes import partial_form_files
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from test_form_reference_types import platform_form
        from test_partial_resources import PartialResourceFamilyTests

        _, _, native_rows, _ = self.install_external_source_tree()
        forms = {oid: row['parent_id'] for oid, row in native_rows.items() if row['streams']}
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(next(iter(forms)))
        params = dict(cache_directory=str(partial.cache.directory), baseline_id=partial.basis['baseline_id'],
                      executable=self.life.request['executable'])
        partial_workspace.materialize(dict(params, object_ids=sorted(forms.keys() | set(forms.values()))))
        scoped = partial.coverage['objects']
        catalog = next(oid for oid, row in scoped.items() if (row['definition'] or {}).get('kind') == 'Catalog')
        catalog_type = 'cfg:CatalogRef.'+scoped[catalog]['definition']['name']
        expected = {}
        changed_layouts = set()
        changed_modules = set()
        typed_forms = set()
        added_help = {}
        name = 'CRSFormWithRenamedResources'
        for oid, owner in forms.items():
            description = scoped[oid]['definition']
            parent = scoped[owner]['definition']
            owner_file = partial.working/parent['path']
            raw = owner_file.read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            children = root[0].find(Q+'ChildObjects')
            next(child for child in children.findall(Q+'Form') if child.text == description['name']).text = name
            owner_file.write_text(xml_namespaces.render(root, raw, scopes), encoding='utf-8')
            old_path = description['path']
            path = Path(old_path).with_name(name+'.xml').as_posix()
            raw = (partial.working/old_path).read_text(encoding='utf-8-sig')
            root, scopes = xml_namespaces.parse(raw)
            root[0].find(Q+'Properties/'+Q+'Name').text = name
            write(partial.working, path, xml_namespaces.render(root, raw, scopes).encode())
            (partial.working/old_path).unlink()
            assets = {}
            for suffix in ('/Ext/Form.xml', '/Ext/Form/Module.bsl'):
                old = partial.working/(old_path.removesuffix('.xml')+suffix)
                target = path.removesuffix('.xml')+suffix
                contents = old.read_bytes()
                if suffix.endswith('.xml') and parent['kind'] != 'Table':
                    text = contents.decode('utf-8-sig').replace('\r\n', '\n')
                    if parent['kind'] == 'DimensionTable':
                        text = platform_form(text, catalog_type)
                        self.assertIn(catalog_type, text)
                        typed_forms.add(oid)
                    node, scopes = xml_namespaces.parse(text)
                    bar = node.find('{http://v8.1c.ru/8.3/xcf/logform}AutoCommandBar')
                    bar.set('name', bar.get('name')+'Renamed')
                    contents = xml_namespaces.render(node, text, scopes).encode()
                    changed_layouts.add(oid)
                if suffix.endswith('.bsl') and parent['kind'] != 'Cube':
                    contents = (b'' if parent['kind'] == 'DimensionTable'
                                else b'Procedure RenamedModule()\r\nEndProcedure\r\n')
                    changed_modules.add(oid)
                write(partial.working, target, contents)
                old.unlink()
                assets[target] = contents
            if parent['kind'] == 'Table':
                prefix = path.removesuffix('.xml')+'/Ext/Help'
                files = {
                    prefix+'.xml': (
                        b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>'),
                    prefix+'/ru.html': xml_compare.HELP_DOCTYPE+b'<html><body>First help on a renamed form</body></html>',
                }
                for target, contents in files.items():
                    write(partial.working, target, contents)
                assets.update(files)
                added_help[oid+'.1'] = prefix+'.xml'
            expected[oid] = path, assets
        plan = repository_baseline.run(dict(params, mode='plan_partial'))
        self.assertEqual({row['owner_id'] for row in plan['routed_records']
                          if row['option'] == partial_form_files.OPAQUE_LAYOUT_OPTION}, changed_layouts)
        self.assertEqual({row['owner_id'] for row in plan['routed_records']
                          if row['option'] == partial_form_files.OPAQUE_MODULE_OPTION}, changed_modules)
        self.assertEqual({row['name']: row['path'] for row in plan['routed_records']
                          if row['option'] == 'bootstrap-opaque-help'}, added_help)
        streams = {oid+'.0' for oid in forms}
        source = partial.cache.load_state()[1]
        original_streams = cf_records.read_records(source, streams)
        original_versions = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(set(compiled['changed_records']), forms.keys() | streams)
        self.assertEqual(set(compiled['added_records']), added_help.keys())
        self.assertEqual(set(dto['changed_ids']), forms.keys())
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        target_versions = repository_cache.versions(
            cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertEqual({key: target_versions[key] for key in original_versions.keys()-forms.keys()-streams},
                         {key: value for key, value in original_versions.items() if key not in forms and key not in streams})
        sent = packet_objects(dto)
        for oid, (path, assets) in expected.items():
            docs, _, emitted = sent[oid]
            self.assertEqual(native.val(docs[0][3]), forms[oid])
            if oid in typed_forms:
                self.assertIn(catalog, native.metadata_relations(docs[0][14]))
            key = oid+'.0'
            self.assertEqual(set(emitted), {key, oid+'.1'} if oid+'.1' in added_help else {key})
            module = path.removesuffix('.xml')+'/Ext/Form/Module.bsl'
            if oid not in changed_layouts:
                partial_form_files.verify_module_only(original_streams[key], emitted[key], module, assets[module])
            if oid not in changed_modules:
                self.assertEqual(export_coverage._form_module(original_streams[key]), export_coverage._form_module(emitted[key]))
        partial.advance(dto, compiled)
        frozen = Path(partial.basis['baseline_directory'])
        for oid, (path, assets) in expected.items():
            self.assertEqual(partial.coverage['objects'][oid]['definition']['path'], path)
            for filename, contents in assets.items():
                self.assertTrue(xml_compare.file_equal(filename, contents, (frozen/filename).read_bytes()), filename)

        help_key, = added_help
        form = help_key.removesuffix('.1')
        relocated = self.rename_external_form(partial, form, 'CRSFormWithClearedHelp')
        prefix = relocated.removesuffix('.xml')+'/Ext/Help'
        (partial.working/(prefix+'/ru.html')).unlink()
        write(partial.working, prefix+'.xml',
              b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        plan = repository_baseline.run(dict(params, baseline_id=partial.basis['baseline_id'], mode='plan_partial'))
        self.assertIn(help_key, plan['resource_lifecycle']['removed_streams'])
        self.assertTrue(any(row['name'] == help_key and row['option'] == 'bootstrap-opaque-help'
                            for row in plan['routed_records']))
        source = partial.cache.load_state()[1]
        old_versions = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
        partial.oid = form
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(compiled['removed_records'], [help_key])
        self.assertEqual(compiled['changed_records'], [form])
        self.assertEqual(dto['changed_ids'], [form])
        docs, _, emitted = packet_objects(dto)[form]
        self.assertFalse(emitted)
        self.assertEqual(native.val(docs[0][3]), forms[form])
        updated = repository_cache.versions(
            cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertNotIn(help_key, updated)
        self.assertEqual({key: updated[key] for key in old_versions.keys()-{form, help_key}},
                         {key: value for key, value in old_versions.items() if key not in {form, help_key}})
        partial.advance(dto, compiled)
        self.assertNotIn(help_key, partial.coverage['entries'])
        self.assertEqual(partial.coverage['objects'][form]['definition']['path'], relocated)
        frozen = Path(partial.basis['baseline_directory'])
        self.assertFalse((frozen/(prefix+'/ru.html')).exists())

    def rename_external_form(self, partial, form, name):
        declarations = partial.coverage['objects']
        original = declarations[form]['definition']
        owner = declarations[form]['parent_id']
        owner_path = partial.working/declarations[owner]['definition']['path']
        raw = owner_path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        registration = next(child for child in tree[0].find(Q+'ChildObjects').findall(Q+'Form')
                            if child.text == original['name'])
        registration.text = name
        owner_path.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        new_path = Path(original['path']).with_name(name+'.xml').as_posix()
        old_file = partial.working/original['path']
        raw = old_file.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].find(Q+'Properties/'+Q+'Name').text = name
        write(partial.working, new_path, xml_namespaces.render(tree, raw, scopes).encode())
        old_file.unlink()
        old_file.with_suffix('').rename((partial.working/new_path).with_suffix(''))
        return new_path

    def test_partial_combines_external_form_lifecycle_with_constant_changes(self):
        import shutil

        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from test_partial_resources import PartialResourceFamilyTests

        _, _, rows, _ = self.install_external_source_tree()
        form = next(oid for oid, row in rows.items() if row['streams'])
        owner = rows[form]['parent_id']
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(form)
        root = partial.state['root_id']
        params = dict(cache_directory=str(partial.cache.directory), baseline_id=partial.basis['baseline_id'],
                      executable=self.life.request['executable'])
        partial_workspace.materialize(dict(params, object_ids=[root, owner]))
        owner_path = partial.working/partial.coverage['objects'][owner]['definition']['path']
        new_path = self.rename_external_form(partial, form, 'CRSFormAlongsideConstant')

        constant_id = str(uuid4())
        name = 'CRSConstantAlongsideForm'
        fixture_path = Path(__file__).with_name('fixtures')/'ibcmd_document/target/Constants/CRSAPI_XML851Constant.xml'
        raw = fixture_path.read_text(encoding='utf-8-sig').replace('CRSAPI_XML851Constant', name)
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].set('uuid', constant_id)
        for element in tree[0].find(Q+'InternalInfo').iter():
            if element.tag in (XR+'TypeId', XR+'ValueId'):
                element.text = str(uuid4())
        constant = xml_namespaces.render(tree, raw, scopes).encode()
        constant_path = f'Constants/{name}.xml'
        register(partial.working/'Configuration.xml', 'Constant', name)
        write(partial.working, constant_path, constant)

        plan = repository_baseline.run(dict(params, mode='plan_partial'))
        self.assertIn((form, 'overlay-external-form-name'),
                      {(row['owner_id'], row['option']) for row in plan['routed_records']})
        self.assertEqual(next(row['option'] for row in plan['routed_records'] if row['owner_id'] == constant_id),
                         '--metadata-xml')
        source = partial.cache.load_state()[1]
        initial = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(set(dto['changed_ids']), {form, root})
        self.assertEqual(dto['new_ids'], [constant_id])
        self.assertEqual(set(compiled['added_records']), {constant_id})
        self.assertEqual(set(compiled['changed_records']), {form, root})
        updated = repository_cache.versions(
            cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertEqual({key: updated[key] for key in initial.keys()-{form, root}},
                         {key: value for key, value in initial.items() if key not in {form, root}})
        self.assertEqual(native.val(packet_objects(dto)[form][0][0][3]), owner)
        partial.advance(dto, compiled)
        saved = Path(partial.basis['baseline_directory'])
        self.assertEqual(partial.coverage['objects'][form]['definition']['path'], new_path)
        self.assertTrue(xml_compare.file_equal(constant_path, constant, (saved/constant_path).read_bytes()))
        expected_removed = {key for key, row in partial.coverage['entries'].items()
                            if row['owner_id'] in {constant_id, form}}
        remove_registrations(partial.working/'Configuration.xml', ('Constant', name))
        remove_registrations(owner_path, ('Form', Path(new_path).stem))
        (partial.working/constant_path).unlink()
        (partial.working/new_path).unlink()
        shutil.rmtree((partial.working/new_path).with_suffix(''))
        partial.oid = owner
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(set(dto['removed_ids']), {form, constant_id})
        self.assertEqual(set(compiled['removed_records']), expected_removed)
        self.assertEqual(set(dto['changed_ids']), {root, owner})
        partial.advance(dto, compiled)
        self.assertFalse(partial.coverage['objects'].keys() & {form, constant_id})

    def test_partial_renames_external_forms_and_adds_subsystem_referencing_their_owners(self):
        self.verify_external_form_subsystem_dependencies(include_forms=False)

    def test_partial_subsystem_references_external_forms_under_their_new_names(self):
        self.verify_external_form_subsystem_dependencies(include_forms=True)

    def test_partial_subsystem_references_created_and_replaced_external_forms(self):
        self.verify_external_form_subsystem_dependencies(include_forms=True, create_forms=True)

    def verify_external_form_subsystem_dependencies(self, *, include_forms, create_forms=False):
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from crs_tools.metadata.native_object_reader import metadata_reference_counts
        from test_partial_resources import PartialResourceFamilyTests

        external, _, rows, _ = self.install_external_source_tree()
        classes = {metadata_identifiers.class_id(kind): kind for kind in ('Table', 'Cube')}
        forms = {classes[rows[row['parent_id']]['class_id']]: (oid, row['parent_id'])
                 for oid, row in rows.items()
                 if row['streams'] and rows[row['parent_id']]['class_id'] in classes}
        self.assertEqual(set(forms), {'Table', 'Cube'})
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(forms['Table'][0])
        root = partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'],
            object_ids=[root, *(owner for _, owner in forms.values()), forms['Cube'][0]]))
        retired = set()
        if create_forms:
            new_forms = {}
            for kind, (form, owner) in forms.items():
                old = partial.coverage['objects'][form]['definition']['path']
                path = Path(old).with_name('CRSNewWithSubsystem.xml').as_posix() if kind == 'Cube' else old
                owner_file = partial.working/partial.coverage['objects'][owner]['definition']['path']
                if path != old:
                    raw = owner_file.read_text(encoding='utf-8-sig')
                    tree, scopes = xml_namespaces.parse(raw)
                    E.SubElement(tree[0].find(Q+'ChildObjects'), Q+'Form').text = Path(path).stem
                    owner_file.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
                    prefix = old.removesuffix('.xml')
                    for asset in (partial.working/prefix).rglob('*'):
                        if asset.is_file():
                            name = asset.relative_to(partial.working).as_posix()
                            write(partial.working, path.removesuffix('.xml')+name[len(prefix):], asset.read_bytes())
                else:
                    retired.add(form)
                raw = (partial.working/old).read_text(encoding='utf-8-sig')
                tree, scopes = xml_namespaces.parse(raw)
                oid = str(uuid4())
                tree[0].set('uuid', oid)
                tree[0].find(Q+'Properties/'+Q+'Name').text = Path(path).stem
                write(partial.working, path, xml_namespaces.render(tree, raw, scopes).encode())
                forms[kind] = (oid, owner)
                new_forms[oid] = path
            partial.oid = forms['Table'][1]
        else:
            new_forms = {form: self.rename_external_form(partial, form,
                             'CRSRenamedWithSubsystem' if include_forms else 'CRSRenamed'+kind+'WithSubsystem')
                         for kind, (form, _) in forms.items()}

        fixture_path = Path(__file__).with_name('fixtures')/'compiled_subsystems.json'
        fixture = json.loads(fixture_path.read_text(encoding='utf-8'))
        template = next(row['xml'] for row in fixture['objects'] if row['parent_id'] == fixture['root_id'])
        tree, scopes = xml_namespaces.parse(template)
        subsystem, name = str(uuid4()), 'CRSExternalFormSubsystem'
        tree[0].set('uuid', subsystem)
        tree[0].find(Q+'ChildObjects')[:] = []
        props = tree[0].find(Q+'Properties')
        props.find(Q+'Name').text = name
        content = props.find(Q+'Content')
        if content is None:
            content = E.SubElement(props, Q+'Content')
        content[:] = []
        references = {}
        for kind, (form, owner) in sorted(forms.items()):
            reference = f"ExternalDataSource.{rows[external]['name']}.{kind}.{rows[owner]['name']}"
            references[reference] = owner
            if include_forms:
                references[reference+'.Form.'+Path(new_forms[form]).stem] = form
        for reference in references:
            E.SubElement(content, XR+'Item',
                         {'{http://www.w3.org/2001/XMLSchema-instance}type': 'xr:MDObjectRef'}).text = reference
        path = f'Subsystems/{name}.xml'
        submitted = xml_namespaces.render(tree, template, scopes).encode()
        register(partial.working/'Configuration.xml', 'Subsystem', name)
        write(partial.working, path, submitted)

        dto, compiled = partial.prepare(stored=True)
        added = {subsystem}
        if create_forms:
            added.update(new_forms)
            added.update(form+'.0' for form in new_forms)
        self.assertEqual(set(compiled['added_records']), added)
        changed = ({owner for _, owner in forms.values()} if create_forms else new_forms.keys()) | {root}
        self.assertEqual(set(compiled['changed_records']), changed)
        self.assertEqual(set(dto['changed_ids']), changed)
        self.assertEqual(set(dto['new_ids']), new_forms.keys() | {subsystem} if create_forms else {subsystem})
        self.assertEqual(set(dto['removed_ids']), retired)
        packet = packet_objects(dto)
        relations = native.metadata_relations(packet[subsystem][0][0][14])
        body = native.Parser(packet[subsystem][1].decode('utf-8-sig')).documents()
        members = metadata_reference_counts(body)
        for form, owner in forms.values():
            self.assertEqual(native.val(packet[form][0][0][3]), owner)
            self.assertEqual(native.val(packet[form][0][0][9]), Path(new_forms[form]).stem)
        for referenced in references.values():
            self.assertEqual(members[referenced], 1)
            self.assertEqual(relations[referenced], 0)
        self.assertFalse(retired & members.keys())
        self.assertFalse(retired & relations.keys())
        source = partial.cache.load_state()[1]
        before = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
        after = repository_cache.versions(cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        retained = before.keys()-changed-set(compiled['removed_records'])
        self.assertEqual({key: after[key] for key in retained}, {key: before[key] for key in retained})
        partial.advance(dto, compiled)
        for form, new_path in new_forms.items():
            self.assertEqual(partial.coverage['objects'][form]['definition']['path'], new_path)
        saved = Path(partial.basis['baseline_directory'])/path
        self.assertTrue(xml_compare.file_equal(path, saved.read_bytes(), submitted))
        if not create_forms:
            return

        # A second replacement keeps the qualified name in a frozen subsystem.
        old, table = forms['Table']
        replacement = str(uuid4())
        form_file = partial.working/new_forms[old]
        raw = form_file.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].set('uuid', replacement)
        form_file.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        (partial.working/path).unlink()
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(set(dto['changed_ids']), {subsystem, table})
        self.assertEqual(dto['new_ids'], [replacement])
        self.assertEqual(dto['removed_ids'], [old])
        packet = packet_objects(dto)
        self.assertEqual(native.val(packet[replacement][0][0][3]), table)
        relations = native.metadata_relations(packet[subsystem][0][0][14])
        self.assertEqual(relations[replacement], 0)
        self.assertNotIn(old, relations)
        diff = Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn(path+' [native references]', diff)
        self.assertIn('-'+old, diff)
        self.assertIn('+'+replacement, diff)
        partial.advance(dto, compiled)
        self.assertNotIn(old, partial.coverage['objects'])
        self.assertEqual(partial.coverage['objects'][replacement]['definition']['path'], new_forms[old])
        saved = Path(partial.basis['baseline_directory'])/path
        self.assertTrue(xml_compare.file_equal(path, saved.read_bytes(), submitted))
        self.assertFalse((partial.working/path).exists())

    def test_renamed_external_form_uses_new_catalog_and_retains_existing_document_type(self):
        self.verify_external_form_target_types(opaque_root=False)

    def test_external_form_uses_new_catalog_registered_without_root_xml(self):
        self.verify_external_form_target_types(opaque_root=True)

    def test_external_form_replacement_uses_catalog_created_in_same_packet(self):
        self.verify_external_form_target_types(opaque_root=False, replace_form=True)

    def external_form_with_document_type(self, *, opaque_root=False):
        from crs_tools.cache import repository_cache
        from test_form_reference_types import platform_form
        from test_partial_resources import PartialResourceFamilyTests

        _, _, rows, _ = self.install_external_source_tree()
        form = next(oid for oid, row in rows.items() if row['streams'])
        owner = rows[form]['parent_id']
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        if opaque_root:
            root, _, _ = repository_cache.inventory(self.life.case.fixture['context'])
            self.hide_declarations(root)
        partial.initialize(form)
        root = partial.state['root_id']
        partial_workspace.materialize(dict(cache_directory=str(partial.cache.directory),
            baseline_id=partial.basis['baseline_id'], object_ids=[owner] if opaque_root else [root, owner]))
        document, old_name = next((oid, row['definition']['name']) for oid, row in partial.coverage['objects'].items()
                                  if (row['definition'] or {}).get('kind') == 'Document')
        declaration_path = partial.coverage['objects'][form]['definition']['path']
        layout_suffix = '/Ext/Form.xml'
        original = (partial.working/(declaration_path.removesuffix('.xml')+layout_suffix)).read_text(encoding='utf-8-sig')
        old_type = 'cfg:DocumentRef.'+old_name

        renamed = self.rename_external_form(partial, form, 'CRSFormWithDocumentType')
        layout = renamed.removesuffix('.xml')+layout_suffix
        write(partial.working, layout, platform_form(original, old_type).encode())
        dto, compiled = partial.prepare(stored=True)
        self.assertIn(document, native.metadata_relations(packet_objects(dto)[form][0][0][14]))
        partial.advance(dto, compiled)
        return partial, form, document, old_type, original

    def verify_external_form_target_types(self, *, opaque_root, replace_form=False):
        from crs_tools.exports import partial_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare
        from test_form_reference_types import platform_form

        partial, form, document, old_type, original = self.external_form_with_document_type(opaque_root=opaque_root)
        root = partial.state['root_id']
        owner = partial.coverage['objects'][form]['parent_id']
        catalog = str(uuid4())
        name = 'CRSTypeCreatedAlongsideForm'
        fixture_path = Path(__file__).with_name('fixtures')/'ibcmd_document/baseline/Catalogs/CRSAPI_TestCatalog.xml'
        raw = fixture_path.read_text(encoding='utf-8-sig').replace('CRSAPI_TestCatalog', name)
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].set('uuid', catalog)
        for element in tree[0].find(Q+'InternalInfo').iter():
            if element.tag in (XR+'TypeId', XR+'ValueId'):
                element.text = str(uuid4())
        catalog_xml = xml_namespaces.render(tree, raw, scopes).encode()
        catalog_path = f'Catalogs/{name}.xml'
        if opaque_root:
            from crs_tools.changes import root_registration_edits as registrations

            self.assertIsNone(partial.coverage['objects'][root]['definition'])
            state, source = partial.cache.load_state()
            plan = registrations.template(partial.coverage, source, state['platform'])
            catalogs = plan['collections']['Catalog']
            catalogs['after'].append(catalog)
            partial_baseline.json_file(partial.working/registrations.PLAN_FILE,
                                      dict(schema=1, collections=dict(Catalog=catalogs)))
        else:
            register(partial.working/'Configuration.xml', 'Catalog', name)
        write(partial.working, catalog_path, catalog_xml)
        renamed = self.rename_external_form(partial, form, 'CRSFormWithNewCatalogType')
        target_form = form
        changed_ids = {form, root}
        removed = set()
        added = {catalog}
        changed_records = {root, form, form+'.0'}
        if replace_form:
            target_form = str(uuid4())
            declaration = partial.working/renamed
            raw = declaration.read_text(encoding='utf-8-sig')
            tree, scopes = xml_namespaces.parse(raw)
            tree[0].set('uuid', target_form)
            declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
            partial.oid = owner
            changed_ids = changed_records = {owner, root}
            added.update({target_form,target_form+'.0'})
            removed = {form,form+'.0'}
        layout = renamed.removesuffix('.xml')+'/Ext/Form.xml'
        layout_xml = platform_form(original, old_type, 'cfg:CatalogRef.'+name).encode()
        write(partial.working, layout, layout_xml)

        source = partial.cache.load_state()[1]
        initial = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
        dto, compiled = partial.prepare(stored=True)
        self.assertEqual(set(dto['new_ids']), {catalog, target_form}-{form})
        self.assertEqual(set(dto['changed_ids']), changed_ids)
        self.assertEqual(set(dto['removed_ids']), {form} if replace_form else set())
        self.assertEqual(set(compiled['added_records']), added)
        self.assertEqual(set(compiled['changed_records']), changed_records)
        self.assertEqual(set(compiled['removed_records']), removed)
        sent = packet_objects(dto)
        self.assertEqual(native.val(sent[target_form][0][0][3]), owner)
        related = native.metadata_relations(sent[target_form][0][0][14])
        self.assertTrue({document, catalog} <= related.keys())
        unaffected = initial.keys()-changed_records-removed
        updated = repository_cache.versions(
            cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertEqual({key: updated[key] for key in unaffected}, {key: initial[key] for key in unaffected})
        partial.advance(dto, compiled)
        self.assertEqual(partial.coverage['objects'][target_form]['definition']['path'], renamed)
        saved = Path(partial.basis['baseline_directory'])
        self.assertTrue(xml_compare.file_equal(catalog_path, catalog_xml, (saved/catalog_path).read_bytes()))
        self.assertTrue(xml_compare.file_equal(layout, layout_xml, (saved/layout).read_bytes()))

    def test_external_form_rename_rebinds_unchanged_layout_after_document_replacement(self):
        from crs_tools.changes import partial_form_files
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import xml_compare

        partial, form, document, _, _ = self.external_form_with_document_type()
        owner = partial.coverage['objects'][form]['parent_id']
        root = partial.state['root_id']
        key = form+'.0'
        config = dict(cache_directory=str(partial.cache.directory), executable=self.life.request['executable'])
        for edit_files in (False, True):
            with self.subTest(edit_files=edit_files):
                settings = dict(config, baseline_id=partial.basis['baseline_id'])
                partial_workspace.materialize(dict(settings, object_ids=[document]))
                path = partial.coverage['objects'][document]['definition']['path']
                declaration = partial.working/path
                raw = declaration.read_text(encoding='utf-8-sig')
                tree, scopes = xml_namespaces.parse(raw)
                replacement = str(uuid4())
                tree[0].set('uuid', replacement)
                node = tree[0].find(Q+"InternalInfo/"+XR+"GeneratedType[@category='Ref']/"+XR+"TypeId")
                old_ref = node.text
                for element in tree[0].find(Q+'InternalInfo').iter():
                    if element.tag in (XR+'TypeId', XR+'ValueId'):
                        element.text = str(uuid4())
                new_ref = node.text
                declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
                name = 'CRSRenamedWithInterface' if edit_files else 'CRSRenamedWithDocumentSwap'
                renamed = self.rename_external_form(partial, form, name)
                layout = renamed.removesuffix('.xml')+'/Ext/Form.xml'
                module = layout.removesuffix('.xml')+'/Module.bsl'
                if edit_files:
                    raw = (partial.working/layout).read_text(encoding='utf-8-sig')
                    tree, scopes = xml_namespaces.parse(raw)
                    bar = tree.find('{http://v8.1c.ru/8.3/xcf/logform}AutoCommandBar')
                    bar.set('name', bar.get('name')+'Retargeted')
                    write(partial.working, layout, xml_namespaces.render(tree, raw, scopes).encode())
                    write(partial.working, module, b'Procedure ReadReplacement()\r\nEndProcedure\r\n')
                expected_module = (partial.working/module).read_bytes()
                expected_layout = (partial.working/layout).read_bytes()
                plan = repository_baseline.run(dict(settings, mode='plan_partial'))
                proof = plan['form_type_retargets'][key]
                self.assertEqual(proof['path'], layout)
                self.assertEqual(proof['types'], {old_ref:new_ref})
                self.assertEqual(proof.get('module_path'), module if edit_files else None)
                self.assertIn(dict(name=key, owner_id=form, path=layout, option=partial_form_files.OPAQUE_LAYOUT_OPTION),
                              plan['routed_records'])
                source = partial.cache.load_state()[1]
                initial = repository_cache.versions(cf_records.read_records(source, {'versions'})['versions'])
                dto, compiled = partial.prepare(stored=True)
                self.assertEqual(dto['new_ids'], [replacement])
                self.assertEqual(dto['removed_ids'], [document])
                references = {record for record, ids in compiled['retargeted_streams'].items() if document in ids}
                self.assertTrue(references-{key})
                self.assertEqual(set(compiled['changed_records']), {root, form, key}|references)
                sent = packet_objects(dto)
                self.assertEqual(native.val(sent[form][0][0][3]), owner)
                related = native.metadata_relations(sent[form][0][0][14])
                self.assertIn(replacement, related)
                self.assertNotIn(document, related)
                diff = Path(compiled['diff_file']).read_text(encoding='utf-8')
                self.assertIn(layout+' [native types]', diff)
                self.assertIn('-'+old_ref,diff)
                self.assertIn('+'+new_ref,diff)
                versions = repository_cache.versions(
                    cf_records.read_records(compiled['compiled_cf'], {'versions'})['versions'])
                retained = initial.keys()-set(compiled['changed_records'])-set(compiled['removed_records'])
                self.assertEqual({name: versions[name] for name in retained}, {name: initial[name] for name in retained})
                partial.advance(dto, compiled)
                saved = Path(partial.basis['baseline_directory'])
                self.assertTrue(xml_compare.file_equal(layout, expected_layout, (saved/layout).read_bytes()))
                self.assertTrue(xml_compare.file_equal(module, expected_module, (saved/module).read_bytes()))
                document = replacement

    def hide_declarations(self, *object_ids):
        from unittest.mock import patch
        from crs_tools.ibcmd import Driver

        export = Driver.export_configuration

        def omit_declarations(driver, cf, destination, *args, **kwargs):
            result = export(driver, cf, destination, *args, **kwargs)
            report = result['export']
            storage = report['storage']
            for row in storage['entries']:
                if row['logical_key'] not in object_ids or row['disposition'] != 'supported':
                    continue
                for path in row['outputs']:
                    (Path(destination)/path).unlink()
                report['files_written'] -= len(row['outputs'])
                storage['supported'] -= 1
                storage['opaque'] += 1
                row.update(disposition='opaque', outputs=[])
            return result

        override = patch.object(Driver, 'export_configuration', omit_declarations)
        override.start()
        self.addCleanup(override.stop)

    def test_partial_recovers_form_paths_with_unrelated_export_failure(self):
        from crs_tools.exports import external_form_export
        from crs_tools.exports import partial_baseline
        from test_partial_resources import PartialResourceFamilyTests

        oid, _, forms, _ = self.install_external_source_tree()
        partial = PartialResourceFamilyTests()
        partial.life = self.life
        partial.initialize(oid)
        state, source = partial.cache.load_state()
        unrelated = next(key for key, row in partial.coverage['objects'].items()
                         if (row['definition'] or {}).get('kind') == 'Catalog')
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd', executable=self.life.request['executable'],
                                                       base_cf=str(source)))) as compiler:
            output = compiler.work/'partial-export'
            report = self.short_form_export(compiler,source,output,state['platform'])
            storage = report['export']['storage']
            row = next(item for item in storage['entries'] if item['logical_key'] == unrelated)
            path, = row['outputs']
            (output/path).unlink()
            report['export']['files_written'] -= 1
            storage['failed'] += 1
            storage['supported'] -= 1
            row.update(disposition='failed', outputs=[], message='Test unrelated declaration failure')
            self.assertIsNone(external_form_export.recover(source,output,state['platform'],report))
            external_form_export.recover(source,output,state['platform'],report,allow_partial=True)
            self.assertFalse(report['ok'])
            self.assertEqual(storage['failed'], 1)
            coverage = partial_baseline.coverage(state, source, output, report)
            self.assertEqual(coverage['entries'][unrelated]['status'], 'failed')
            self.assertEqual(coverage['entries']['versions']['status'], 'opaque')
            for form, item in forms.items():
                if item['streams']:
                    parent = coverage['objects'][item['parent_id']]['definition']['path']
                    self.assertEqual(coverage['objects'][form]['definition']['path'],
                                     parent.removesuffix('.xml')+'/Forms/ProbeForm.xml')

    def test_external_owner_patch_verifies_values_and_preserves_every_other_byte(self):
        from crs_tools.metadata import native_identity
        from crs_tools.changes import external_form_creation

        rows = native_fixture('native_external_source_tree')['records']
        owner, row = next((oid, row) for oid, row in rows.items()
                          if row['class_id'] == metadata_identifiers.class_id('Table'))
        original = row['body'].encode('utf-8-sig' if row['bom'] else 'utf-8')
        text = original.decode('utf-8-sig')
        body = native_identity.common_identity(native.Parser(text).documents(), owner)
        synonym = body[3]
        # A stock overlay may format an untouched empty synonym differently.
        original = splice(original, text, [(synonym.start, synonym.end, '{ 0 }')])
        text = original.decode('utf-8-sig')
        body = native_identity.common_identity(native.Parser(text).documents(), owner)
        synonym = body[3]
        comment = body[4]
        change = (comment.start, comment.end, '"Confirmed"')
        expected = splice(original, text, [change])
        overlay = splice(original, text, [change, (synonym.start, synonym.end, '{0}')])
        self.assertEqual(external_form_creation.bind_owner_patch(original, overlay, owner, {'Comment': 'Confirmed'}),
                         expected)
        with self.assertRaisesRegex(ValueError, 'intended Comment'):
            external_form_creation.bind_owner_patch(original, overlay, owner, {'Comment': 'Different'})
        with self.assertRaisesRegex(ValueError, 'changed other native external owner bytes'):
            external_form_creation.bind_owner_patch(original, overlay+b' ', owner, {'Comment': 'Confirmed'})
