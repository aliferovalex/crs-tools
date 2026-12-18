"""Verify whole functional options and their versioned dependency context."""
import base64
import copy
import json
import os
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4
from xml.etree import ElementTree as E
import zlib

import test_agent_mcp as protocol
import test_object_resources as fixtures
from test_partial_structure_preparation import add_information_register, packet_objects
from test_repository_xml_view import ReadRepository
from test_web_services import register
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


Q = '{' + xml_namespaces.MD + '}'
XR = '{' + xml_namespaces.READABLE + '}'
XSI = 'http://www.w3.org/2001/XMLSchema-instance'
XSD = 'http://www.w3.org/2001/XMLSchema'


def boolean_type(text):
    text = re.sub(r'\s*<v8:StringQualifiers>.*?</v8:StringQualifiers>', '', text, flags=re.S)
    return text.replace('xs:string', 'xs:boolean')


def boolean_attribute_xml():
    seed = Path(__file__).with_name('fixtures') / 'compiled_attribute_types.json'
    payload = json.loads(seed.read_text(encoding='utf-8'))['zlib']
    example = json.loads(zlib.decompress(base64.b64decode(payload)))['stages']['before']['owner_xml']
    source = re.search(r'<Attribute\b.*?</Attribute>', example, re.S)[0]
    source = boolean_type(source).replace('CRSAPI_TestAttribute', 'FeatureEnabled')
    return source.replace('<FillValue xsi:type="xs:boolean"/>', '<FillValue xsi:type="xs:boolean">false</FillValue>')


def add_boolean_attribute(definition):
    text = definition.read_text(encoding='utf-8-sig')
    tree, scopes = xml_namespaces.parse(text)
    source = boolean_attribute_xml()
    attribute = E.fromstring(source.replace('<Attribute ',
        f'<Attribute xmlns="{xml_namespaces.MD}" xmlns:v8="{xml_namespaces.CORE}" xmlns:xsi="{XSI}" ', 1))
    oid = str(uuid4())
    attribute.set('uuid', oid)
    attribute.set('xmlns:xs', XSD)
    tree[0].find(Q + 'ChildObjects').insert(0, attribute)
    definition.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
    return oid


def add_definition(working, kind, folder, name, properties):
    oid = str(uuid4())
    path = working / folder / (name + '.xml')
    path.parent.mkdir(exist_ok=True)
    path.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}"'
        f' xmlns:xsi="{XSI}" version="2.21"><{kind} uuid="{oid}"><Properties><Name>{name}</Name>'
        f'<Synonym/><Comment/>{properties}</Properties></{kind}></MetaDataObject>', encoding='utf-8')
    register(working / 'Configuration.xml', kind, name)
    return oid, path.relative_to(working)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class FunctionalOptionPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ObjectResourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.life = self.fixture.life

    def add_boolean_attribute(self, catalog):
        context = self.fixture.source_resource(catalog, set())
        definition = self.life.working / context.data['objects'][catalog]['definition']['path']
        oid = add_boolean_attribute(definition)
        self.life.promote_locally(self.life.prepare())
        return oid

    def add_constant(self):
        folder = Path(__file__).with_name('fixtures') / 'ibcmd_document/baseline/Constants'
        path = self.life.working / 'Constants/FunctionalFlag.xml'
        path.parent.mkdir(exist_ok=True)
        source = boolean_type((folder / 'CRSAPI_XML851Constant.xml').read_text(encoding='utf-8-sig'))
        source = source.replace('CRSAPI_XML851Constant', path.stem)
        oid = str(uuid4())
        source = re.sub('uuid="[^"]+"', f'uuid="{oid}"', source)
        source = re.sub(r'(<xr:(?:TypeId|ValueId)>)[^<]+', lambda match: match[1] + str(uuid4()), source)
        path.write_text(source, encoding='utf-8')
        register(self.life.working / 'Configuration.xml', 'Constant', path.stem)
        return oid

    def add_definition(self, kind, folder, name, properties):
        return add_definition(self.life.working, kind, folder, name, properties)

    def remove_registrations(self, pairs):
        path = self.life.root_source()
        text = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        for kind, name in pairs:
            children.remove(next(node for node in children.findall(Q + kind) if node.text == name))
        path.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')

    def scoped_properties(self, object_id, dependency, path):
        life = self.life
        server = ReadRepository(life.case.objects, life.model.image)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            with protocol.repository_socket('http', dict.fromkeys(methods, server.reply)) as (url, _):
                configuration = protocol.connection_config(Path(temporary), url)
                profile = json.loads(configuration.read_text(encoding='utf-8'))
                profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
                configuration.write_text(json.dumps(profile), encoding='utf-8')
                runner = protocol.mcp.CLIRunner(configuration, temporary)
                result = runner(dict(schema=1, action='objects.read', profile='lab',
                    params=dict(object_id=object_id, format='xml', scoped=True)))
        self.assertTrue(result['ok'], result)
        representation = result['result']['representation']
        self.assertEqual(representation['status'], 'available', representation)
        declaration, = representation['files']
        self.assertEqual(declaration['path'], path)
        self.assertIn(dependency, {oid for _, oid, _ in server.snapshots})
        self.assertEqual({version for version, _, _ in server.snapshots}, {server.version})
        self.assertFalse(any(names for _, _, names in server.snapshots))
        return E.fromstring(declaration['text'])[0].find(Q + 'Properties')

    def test_constant_and_catalog_options_keep_links_and_parameter(self):
        life = self.life
        catalog = life.oid
        catalog_ref = 'Catalog.' + native.val(life.case.objects[catalog][0][9])
        document, row = next((oid, rows[0]) for oid, rows in life.case.objects.items()
                             if native.val(rows[0][2]) == metadata_identifiers.class_id('Document'))
        document_ref = 'Document.' + native.val(row[9])
        field = self.add_boolean_attribute(catalog)
        location = catalog_ref + '.Attribute.FeatureEnabled'
        source_catalog = life.model.image[catalog]
        life.root_source()
        root = life.oid
        constant = self.add_constant()
        content = f'<Content><xr:Object>{document_ref}</xr:Object></Content>'
        fixed, fixed_path = self.add_definition('FunctionalOption', 'FunctionalOptions', 'SystemFlag',
            '<Location>Constant.FunctionalFlag</Location><PrivilegedGetMode>false</PrivilegedGetMode>' + content)
        selected, selected_path = self.add_definition('FunctionalOption', 'FunctionalOptions', 'CatalogFlag',
            f'<Location>{location}</Location><PrivilegedGetMode>true</PrivilegedGetMode>' + content)
        parameter, parameter_path = self.add_definition('FunctionalOptionsParameter', 'FunctionalOptionsParameters',
            'CatalogFlagKey', f'<Use><xr:Item xsi:type="xr:MDObjectRef">{catalog_ref}</xr:Item></Use>')
        paths = (fixed_path, selected_path, parameter_path)
        submitted = {path: (life.working / path).read_bytes() for path in paths}
        created = life.prepare()
        sent = packet_objects(created)
        self.assertEqual(set(sent), {root, constant, fixed, selected, parameter})
        for owner, definitions, references in ((fixed, {constant, document}, {constant, document}),
                (selected, {catalog, document}, {field, document}), (parameter, {catalog}, {catalog})):
            self.assertTrue(definitions <= native.metadata_relations(sent[owner][0][0][14]).keys())
            for identity in references:
                self.assertIn(identity.encode(), sent[owner][1])
        life.promote_locally(created)
        properties = self.scoped_properties(selected, catalog, selected_path.as_posix())
        self.assertEqual(properties.findtext(Q + 'Location'), location)
        self.assertEqual([row.text for row in properties.findall(Q + 'Content/' + XR + 'Object')], [document_ref])

        self.fixture.select(fixed)
        edits = {fixed_path: submitted[fixed_path].replace(b'<PrivilegedGetMode>false', b'<PrivilegedGetMode>true'),
                 selected_path: submitted[selected_path].replace(content.encode(), content.replace(document_ref, catalog_ref).encode()),
                 parameter_path: submitted[parameter_path].replace(b'<Comment/>', b'<Comment>Addressed key</Comment>')}
        for path, data in edits.items():
            path = life.working / path
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        edited = packet_objects(update := life.prepare())
        self.assertEqual(set(edited), {fixed, selected, parameter})
        self.assertIn(field.encode(), edited[selected][1])
        self.assertIn(catalog.encode(), edited[selected][1])
        self.assertNotIn(document.encode(), edited[selected][1])
        self.assertIn(catalog.encode(), edited[parameter][1])
        life.promote_locally(update)

        self.remove_registrations([('Constant', 'FunctionalFlag')])
        with self.assertRaisesRegex(ValueError, 'graph references deleted metadata'):
            life.prepare()
        self.remove_registrations([('FunctionalOption', 'SystemFlag'), ('FunctionalOption', 'CatalogFlag'),
                                   ('FunctionalOptionsParameter', 'CatalogFlagKey')])
        deleted = life.prepare()
        self.assertEqual(set(deleted['removed_ids']), {fixed, selected, parameter})
        self.assertEqual(set(packet_objects(deleted)), {root})
        life.promote_locally(deleted)
        self.assertEqual(life.model.image[catalog], source_catalog)
        self.assertIn(constant, life.model.image)

    def test_scoped_xml_resolves_register_storage_and_parameter_dimension(self):
        life = self.life
        configuration = life.root_source()
        root = life.oid
        register_id, name, path = add_information_register(configuration)
        text = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        children = tree[0].find(Q + 'ChildObjects')
        attribute = children.find(Q + 'Attribute')
        # The source field is boolean and already has the common register properties.
        dimension = copy.deepcopy(attribute)
        dimension.tag = Q + 'Dimension'
        resource = copy.deepcopy(attribute)
        resource.tag = Q + 'Resource'
        resource.set('uuid', str(uuid4()))
        children[:] = [resource, dimension]
        for field in children:
            field.set('xmlns:xs', XSD)
        dimension_properties = dimension.find(Q + 'Properties')
        dimension_properties.find(Q + 'Name').text = 'Scope'
        position = list(dimension_properties).index(dimension_properties.find(Q + 'Indexing'))
        for offset, prop in enumerate(('Master', 'MainFilter', 'DenyIncompleteValues')):
            node = E.Element(Q + prop)
            node.text = 'false'
            dimension_properties.insert(position + offset, node)
        E.SubElement(dimension_properties, Q + 'TypeReductionMode').text = 'TransformValues'
        resource_properties = resource.find(Q + 'Properties')
        resource_properties.find(Q + 'Name').text = 'Enabled'
        kind = resource_properties.find(Q + 'Type')
        kind[0].text = 'xs:boolean'
        kind[1:] = []
        path.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        storage = 'InformationRegister.' + name + '.Resource.Enabled'
        reference = 'InformationRegister.' + name + '.Dimension.Scope'
        option, option_path = self.add_definition('FunctionalOption', 'FunctionalOptions', 'RegisterFlag',
            f'<Location>{storage}</Location><PrivilegedGetMode>false</PrivilegedGetMode><Content/>')
        parameter, parameter_path = self.add_definition('FunctionalOptionsParameter', 'FunctionalOptionsParameters', 'RegisterKey',
            f'<Use><xr:Item xsi:type="xr:MDObjectRef">{reference}</xr:Item></Use>')
        sent = packet_objects(created := life.prepare())
        self.assertEqual(set(sent), {root, register_id, option, parameter})
        for owner, field in ((option, resource), (parameter, dimension)):
            self.assertIn(register_id, native.metadata_relations(sent[owner][0][0][14]))
            self.assertIn(field.get('uuid').encode(), sent[owner][1])
        declarations = {relative: (life.working/relative).read_bytes() for relative in (option_path, parameter_path)}
        life.promote_locally(created)

        properties = self.scoped_properties(option, register_id, option_path.as_posix())
        self.assertEqual(properties.findtext(Q + 'Location'), storage)
        properties = self.scoped_properties(parameter, register_id, parameter_path.as_posix())
        self.assertEqual(properties.findtext(Q + 'Use/' + XR + 'Item'), reference)

        selected = self.fixture.source_resource(register_id, set())
        definition_path = life.working/selected.data['objects'][register_id]['definition']['path']
        prior = definition_path.read_bytes()
        self.assertIn(b'>Enabled<', prior)
        self.assertIn(b'>Scope<', prior)
        definition_path.write_bytes(prior.replace(b'>Enabled<', b'>PublishedEnabled<').replace(b'>Scope<', b'>PublishedScope<'))
        for relative, raw in declarations.items():
            path_to_option = life.working/relative
            path_to_option.parent.mkdir(exist_ok=True)
            path_to_option.write_bytes(raw.replace(b'<Comment/>', b'<Comment>Keep reference after rename</Comment>'))
        prepared = life.prepare()
        sent = packet_objects(prepared)
        self.assertIn(resource.get('uuid').encode(), sent[option][1])
        self.assertIn(dimension.get('uuid').encode(), sent[parameter][1])
        self.assertIn(b'.Resource.PublishedEnabled<', prepared['target_files'][option_path.as_posix()])
        self.assertIn(b'.Dimension.PublishedScope<', prepared['target_files'][parameter_path.as_posix()])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class FunctionalOptionRenameTests(unittest.TestCase):
    former = 'FlagPathCatalog'
    current = 'RenamedFlagPathCatalog'

    def seed(self, working, clone):
        catalog, declaration = clone('Catalog', self.former)
        field = add_boolean_attribute(declaration)
        reference = 'Catalog.' + self.former
        location = reference + '.Attribute.FeatureEnabled'
        option, option_path = add_definition(working, 'FunctionalOption', 'FunctionalOptions', 'RenameFlag',
            f'<Location>{location}</Location><PrivilegedGetMode>true</PrivilegedGetMode>'
            f'<Content><xr:Object>{reference}</xr:Object><xr:Object>{location}</xr:Object></Content>')
        parameter, parameter_path = add_definition(working, 'FunctionalOptionsParameter', 'FunctionalOptionsParameters',
            'RenameFlagKey', f'<Use><xr:Item xsi:type="xr:MDObjectRef">{reference}</xr:Item></Use>')
        return catalog, field, declaration, [
            (option, option_path.as_posix(), 'FunctionalOption'),
            (parameter, parameter_path.as_posix(), 'FunctionalOptionsParameter'),
        ]

    def bindings(self, option_rows, image):
        from crs_tools.changes import declaration_name_projection as projection
        return {oid: projection.source_slots(image[oid], oid, kind) for oid, _, kind in option_rows}

    def assert_references(self, bindings, option_rows, catalog, field):
        from crs_tools.changes import declaration_name_projection as projection
        option, parameter = (row[0] for row in option_rows)
        self.assertEqual(bindings[option], {projection.LOCATION: {field}, projection.CONTENT: {catalog, field}})
        self.assertEqual(bindings[parameter], {projection.USE: {catalog}})

    def edit_option_comments(self, working, option_rows):
        comment = b'<Comment>Local edit for Catalog.FlagPathCatalog</Comment>'
        for _, name, _ in option_rows:
            path = working/name
            raw = path.read_bytes()
            self.assertIn(b'<Comment/>', raw)
            path.write_bytes(raw.replace(b'<Comment/>', comment, 1))

    def assert_xml(self, raw, kind, edited):
        reference = 'Catalog.' + self.current
        location = reference + '.Attribute.RenamedFeatureEnabled'
        properties = E.fromstring(raw)[0].find(Q+'Properties')
        if kind == 'FunctionalOption':
            self.assertEqual(properties.findtext(Q+'Location'), location)
            self.assertEqual({row.text for row in properties.findall(Q+'Content/'+XR+'Object')}, {reference, location})
        else:
            self.assertEqual(properties.findtext(Q+'Use/'+XR+'Item'), reference)
        if edited:
            self.assertEqual(properties.findtext(Q+'Comment'), 'Local edit for Catalog.FlagPathCatalog')

    def complete_rename(self, *, change_comment):
        from crs_tools.exports import configuration_export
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
        catalog, field, declaration, rows = self.seed(model.working, helper.clone)
        model.prepare_and_advance(direct_cache=True)
        old_image = {oid: model.image[oid] for oid, _, _ in rows}
        bindings = self.bindings(rows, old_image)
        self.assert_references(bindings, rows, catalog, field)
        helper.root.write_bytes(helper.root.read_bytes().replace(f'>{self.former}<'.encode(), f'>{self.current}<'.encode()))
        moved = declaration.with_name(self.current+'.xml')
        moved.write_bytes(declaration.read_bytes().replace(self.former.encode(), self.current.encode())
                          .replace(b'>FeatureEnabled<', b'>RenamedFeatureEnabled<'))
        declaration.unlink()
        if change_comment:
            self.edit_option_comments(model.working, rows)

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(catalog, packet)
        self.assertEqual(set(dto['projected_reference_files']), {name for _, name, _ in rows})
        self.assertEqual(self.bindings(rows, model.image), bindings)
        for oid, name, kind in rows:
            self.assertEqual(oid in packet, change_comment)
            if not change_comment:
                self.assertEqual(model.image[oid], old_image[oid])
            self.assert_xml((model.working/name).read_bytes(), kind, change_comment)
            self.assert_xml((Path(model.basis['baseline_directory'])/name).read_bytes(), kind, change_comment)
        return model, rows

    def test_complete_preparation_keeps_unchanged_options(self):
        self.complete_rename(change_comment=False)

    def test_complete_preparation_projects_whole_edited_options(self):
        self.complete_rename(change_comment=True)

    def test_partial_and_addressed_project_edited_options(self):
        from test_partial_rename import PartialRenameTests

        model = PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case = model.case
        catalog, field, _, rows = self.seed(case.working, model.model.fixture.clone)
        model.model.advance(*model.model.prepare())
        bindings = self.bindings(rows, case.image)
        self.assert_references(bindings, rows, catalog, field)
        model.materialize([oid for oid, _, _ in rows])
        _, moved = model.rename(catalog, self.current)
        moved.write_bytes(moved.read_bytes().replace(b'>FeatureEnabled<', b'>RenamedFeatureEnabled<'))
        self.edit_option_comments(case.working, rows)
        option_files = [case.working/name for _, name, _ in rows]
        selected = [case.working/'Configuration.xml', moved, *option_files,
                    *[path for path in moved.with_suffix('').rglob('*') if path.is_file()]]
        originals = {path: path.read_bytes() for path in option_files}

        addressed = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        sent = packet_objects(addressed)
        self.assertEqual(self.bindings(rows, {oid: sent[oid][1] for oid, _, _ in rows}), bindings)
        for _, name, kind in rows:
            self.assert_xml(addressed['target_files'][name], kind, True)
        self.assertEqual({path: path.read_bytes() for path in option_files}, originals)

        alternate = case.coverage['objects'][case.ids['Catalog']]['definition']['name']
        parameter = option_files[1]
        parameter.write_bytes(originals[parameter].replace(f'>Catalog.{self.former}<'.encode(),f'>Catalog.{alternate}<'.encode()))
        explicit = model.model.prepare_addressed(case.ids['Configuration'], selected, set())
        self.assertIn(f'>Catalog.{alternate}<'.encode(), explicit['target_files'][rows[1][1]])
        parameter.write_bytes(originals[parameter])

        dto, compiled = model.model.prepare()
        sent = model.model.verify_packet(dto, compiled)
        self.assertEqual(self.bindings(rows, {oid: sent[oid][1] for oid, _, _ in rows}), bindings)
        self.assertEqual(set(compiled['projected_reference_files']), {name for _, name, _ in rows})
        model.model.advance(dto, compiled)
        for _, name, kind in rows:
            self.assert_xml((case.working/name).read_bytes(), kind, True)
            self.assert_xml((Path(case.basis['baseline_directory'])/name).read_bytes(), kind, True)
