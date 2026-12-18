"""Verify whole journals and sequences against a retained document field."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

import test_object_resources as fixtures
from test_partial_structure_preparation import packet_objects
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces
from crs_tools.formats.xml_type_text import CONFIG_NAMESPACE


Q = '{' + xml_namespaces.MD + '}'
CORE = xml_namespaces.CORE
XSI = 'http://www.w3.org/2001/XMLSchema-instance'
XSD = 'http://www.w3.org/2001/XMLSchema'
STRING_TYPE = ('<Type><v8:Type>xs:string</v8:Type><v8:StringQualifiers><v8:Length>120</v8:Length>'
               '<v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers></Type>')
COLLECTIONS = {
    'DocumentJournal': ('Column', ('Selection', 'List', 'Manager'),
        '<DefaultForm/><AuxiliaryForm/><UseStandardCommands>true</UseStandardCommands>'
        '<RegisteredDocuments>{document}</RegisteredDocuments><IncludeHelpInContents>false</IncludeHelpInContents>'
        '<ListPresentation/><ExtendedListPresentation/><Explanation/>',
        '<Indexing>DontIndex</Indexing><References>{field}</References>', 'References'),
    'Sequence': ('Dimension', ('Record', 'Manager', 'RecordSet'),
        '<MoveBoundaryOnPosting>Move</MoveBoundaryOnPosting><Documents>{document}</Documents>'
        '<RegisterRecords/><DataLockControlMode>Managed</DataLockControlMode>',
        '{type}<DocumentMap>{field}</DocumentMap><RegisterRecordsMap/>', 'DocumentMap'),
}
SEQUENCE_MODULE = 'Ext/RecordSetModule.bsl'


def reference(name):
    return f'<xr:Item xsi:type="xr:MDObjectRef">{name}</xr:Item>'


def generated_types(kind, name, categories):
    return '<InternalInfo>' + ''.join(
        f'<xr:GeneratedType name="{kind}{category}.{name}" category="{category}">'
        f'<xr:TypeId>{uuid4()}</xr:TypeId><xr:ValueId>{uuid4()}</xr:ValueId></xr:GeneratedType>'
        for category in categories) + '</InternalInfo>'


def add_document_attribute(definition, name='AddressedCode', *, type_xml=STRING_TYPE):
    source = definition.read_text(encoding='utf-8-sig')
    tree, scopes = xml_namespaces.parse(source)
    children = tree[0].find(Q + 'ChildObjects')
    field = str(uuid4())
    fill_value = '<FillValue xsi:type="xs:string"/>' if type_xml == STRING_TYPE else '<FillValue xsi:nil="true"/>'
    attribute = E.fromstring(f'<Attribute xmlns="{xml_namespaces.MD}" xmlns:v8="{CORE}" xmlns:xsi="{XSI}" uuid="{field}">'
        f'<Properties><Name>{name}</Name><Synonym/><Comment/>{type_xml}'
        '<PasswordMode>false</PasswordMode><Format/><EditFormat/><ToolTip/><MarkNegatives>false</MarkNegatives>'
        '<Mask/><MultiLine>false</MultiLine><ExtendedEdit>false</ExtendedEdit><MinValue xsi:nil="true"/>'
        f'<MaxValue xsi:nil="true"/><FillFromFillingValue>false</FillFromFillingValue>{fill_value}'
        '<FillChecking>DontCheck</FillChecking><ChoiceFoldersAndItems>Items</ChoiceFoldersAndItems>'
        '<ChoiceParameterLinks/><ChoiceParameters/><QuickChoice>Auto</QuickChoice><CreateOnInput>Auto</CreateOnInput>'
        '<ChoiceForm/><LinkByType/><ChoiceHistoryOnInput>Auto</ChoiceHistoryOnInput><Indexing>DontIndex</Indexing>'
        '<FullTextSearch>Use</FullTextSearch><DataHistory>Use</DataHistory></Properties></Attribute>')
    attribute.set('xmlns:xs', XSD)
    if type_xml != STRING_TYPE:
        attribute.set('xmlns:cfg', CONFIG_NAMESPACE)
    children.insert(0, attribute)
    definition.write_text(xml_namespaces.render(tree, source, scopes), encoding='utf-8')
    return field


def write_collection(definition, owner, kind, child_kind, categories, properties, child_properties, *, module_path=None):
    child = str(uuid4())
    info = generated_types(kind, definition.stem, categories)
    definition.parent.mkdir(parents=True, exist_ok=True)
    definition.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
        f' xmlns:xsi="{XSI}" xmlns:v8="{CORE}" xmlns:xs="{XSD}" xmlns:cfg="{CONFIG_NAMESPACE}" version="2.21">'
        f'<{kind} uuid="{owner}">{info}'
        f'<Properties><Name>{definition.stem}</Name><Synonym/><Comment/>{properties}</Properties>'
        f'<ChildObjects><{child_kind} uuid="{child}"><Properties><Name>Key</Name><Synonym/><Comment/>{child_properties}</Properties>'
        f'</{child_kind}></ChildObjects></{kind}></MetaDataObject>', encoding='utf-8')
    if module_path:
        module = definition.with_suffix('') / module_path
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(
            b'// Test fixture for a sequence\n'
            b'Procedure ReadKey() Export\nEndProcedure\n')
    return child


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DocumentCollectionPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def add_document_field(self):
        life = self.life
        document, metadata = next((oid, rows[0]) for oid, rows in life.case.objects.items()
                                  if native.val(rows[0][2]) == metadata_identifiers.class_id('Document'))
        context = self.fixture.source_resource(document, set())
        definition = life.working / context.data['objects'][document]['definition']['path']
        field = add_document_attribute(definition)
        life.promote_locally(life.prepare())
        document_ref = 'Document.' + native.val(metadata[9])
        return document, field, document_ref, document_ref + '.Attribute.AddressedCode'

    def check_lifecycle(self, kind, child_kind, categories, properties, child_properties, field_property, old, new,
                        *, module_path=None):
        life = self.life
        document, field, document_ref, field_ref = self.add_document_field()
        document_body = life.model.image[document]
        name = kind + 'Proof'
        owner, definition = self.fixture.add_object(kind, name, [])
        root = life.oid
        properties = properties.format(document=reference(document_ref))
        child_properties = child_properties.format(field=reference(field_ref), type=STRING_TYPE)
        child = write_collection(definition, owner, kind, child_kind, categories, properties, child_properties,
                                 module_path=module_path)

        created = life.prepare()
        self.assertEqual(created['new_ids'], [owner])
        sent = packet_objects(created)
        self.assertEqual(set(sent), {root, owner})
        self.assertEqual(set(sent[owner][2]), {owner + '.0'} if module_path else set())
        self.assert_inlined_reference(sent[owner], document, field, child)
        life.promote_locally(created)

        context = self.fixture.source_resource(owner, set())
        definition = life.working / context.data['objects'][owner]['definition']['path']
        source = definition.read_text(encoding='utf-8-sig')
        updated = source.replace(f'>{old}<', f'>{new}<')
        self.assertNotEqual(updated, source)
        definition.write_text(updated, encoding='utf-8')
        edited = life.prepare()
        sent = packet_objects(edited)
        self.assertEqual(set(sent), {owner})
        self.assertFalse(sent[owner][2])
        self.assert_inlined_reference(sent[owner], document, field, child)
        life.promote_locally(edited)

        context = self.fixture.source_resource(owner, set())
        raw = (context.frozen / context.data['objects'][owner]['definition']['path']).read_bytes()
        xml = E.fromstring(raw)
        self.assertEqual(xml.findtext('.//' + Q + field_property + '/{'+xml_namespaces.READABLE+'}Item'), field_ref)
        self.assertIn(f'>{new}<'.encode(), raw)
        if module_path:
            context = self.fixture.source_resource(owner, {owner + '.0'})
            module = context.frozen / context.data['objects'][owner]['definition']['path'].removesuffix('.xml') / module_path
            self.assertIn(b'Procedure ReadKey() Export', module.read_bytes())

        configuration = life.root_source()
        raw = configuration.read_text(encoding='utf-8-sig')
        xml, scopes = xml_namespaces.parse(raw)
        children = xml[0].find(Q + 'ChildObjects')
        children.remove(next(node for node in children.findall(Q + kind) if node.text == name))
        configuration.write_text(xml_namespaces.render(xml, raw, scopes), encoding='utf-8')
        deleted = life.prepare()
        self.assertEqual(deleted['removed_ids'], [owner])
        self.assertEqual(set(packet_objects(deleted)), {root})
        life.promote_locally(deleted)
        self.assertEqual(life.model.image[document], document_body)

    def assert_inlined_reference(self, record, document, field, child):
        rows, body, _ = record
        self.assertIn(document, native.metadata_relations(rows[0][14]))
        for oid in (document, field, child):
            self.assertIn(oid.encode(), body)

    def test_journal_column_preserves_reference_to_document_attribute(self):
        self.check_lifecycle('DocumentJournal', *COLLECTIONS['DocumentJournal'], 'DontIndex', 'Index')

    def test_sequence_dimension_preserves_document_mapping_and_module(self):
        self.check_lifecycle('Sequence', *COLLECTIONS['Sequence'], 'Move', 'DontMove', module_path=SEQUENCE_MODULE)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DocumentCollectionRenameTests(unittest.TestCase):
    former = 'CollectionDocumentProbe'
    current = 'RenamedCollectionDocumentProbe'
    current_field = 'RenamedAddressedCode'

    def seed(self, working, clone, *, typed=False):
        from test_web_services import register

        document, declaration = clone('Document', self.former)
        type_xml = f'<Type><v8:Type>cfg:DocumentRef.{self.former}</v8:Type></Type>' if typed else STRING_TYPE
        field = add_document_attribute(declaration, type_xml=type_xml)
        alternate = add_document_attribute(declaration, 'AlternateCode', type_xml=type_xml)
        ref = 'Document.'+self.former
        rows = []
        for kind, (child_kind, categories, properties, child_properties, field_property) in COLLECTIONS.items():
            path = working/(kind+'s')/(kind+'RenameProbe.xml')
            owner = str(uuid4())
            child = write_collection(path, owner, kind, child_kind, categories,
                properties.format(document=reference(ref)),
                child_properties.format(field=reference(ref+'.Attribute.AddressedCode'), type=type_xml),
                module_path=SEQUENCE_MODULE if kind == 'Sequence' else None)
            register(working/'Configuration.xml', kind, path.stem)
            rows.append((owner, path.relative_to(working).as_posix(), kind, child, field_property))
        return document, field, alternate, declaration, rows

    def assert_references(self, image, rows, document, field):
        from crs_tools.changes import declaration_name_projection

        for oid, _, kind, child, field_property in rows:
            slots = declaration_name_projection.source_slots(image[oid], oid, kind)
            source_list = 'RegisteredDocuments' if kind == 'DocumentJournal' else 'Documents'
            self.assertEqual(slots[Q+'Properties/'+Q+source_list+'/{'+xml_namespaces.READABLE+'}Item'], {document})
            field_list, = [items for name, items in slots.items() if child in name and field_property in name]
            self.assertEqual(field_list, {field})

    def edit_comments(self, working, rows):
        for _, name, _, _, _ in rows:
            file = working/name
            raw = file.read_bytes()
            self.assertIn(b'<Comment/>', raw)
            file.write_bytes(raw.replace(b'<Comment/>', b'<Comment>Local collection edit</Comment>', 1))

    def assert_xml(self, raw, row, edited, *, typed=False):
        _, _, kind, child, field_property = row
        obj = E.fromstring(raw)[0]
        item = '/{'+xml_namespaces.READABLE+'}Item'
        reference = 'Document.'+self.current
        parent_property = 'RegisteredDocuments' if kind == 'DocumentJournal' else 'Documents'
        self.assertEqual(obj.findtext(Q+'Properties/'+Q+parent_property+item), reference)
        child_node, = obj.find(Q+'ChildObjects')
        self.assertEqual(child_node.get('uuid'), child)
        self.assertEqual(child_node.findtext(Q+'Properties/'+Q+field_property+item),
                         reference+'.Attribute.'+self.current_field)
        if typed and kind == 'Sequence':
            self.assertEqual(child_node.findtext(Q+'Properties/'+Q+'Type/{'+CORE+'}Type'),
                             'cfg:DocumentRef.'+self.current)
        if edited:
            self.assertEqual(obj.findtext(Q+'Properties/'+Q+'Comment'), 'Local collection edit')

    def complete_rename(self, *, change_comment, typed=False):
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
        document, field, _, declaration, rows = self.seed(model.working, helper.clone, typed=typed)
        model.prepare_and_advance(direct_cache=True)
        self.assert_references(model.image, rows, document, field)
        old_image = {oid: model.image[oid] for oid, _, _, _, _ in rows}
        sequence = rows[1][0]
        stream = sequence+'.0'
        version = external_versions(model.objects[sequence][0][11])[stream]
        helper.root.write_bytes(helper.root.read_bytes().replace(f'>{self.former}<'.encode(), f'>{self.current}<'.encode()))
        moved = declaration.with_name(self.current+'.xml')
        moved.write_bytes(declaration.read_bytes().replace(self.former.encode(), self.current.encode())
                          .replace(b'>AddressedCode<', b'>RenamedAddressedCode<'))
        declaration.unlink()
        if change_comment:
            self.edit_comments(model.working, rows)

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(document, packet)
        self.assertEqual(set(dto['projected_reference_files']), {row[1] for row in rows})
        self.assert_references(model.image, rows, document, field)
        self.assertEqual(external_versions(model.objects[sequence][0][11])[stream], version)
        for row in rows:
            oid, name, _, _, _ = row
            self.assertEqual(oid in packet, change_comment)
            if change_comment:
                self.assertFalse(packet[oid][2])
            else:
                self.assertEqual(model.image[oid], old_image[oid])
            self.assert_xml((model.working/name).read_bytes(), row, change_comment, typed=typed)
            self.assert_xml((Path(model.basis['baseline_directory'])/name).read_bytes(), row, change_comment, typed=typed)
        return model, rows

    def test_complete_reuses_native_bodies_for_rename_only(self):
        self.complete_rename(change_comment=False)

    def test_complete_projects_edited_collection_declarations(self):
        self.complete_rename(change_comment=True, typed=True)

    def test_partial_and_addressed_project_edited_collection_declarations(self):
        from test_partial_rename import PartialRenameTests

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        document, field, _, _, rows = self.seed(case.working, model.model.fixture.clone, typed=True)
        model.model.advance(*model.model.prepare())
        self.assert_references(case.image, rows, document, field)
        model.materialize([row[0] for row in rows])
        _, moved = model.rename(document, self.current)
        moved.write_bytes(moved.read_bytes().replace(b'>AddressedCode<', b'>RenamedAddressedCode<'))
        self.edit_comments(case.working, rows)
        paths = [case.working/row[1] for row in rows]
        selected = [case.working/'Configuration.xml', moved, *paths,
                    *[path for path in moved.with_suffix('').rglob('*') if path.is_file()]]
        originals = {path: path.read_bytes() for path in paths}
        addressed = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        sent = packet_objects(addressed)
        self.assert_references({row[0]: sent[row[0]][1] for row in rows}, rows, document, field)
        for row in rows:
            self.assertFalse(sent[row[0]][2])
            self.assert_xml(addressed['target_files'][row[1]], row, True, typed=True)
        self.assertEqual({path: path.read_bytes() for path in paths}, originals)

        sequence = paths[1]
        alternate_ref = f'Document.{self.current}.Attribute.AlternateCode'.encode()
        sequence.write_bytes(originals[sequence].replace(f'Document.{self.former}.Attribute.AddressedCode'.encode(), alternate_ref))
        explicit = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        self.assertIn(alternate_ref, explicit['target_files'][rows[1][1]])
        sequence.write_bytes(originals[sequence])

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assert_references({row[0]: sent[row[0]][1] for row in rows}, rows, document, field)
        self.assertEqual(set(compiled['projected_reference_files']), {row[1] for row in rows})
        model.model.advance(dto, compiled)
        for row in rows:
            self.assert_xml((case.working/row[1]).read_bytes(), row, True, typed=True)
