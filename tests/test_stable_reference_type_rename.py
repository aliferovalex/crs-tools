"""Projected declaration types preserve native bindings through all packet routes."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET

import test_configuration_commit as complete
import test_partial_rename as partial
import test_partial_structure_compilation as fixtures
from test_partial_structure_preparation import packet_objects

from crs_tools.exports import configuration_export
from crs_tools.changes import metadata_type_references
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_type_text


def declare_type(path, name):
    text = path.read_text(encoding='utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    q = configuration_export.Q
    types = root[0].find(q+'Properties/'+q+'Type')
    field = ET.Element(xml_type_text.Q+'Type')
    field.text = name
    types[:] = [field]
    prefix = name.split(':',1)[0]
    scopes.declarations[field] = {
        prefix:xml_type_text.CONFIG_NAMESPACE if prefix == 'cfg' else 'http://www.w3.org/2001/XMLSchema'}
    path.write_text(xml_namespaces.render(root,text,scopes),encoding='utf-8')


def native_types(raw):
    return metadata_type_references.type_ids(native.Parser(raw.decode('utf-8-sig')).documents())


def enum_choice_layout(working,layout):
    from test_extension_preparation import ExtensionPreparationTests

    fixture=ExtensionPreparationTests()
    fixture.working=working
    oid,path,ids,_=fixture.add_extension_enum()
    fixture.write_enum_choice_layout(layout)
    return oid,path,ids[-1]


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class StableValueRenameTests(unittest.TestCase):
    def test_complete_value_rename_preserves_native_form(self):
        from crs_tools.changes import metadata_references

        model=complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records=configuration_export.inventory(model.working)[2]
        form=next(row for row in records.values() if row['kind']=='CommonForm')
        name=form['path'][:-4]+'/Ext/Form.xml'
        layout=model.working/name
        enum,path,value=enum_choice_layout(model.working,layout)
        model.prepare_and_advance(direct_cache=True)
        key=form['id']+'.0'
        before=model.image[key]
        pair,=set(metadata_references.form_value_pairs(before))
        self.assertEqual(pair[1],value)
        expected=layout.read_bytes().replace(b'EnumValue.Closed',b'EnumValue.Completed',1)
        path.write_bytes(path.read_bytes().replace(b'<Name>Closed</Name>',b'<Name>Completed</Name>',1))
        dto,packet=model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(packet),{enum})
        self.assertEqual(dto['projected_reference_files'],[name])
        self.assertEqual(model.image[key],before)
        self.assertEqual(layout.read_bytes(),expected)
        self.assertEqual((Path(model.basis['baseline_directory'])/name).read_bytes(),expected)

    def partial_value_rename(self, *, change_title):
        from crs_tools.changes import metadata_references

        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        form=case.ids['CommonForm']
        layout=case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        name=layout.relative_to(case.working).as_posix()
        enum,path,value=enum_choice_layout(case.working,layout)
        model.model.advance(*model.model.prepare())
        key=form+'.0'
        before=case.image[key]
        version=case.coverage['entries'][key]['version']
        pair,=set(metadata_references.form_value_pairs(before))
        self.assertEqual(pair[1],value)
        path.write_bytes(path.read_bytes().replace(b'<Name>Closed</Name>',b'<Name>Completed</Name>',1))
        edited=set_form_title(layout) if change_title else layout.read_bytes()
        expected=edited.replace(b'EnumValue.Closed',b'EnumValue.Completed',1)
        owners={enum,form} if change_title else {enum}
        addressed=model.model.prepare_addressed(case.ids['Configuration'],
            [case.working/'Configuration.xml',path,layout],set())
        packet=packet_objects(addressed)
        self.assertTrue(owners<=packet.keys())
        self.assertEqual(form in packet,change_title)
        self.assertEqual(addressed['target_files'][name],expected)
        self.assertEqual(layout.read_bytes(),edited)
        if change_title:
            self.assertEqual(set(metadata_references.form_value_pairs(packet[form][2][key])),{pair})
        else:
            for file,row in case.coverage['files'].items():
                if row['owner_ids']==[form]:
                    (case.working/file).unlink(missing_ok=True)
        dto,compiled=model.model.prepare()
        packet=model.model.verify_packet(dto,compiled)
        self.assertEqual(set(packet),owners)
        if change_title:
            self.assertEqual(set(metadata_references.form_value_pairs(packet[form][2][key])),{pair})
            self.assertEqual(set(compiled['projected_reference_files']),{name})
        model.model.advance(dto,compiled)
        frozen=Path(case.basis['baseline_directory'])/name
        self.assertIn(b'EnumValue.Completed',frozen.read_bytes())
        if change_title:
            self.assertEqual(layout.read_bytes(),expected)
            self.assertEqual(frozen.read_bytes(),expected)
        else:
            self.assertFalse(layout.exists())
            self.assertEqual(case.image[key],before)
            self.assertEqual(case.coverage['entries'][key]['version'],version)

    def test_partial_and_addressed_value_rename_preserves_form_stream(self):
        self.partial_value_rename(change_title=False)

    def test_partial_and_addressed_value_rename_keeps_separate_layout_edit(self):
        self.partial_value_rename(change_title=True)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class StableTypeRenameTests(unittest.TestCase):
    def complete_rename(self, *, change_property):
        from test_settings_storage import set_property

        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        helper = fixtures.PartialStoredCompilationTests()
        helper.root = model.working/'Configuration.xml'
        helper.case = SimpleNamespace(working=model.working,basis=model.basis,
            coverage={'objects':{oid:{'definition':row} for oid,row in records.items()},'files':{}})
        old, new = 'ReferencedCatalogProbe', 'RenamedReferenceCatalog'
        owner, owner_file = helper.clone('Catalog',old)
        constant = next(row for row in records.values() if row['kind']=='Constant')
        path = model.working/constant['path']
        declare_type(path,'cfg:CatalogRef.'+old)
        model.prepare_and_advance(direct_cache=True)
        before = model.image[constant['id']]
        bindings = native_types(before)
        self.assertEqual(len(bindings),1)
        helper.root.write_bytes(helper.root.read_bytes().replace(f'>{old}<'.encode(),f'>{new}<'.encode()))
        moved = owner_file.with_name(new+'.xml')
        moved.write_bytes(owner_file.read_bytes().replace(old.encode(),new.encode()))
        owner_file.unlink()
        if change_property:
            set_property(path,'Comment','Reference still used after rename')
        submitted = path.read_bytes()
        expected = submitted.replace(f'CatalogRef.{old}'.encode(),f'CatalogRef.{new}'.encode())

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(owner,packet)
        self.assertEqual(dto['projected_reference_files'],[constant['path']])
        self.assertEqual(native_types(model.image[constant['id']]),bindings)
        if change_property:
            self.assertIn(constant['id'],packet)
            self.assertIn(b'Reference still used after rename',packet[constant['id']][1])
        else:
            self.assertNotIn(constant['id'],packet)
            self.assertEqual(model.image[constant['id']],before)
        self.assertEqual(path.read_bytes(),expected)
        self.assertEqual((Path(model.basis['baseline_directory'])/constant['path']).read_bytes(),expected)
        return model, constant['path']

    def test_complete_rename_preserves_native_declaration(self):
        self.complete_rename(change_property=False)

    def test_complete_rename_keeps_separate_declaration_edit(self):
        self.complete_rename(change_property=True)

    def test_partial_and_addressed_rename_keep_declaration_edits_and_explicit_type(self):
        from test_settings_storage import set_property

        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        constant, definition = next((oid,row['definition']) for oid,row in case.coverage['objects'].items()
                                    if (row['definition'] or {}).get('kind')=='Constant')
        old, new = 'ReferencedCatalogProbe', 'RenamedReferenceCatalog'
        catalog, _ = model.model.fixture.clone('Catalog',old)
        model.materialize([constant])
        path = case.working/definition['path']
        declare_type(path,'cfg:CatalogRef.'+old)
        model.model.advance(*model.model.prepare())
        bindings = native_types(case.image[constant])
        self.assertEqual(len(bindings),1)
        _, moved = model.rename(catalog,new)
        set_property(path,'Comment','Reference still used after rename')
        submitted = path.read_bytes()
        expected = submitted.replace(f'CatalogRef.{old}'.encode(),f'CatalogRef.{new}'.encode())
        addressed_files = [case.working/'Configuration.xml',path,moved,
                           *[file for file in moved.with_suffix('').rglob('*') if file.is_file()]]

        addressed = model.model.prepare_addressed(case.ids['Configuration'],addressed_files,set())
        sent = packet_objects(addressed)
        self.assertEqual(native_types(sent[constant][1]),bindings)
        self.assertEqual(addressed['target_files'][definition['path']],expected)
        self.assertEqual(path.read_bytes(),submitted)

        declare_type(path,'xs:boolean')
        explicit = model.model.prepare_addressed(case.ids['Configuration'],addressed_files,set())
        self.assertEqual(native_types(packet_objects(explicit)[constant][1]),set())
        self.assertNotIn('projected_reference_files',explicit['review'])
        path.write_bytes(submitted)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto,compiled)
        self.assertEqual(native_types(packet[constant][1]),bindings)
        self.assertIn(b'Reference still used after rename',packet[constant][1])
        self.assertEqual(set(compiled['projected_reference_files']),{definition['path']})
        self.assertEqual(path.read_bytes(),submitted)
        model.model.advance(dto,compiled)
        self.assertEqual(path.read_bytes(),expected)
        self.assertEqual((Path(case.basis['baseline_directory'])/definition['path']).read_bytes(),expected)
        self.assertFalse(model.model.fixture.compile(True)['has_changes'])

def declared_form_types(raw, *, nested=False):
    from crs_tools.metadata.forms import native_form_reader

    form = native_form_reader.bundle(raw)
    attributes = native_form_reader.attribute_entries(form)
    attribute, = (row for row in attributes if native.val(row[3]) == 'PlatformValue')
    if not nested:
        return {'attribute': metadata_type_references.type_ids(attribute[5])}
    return {
        **{native.val(row[3]): metadata_type_references.type_ids(row[5])
           for _, row in native_form_reader.column_entries(form, attribute, len(attributes))},
        **{native.val(row[1]): metadata_type_references.type_ids(row[2])
           for row in native_form_reader.parameter_entries(form)},
    }


def set_form_title(path):
    raw = path.read_bytes()
    if b'<AutoTitle>true</AutoTitle>' in raw:
        edited = raw.replace(b'<AutoTitle>true</AutoTitle>',b'<AutoTitle>false</AutoTitle>',1)
    else:
        edited = raw.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar',1)
    if edited == raw:
        raise AssertionError('The fixture form title did not change')
    path.write_bytes(edited)
    return edited


def edit_form_type(path, catalog, host=None):
    from test_form_reference_types import local_column_form, platform_form
    from test_partial_inline import append_catalog_table

    raw = path.read_text(encoding='utf-8-sig')
    reference = 'cfg:CatalogRef.'+catalog
    if host is None:
        edited = platform_form(raw,reference)
    else:
        name, table = append_catalog_table(host)
        edited = local_column_form(raw,'cfg:CatalogObject.'+name,'TableReference',table)
        edited = edited.replace('xs:boolean',reference)
        direct = f'<Column name="DirectReference" id="8"><Type><v8:Type>{reference}</v8:Type></Type></Column>'
        parameter = f'<Parameter name="SelectedReference"><Type><v8:Type>{reference}</v8:Type></Type></Parameter>'
        edited = edited.replace('<AdditionalColumns',direct+'<AdditionalColumns',1)
        edited = edited.replace('</Form>',f'<Parameters>{parameter}</Parameters></Form>',1)
    if edited == raw:
        raise AssertionError('The fixture form has no new attribute')
    path.write_text(edited,encoding='utf-8')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class StableManagedFormTypeTests(unittest.TestCase):
    def assert_form_stream(self, before, after, *, nested):
        from crs_tools.metadata.forms import native_form_reader

        self.assertEqual(declared_form_types(after,nested=nested),declared_form_types(before,nested=nested))
        self.assertEqual(native.val(native_form_reader.bundle(after)[2]),native.val(native_form_reader.bundle(before)[2]))

    def assert_source_bindings(self, original, *, nested):
        types = declared_form_types(original,nested=nested)
        slots = {'DirectReference','TableReference','SelectedReference'} if nested else {'attribute'}
        self.assertEqual(set(types),slots)
        type_ids = set.union(*types.values())
        self.assertEqual(len(type_ids),1)
        self.assertTrue(all(retained == type_ids for retained in types.values()))
        return next(iter(type_ids))

    def complete_form_rename(self, *, change_title, nested=False):
        from crs_tools.changes.serialization_context import external_versions
        from crs_tools.changes.type_name_projection import project_file

        model = complete.CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        records = configuration_export.inventory(model.working)[2]
        helper = fixtures.PartialStoredCompilationTests()
        helper.root = model.working/'Configuration.xml'
        helper.case = SimpleNamespace(working=model.working,basis=model.basis,
            coverage={'objects':{oid:{'definition':row} for oid,row in records.items()},'files':{}})
        old, new = 'ReferencedFormCatalogProbe', 'RenamedFormTypeCatalog'
        owner, owner_file = helper.clone('Catalog',old)
        form = next(row for row in records.values() if row['kind']=='CommonForm')
        file = form['path'].removesuffix('.xml')+'/Ext/Form.xml'
        path = model.working/file
        host = next(row for row in records.values() if row['kind']=='Catalog')
        edit_form_type(path,old,model.working/host['path'] if nested else None)
        model.prepare_and_advance(direct_cache=True)
        key = form['id']+'.0'
        original_stream = model.image[key]
        original_body = model.image[form['id']]
        original_version = external_versions(model.objects[form['id']][0][11])[key]
        type_id = self.assert_source_bindings(original_stream,nested=nested)
        old_alias, new_alias = f'CatalogRef.{old}', f'CatalogRef.{new}'
        aliases = {'cfg:'+old_alias: (new_alias,type_id)}
        mismatched = path.read_bytes().replace(b'id="300"',b'id="301"',1)
        self.assertNotEqual(path.read_bytes(),mismatched)
        _, projected = project_file(aliases,mismatched,mismatched,lambda: original_stream,managed_form=True)
        self.assertEqual(projected.count(old_alias.encode()),2 if nested else 1)
        self.assertEqual(projected.count(new_alias.encode()),1 if nested else 0)
        if nested:
            for identity in (b'DirectReference',b'TableReference',b'SelectedReference'):
                mismatch = path.read_bytes().replace(b'name="'+identity+b'"',b'name="'+identity+b'Other"',1)
                _, projected = project_file(aliases,mismatch,mismatch,lambda: original_stream,managed_form=True)
                self.assertEqual(projected.count(old_alias.encode()),1,identity)
                self.assertEqual(projected.count(new_alias.encode()),2,identity)

        root = helper.root.read_bytes()
        helper.root.write_bytes(root.replace(f'>{old}<'.encode(),f'>{new}<'.encode()))
        moved = owner_file.with_name(new+'.xml')
        moved.write_bytes(owner_file.read_bytes().replace(old.encode(),new.encode()))
        owner_file.unlink()
        submitted = set_form_title(path) if change_title else path.read_bytes()
        expected = submitted.replace(f'CatalogRef.{old}'.encode(),f'CatalogRef.{new}'.encode())

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(owner,packet)
        self.assertEqual(dto['projected_reference_files'],[file])
        self.assert_form_stream(original_stream,model.image[key],nested=nested)
        self.assertEqual(model.image[form['id']],original_body)
        version = external_versions(model.objects[form['id']][0][11])[key]
        if change_title:
            self.assertEqual(set(packet[form['id']][2]),{key})
            self.assertNotEqual(version,original_version)
        else:
            self.assertNotIn(form['id'],packet)
            self.assertEqual(model.image[key],original_stream)
            self.assertEqual(version,original_version)
        self.assertEqual(path.read_bytes(),expected)
        self.assertEqual((Path(model.basis['baseline_directory'])/file).read_bytes(),expected)
        return model,file

    def test_complete_rename_preserves_native_managed_form(self):
        self.complete_form_rename(change_title=False)

    def test_complete_rename_keeps_explicit_form_layout_edit(self):
        self.complete_form_rename(change_title=True)

    def test_complete_rename_projects_columns_and_parameters_without_a_form_edit(self):
        self.complete_form_rename(change_title=False,nested=True)

    def test_complete_rename_projects_columns_and_parameters_with_a_form_edit(self):
        self.complete_form_rename(change_title=True,nested=True)

    def partial_form_rename(self, *, change_title, nested=False):
        model = partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        form = case.ids['CommonForm']
        path = case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        file = path.relative_to(case.working).as_posix()
        old, new = 'ReferencedFormCatalogProbe', 'RenamedFormTypeCatalog'
        catalog, _ = model.model.fixture.clone('Catalog',old)
        edit_form_type(path,old,case.materialize('Catalog') if nested else None)
        model.model.advance(*model.model.prepare())
        key = form+'.0'
        before = case.image[key]
        self.assert_source_bindings(before,nested=nested)
        version = case.coverage['entries'][key]['version']
        _, moved = model.rename(catalog,new)
        addressed_files = [case.working/'Configuration.xml',moved,path,
                           *[f for f in moved.with_suffix('').rglob('*') if f.is_file()]]
        if change_title:
            submitted = set_form_title(path)
            expected = submitted.replace(f'CatalogRef.{old}'.encode(),f'CatalogRef.{new}'.encode())
            addressed = model.model.prepare_addressed(case.ids['Configuration'],addressed_files,set())
            self.assert_form_stream(before,packet_objects(addressed)[form][2][key],nested=nested)
            self.assertEqual(addressed['target_files'][file],expected)
            self.assertEqual(path.read_bytes(),submitted)

            alternate_catalog = case.coverage['objects'][case.ids['Catalog']]['definition']['name']
            explicit = submitted.replace(f'CatalogRef.{old}'.encode(),f'CatalogRef.{alternate_catalog}'.encode())
            path.write_bytes(explicit)
            changed_type = model.model.prepare_addressed(case.ids['Configuration'],addressed_files,set())
            alternate_stream = packet_objects(changed_type)[form][2][key]
            self.assertNotEqual(declared_form_types(alternate_stream,nested=nested),declared_form_types(before,nested=nested))
            self.assertNotIn('projected_reference_files',changed_type['review'])
            self.assertEqual(changed_type['target_files'][file],explicit)
            path.write_bytes(submitted)
        else:
            addressed = model.model.prepare_addressed(case.ids['Configuration'],addressed_files,set())
            self.assertNotIn(form,packet_objects(addressed))
            for name,row in case.coverage['files'].items():
                if row['owner_ids']==[form]:
                    (case.working/name).unlink(missing_ok=True)

        dto, compiled = model.model.prepare()
        packet = model.model.verify_packet(dto,compiled)
        if change_title:
            self.assert_form_stream(before,packet[form][2][key],nested=nested)
            self.assertEqual(set(compiled['projected_reference_files']),{file})
            self.assertEqual(path.read_bytes(),submitted)
        else:
            self.assertNotIn(form,packet)
        model.model.advance(dto,compiled)
        frozen = Path(case.basis['baseline_directory'])/file
        if change_title:
            self.assertEqual(path.read_bytes(),expected)
            self.assertEqual(frozen.read_bytes(),expected)
        else:
            self.assertIn(f'CatalogRef.{new}'.encode(),frozen.read_bytes())
            self.assertFalse(path.exists())
            self.assertEqual(case.image[key],before)
            self.assertEqual(case.coverage['entries'][key]['version'],version)

    def test_partial_and_addressed_rename_keep_layout_edits_and_explicit_type(self):
        self.partial_form_rename(change_title=True)

    def test_partial_rename_preserves_unmaterialized_form(self):
        self.partial_form_rename(change_title=False)

    def test_partial_and_addressed_apply_column_and_parameter_types(self):
        self.partial_form_rename(change_title=True,nested=True)

    def test_partial_and_addressed_keep_unchanged_column_and_parameter_stream(self):
        self.partial_form_rename(change_title=False,nested=True)
