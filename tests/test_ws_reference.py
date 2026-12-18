"""Verify WSDL definition ownership and addressed WSReference changes."""
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from uuid import uuid4

import test_configuration_commit as complete_fixtures
import test_object_resources as fixtures
import test_partial_rename
import test_partial_resources as partial_fixtures
from test_common_commands import remove_registrations
from test_partial_structure_preparation import packet_objects
from test_settings_storage import set_property
from test_web_services import register
from crs_tools.exports import export_coverage
from crs_tools.changes import object_resources
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


NAME = 'AddressedWebReference'
RENAMED = 'RenamedWebReference'
DECLARATION = f'WSReferences/{NAME}.xml'
EXT = f'WSReferences/{NAME}/Ext'
WSDL = EXT + '/WSDefinition.xml'
OLD_IMPORT = EXT + '/1.xsd'
NEW_IMPORT = EXT + '/2.xsd'
WSDL_XML = b'''<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:xsd="http://www.w3.org/2001/XMLSchema"
    xmlns:tns="urn:crs:ws-reference" targetNamespace="urn:crs:ws-reference">
  <types><xsd:schema targetNamespace="urn:crs:ws-reference" xmlns:target="urn:crs:ws-reference">
    <xsd:import namespace="urn:crs:imports" schemaLocation="1.xsd"/>
    <xsd:simpleType name="Code"><xsd:restriction base="xsd:string"/></xsd:simpleType>
    <xsd:element name="Message" type="target:Code"/>
  </xsd:schema></types>
</definitions>
'''
IMPORT_XML = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:crs:imports"/>'


def write(directory, path, raw):
    file = directory / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(raw)
    return file


def write_reference(directory, name=NAME, *, imported=IMPORT_XML, schema='1.xsd'):
    oid, type_id, value_id = (str(uuid4()) for _ in range(3))
    declaration = (
        f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}" version="2.21">'
        f'<WSReference uuid="{oid}"><InternalInfo><xr:GeneratedType name="WSReferenceManager.{name}" category="Manager">'
        f'<xr:TypeId>{type_id}</xr:TypeId><xr:ValueId>{value_id}</xr:ValueId></xr:GeneratedType></InternalInfo>'
        f'<Properties><Name>{name}</Name><Synonym/><Comment/><LocationURL>https://example.invalid/reference.wsdl</LocationURL>'
        '</Properties></WSReference></MetaDataObject>').encode()
    register(directory / 'Configuration.xml', 'WSReference', name)
    write(directory, DECLARATION.replace(NAME, name), declaration)
    write(directory, WSDL.replace(NAME, name), WSDL_XML.replace(b'1.xsd', schema.encode()))
    write(directory, EXT.replace(NAME, name)+'/'+schema, imported)
    return oid


class WSDefinitionComparisonTests(unittest.TestCase):
    def test_move_compares_wsdl_by_value_but_xml_import_by_bytes(self):
        from crs_tools.build.partial_structure_compilation import edited_targets

        schema = EXT + '/schema.xml'
        originals = {WSDL: WSDL_XML, schema: IMPORT_XML}
        rows = {path: dict(bytes=len(data), sha256=sha256(data).hexdigest())
                for path, data in originals.items()}
        origins = {path.replace(NAME, RENAMED): path for path in originals}
        expected = {path: originals[old] + b'\n' for path, old in origins.items()}
        with TemporaryDirectory() as work:
            frozen = Path(work)
            for path, data in originals.items():
                write(frozen, path, data)
            self.assertEqual(edited_targets(rows, frozen, expected, origins, {}), {schema.replace(NAME, RENAMED)})
            expected[WSDL.replace(NAME, RENAMED)] = WSDL_XML.replace(b'target:Code', b'target:Other')
            self.assertEqual(edited_targets(rows, frozen, expected, origins, {}), set(expected))
            write(frozen, WSDL, WSDL_XML.replace(b'1.xsd', b'2.xsd'))
            with self.assertRaisesRegex(ValueError, 'Frozen source file was modified'):
                edited_targets(rows, frozen, expected, origins, {})

    def test_only_equivalent_schema_qnames_are_accepted(self):
        altered_prefix = WSDL_XML.replace(b'target:Code', b'tns:Code')
        self.assertTrue(xml_compare.file_equal(WSDL, WSDL_XML, altered_prefix))
        self.assertFalse(xml_compare.file_equal(WSDL, WSDL_XML, altered_prefix.replace(b'urn:crs:ws-reference" targetNamespace',
                                                                                     b'urn:crs:other" targetNamespace')))
        self.assertFalse(xml_compare.file_equal(OLD_IMPORT, IMPORT_XML, IMPORT_XML + b'\n'))

    def test_import_ownership_can_be_recovered_from_primary_output(self):
        outputs = {'entry.0': [WSDL]}
        siblings = [WSDL, OLD_IMPORT, EXT + '/nested/other.xsd', DECLARATION]
        self.assertEqual(export_coverage.companion_outputs(outputs, siblings, lambda _: WSDL_XML),
                         {'entry.0': [WSDL, OLD_IMPORT]})
        outputs['competing.0'] = [OLD_IMPORT]
        with self.assertRaisesRegex(ValueError, 'competing native owners'):
            export_coverage.companion_outputs(outputs, siblings, lambda _: WSDL_XML)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class WSReferencePreparationTests(unittest.TestCase):
    def swapped_partial(self, *, second_schema='1.xsd'):
        fixture = partial_fixtures.PartialResourceFamilyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        first = write_reference(life.working)
        second = write_reference(life.working, RENAMED, imported=IMPORT_XML + b'\n', schema=second_schema)
        life.promote_locally(life.prepare())
        fixture.initialize(first)
        helper = test_partial_rename.PartialRenameTests()
        helper.case = SimpleNamespace(cache=fixture.cache, basis=fixture.basis,
                                      coverage=fixture.coverage, working=fixture.working)
        helper.materialize([fixture.state['root_id'], second])
        helper.swap_names(first, second)
        frozen = Path(fixture.basis['baseline_directory'])
        for old, new in ((NAME, RENAMED), (RENAMED, NAME)):
            write(fixture.working, WSDL.replace(NAME, new), (frozen / WSDL.replace(NAME, old)).read_bytes())
        return fixture, first, second, frozen

    def test_swapped_owners_prepare_with_only_the_planned_streams(self):
        from crs_tools.repository import metadata_context
        from crs_tools.workspace import repository_baseline
        from test_repository_cache import snapshot

        fixture, first, second, frozen = self.swapped_partial()
        life = fixture.life
        target = OLD_IMPORT.replace(NAME, RENAMED)
        # Both primaries stay exact. Only the first owner adopts the former
        # destination's bytes, so comparing by destination hides its edit.
        write(fixture.working, target, (frozen / target).read_bytes())
        plan = repository_baseline.run(dict(mode='plan_partial', cache_directory=str(fixture.cache.directory),
                                            baseline_id=fixture.basis['baseline_id']))
        self.assertEqual(plan['external_snapshot_ids'], [first])
        self.assertIn(target, plan['changed_files'])
        self.assertIn(dict(name=first+'.0', owner_id=first, path=target, option='bootstrap-resource'),
                      plan['routed_records'])
        saved = fixture.snapshots[first]
        for oid, docs in metadata_context.context_objects(fixture.ctx).items():
            fixture.snapshots[oid] = snapshot(oid, docs, life.model.image[oid])
        with self.assertRaisesRegex(ValueError, 'streams need matching current payloads'):
            fixture.prepare(stored=True)
        fixture.snapshots[first] = saved
        previous = fixture.coverage['entries'][second+'.0']['version']
        dto, compiled = fixture.prepare(stored=True)
        self.assertEqual(plan['changed_files'], compiled['changed_files'])
        self.assertIn('Binary file '+target+' changed', Path(compiled['diff_file']).read_text('utf-8'))
        self.assertEqual({row['name']:row['action'] for row in dto['externals']}, {first+'.0':1, second+'.0':0})
        self.assertEqual(export_coverage.ws_definition(packet_objects(dto)[first][2][first+'.0'])[1],
                         {'1.xsd': IMPORT_XML + b'\n'})
        fixture.advance(dto, compiled)
        self.assertEqual(fixture.coverage['entries'][second+'.0']['version'], previous)
        self.assertEqual(fixture.coverage['files'][target]['owner_ids'], [first])
        self.assertEqual(fixture.coverage['files'][OLD_IMPORT]['owner_ids'], [second])

    def test_swapped_owners_can_add_members_at_vacated_paths_and_advance(self):
        from unittest.mock import patch
        from crs_tools.changes import partial_incoming
        from crs_tools.workspace import repository_baseline

        for both in (False, True):
            with self.subTest(both=both):
                fixture, first, second, frozen = self.swapped_partial(second_schema='2.xsd')
                target = NEW_IMPORT.replace(NAME, RENAMED)
                previous = fixture.coverage['entries'][second+'.0']['version']
                # The swap helper leaves old copies. Reuse exactly the old
                # destination bytes under a different, proven stream owner.
                self.assertEqual((fixture.working / target).read_bytes(), (frozen / target).read_bytes())
                (fixture.working / OLD_IMPORT.replace(NAME, RENAMED)).unlink()
                write(fixture.working, WSDL.replace(NAME, RENAMED), WSDL_XML.replace(b'1.xsd', b'2.xsd'))
                if both:
                    (fixture.working / NEW_IMPORT).unlink()
                    write(fixture.working, WSDL, WSDL_XML)
                else:
                    (fixture.working / OLD_IMPORT).unlink()
                plan = repository_baseline.run(dict(mode='plan_partial', cache_directory=str(fixture.cache.directory),
                                                    baseline_id=fixture.basis['baseline_id']))
                self.assertEqual(set(plan['external_snapshot_ids']), {first, second} if both else {first})
                self.assertIn(target, plan['changed_files'])
                dto, compiled = fixture.prepare(stored=True)
                self.assertEqual(plan['changed_files'], compiled['changed_files'])
                diff = Path(compiled['diff_file']).read_text('utf-8')
                self.assertIn('added file '+target+'\n', diff)
                self.assertIn('deleted file '+OLD_IMPORT+'\n', diff)
                self.assertEqual('added file '+OLD_IMPORT+'\n' in diff, both)
                self.assertEqual({row['name']:row['action'] for row in dto['externals']},
                                 {first+'.0':1, second+'.0':int(both)})
                sent = packet_objects(dto)
                self.assertEqual(export_coverage.ws_definition(sent[first][2][first+'.0'])[1],
                                 {'2.xsd': IMPORT_XML + b'\n'})
                if both:
                    self.assertEqual(export_coverage.ws_definition(sent[second][2][second+'.0'])[1],
                                     {'1.xsd': IMPORT_XML})
                with patch.object(partial_incoming, 'inspect', wraps=partial_incoming.inspect) as inspect:
                    fixture.advance(dto, compiled)
                reference, received = inspect.call_args.args[:2]
                self.assertEqual(set(reference['files']), set(received['files']))
                self.assertEqual(fixture.coverage['entries'][second+'.0']['version'] == previous, not both)
                owners = {target:first, (OLD_IMPORT if both else NEW_IMPORT):second}
                paths = {path for path in fixture.coverage['files'] if path.endswith('.xsd')}
                self.assertEqual(paths, set(owners))
                for path, oid in owners.items():
                    self.assertEqual(fixture.coverage['files'][path]['owner_ids'], [oid])
                    self.assertIn(path, fixture.coverage['entries'][oid+'.0']['outputs'])
                    self.assertEqual((Path(fixture.basis['baseline_directory']) / path).read_bytes(),
                                     (fixture.working / path).read_bytes())

    def renamed_partial(self):
        fixture = partial_fixtures.PartialResourceFamilyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        oid = write_reference(life.working)
        life.promote_locally(life.prepare())
        fixture.initialize(oid)
        helper = test_partial_rename.PartialRenameTests()
        helper.case = SimpleNamespace(cache=fixture.cache, basis=fixture.basis,
                                      coverage=fixture.coverage, working=fixture.working)
        helper.rename(oid, RENAMED)
        return fixture, oid, fixture.working / EXT.replace(NAME, RENAMED)

    def test_partial_rename_preserves_sibling_bundle_and_version(self):
        for sparse in (False, True):
            with self.subTest(sparse=sparse):
                fixture, oid, directory = self.renamed_partial()
                key = oid + '.0'
                version = fixture.coverage['entries'][key]['version']
                primary = directory / 'WSDefinition.xml'
                if sparse:
                    primary.unlink()
                    (directory / '1.xsd').unlink()
                else:
                    # Preserve XML values while changing the physical encoding.
                    primary.write_bytes(primary.read_text(encoding='utf-8-sig').encode())
                dto, compiled = fixture.prepare(stored=True)
                self.assertEqual(compiled['changed_records'], [oid])
                self.assertFalse(packet_objects(dto)[oid][2])
                result = fixture.advance(dto, compiled)
                entry = fixture.coverage['entries'][key]
                self.assertEqual(entry['version'], version)
                self.assertEqual(set(entry['outputs']), {p.replace(NAME, RENAMED) for p in (WSDL, OLD_IMPORT)})
                self.assertFalse({WSDL, OLD_IMPORT} & fixture.coverage['files'].keys())
                new_import = Path(result['baseline_directory']) / OLD_IMPORT.replace(NAME, RENAMED)
                self.assertEqual(new_import.read_bytes(), IMPORT_XML)

    def test_partial_rename_requires_primary_for_import_edit_then_replaces_bundle(self):
        fixture, oid, directory = self.renamed_partial()
        key = oid + '.0'
        version = fixture.coverage['entries'][key]['version']
        primary = directory / 'WSDefinition.xml'
        primary.unlink()
        imported = directory / '1.xsd'
        imported.write_bytes(IMPORT_XML + b'\n')
        with self.assertRaisesRegex(ValueError, 'Materialize the whole WSReference definition'):
            fixture.prepare(stored=True)
        primary.write_bytes(WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        imported.rename(directory / '2.xsd')
        dto, compiled = fixture.prepare(stored=True)
        self.assertEqual(set(compiled['changed_records']), {oid, key})
        stream = packet_objects(dto)[oid][2][key]
        self.assertEqual(export_coverage.ws_definition(stream)[1], {'2.xsd': IMPORT_XML + b'\n'})
        fixture.advance(dto, compiled)
        entry = fixture.coverage['entries'][key]
        self.assertNotEqual(entry['version'], version)
        self.assertEqual(set(entry['outputs']), {p.replace(NAME, RENAMED) for p in (WSDL, NEW_IMPORT)})
        self.assertNotIn(OLD_IMPORT.replace(NAME, RENAMED), fixture.coverage['files'])

    def test_addressed_swap_reviews_each_import_against_its_stream_owner(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        root = life.oid
        first = write_reference(life.working)
        second = write_reference(life.working, RENAMED, imported=IMPORT_XML + b'\n')
        life.promote_locally(life.prepare())
        config = (fixture.source_resource(root, set()).frozen / 'Configuration.xml').read_bytes()
        swapped = {}
        for oid, old, new in ((first, NAME, RENAMED), (second, RENAMED, NAME)):
            source = fixture.source_resource(oid, {oid+'.0'}).frozen
            for path in (DECLARATION, WSDL, OLD_IMPORT):
                raw = (source / path.replace(NAME, old)).read_bytes()
                swapped[path.replace(NAME, new)] = raw.replace(old.encode(), new.encode()) if path == DECLARATION else raw
        life.root_source()
        write(life.working, 'Configuration.xml', config.replace(NAME.encode(), b'Placeholder')
              .replace(RENAMED.encode(), NAME.encode()).replace(b'Placeholder', RENAMED.encode()))
        for path, raw in swapped.items():
            write(life.working, path, raw)
        target = OLD_IMPORT.replace(NAME, RENAMED)
        for edit in (False, True):
            with self.subTest(edit=edit):
                if edit:
                    write(life.working, target, IMPORT_XML + b'\n')
                dto = life.prepare()
                review = dto['review']
                self.assertFalse(review['complete_cf_required'])
                self.assertFalse(review['deleted_files'])
                self.assertTrue(swapped.keys() <= set(review['changed_files']))
                self.assertEqual({row['name']:row['action'] for row in dto['externals']},
                                 {first+'.0':int(edit), second+'.0':0})
                diff = review['diff']
                self.assertNotIn('Native record changed:', diff)
                self.assertNotIn('<xs:schema', diff)
                for old, new in ((OLD_IMPORT, target), (target, OLD_IMPORT)):
                    self.assertEqual(diff.count(f'rename from {old}\nrename to {new}\n'), 1)
                self.assertEqual([line for line in diff.splitlines() if line.startswith('Binary file ')],
                                 ['Binary file '+target+' changed'] if edit else [])
                if edit:
                    self.assertEqual(export_coverage.ws_definition(packet_objects(dto)[first][2][first+'.0'])[1],
                                     {'1.xsd': IMPORT_XML + b'\n'})
        (life.working / target).unlink()
        write(life.working, WSDL.replace(NAME, RENAMED), WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        write(life.working, NEW_IMPORT.replace(NAME, RENAMED), IMPORT_XML)
        diff = life.prepare()['review']['diff']
        self.assertIn('deleted file '+OLD_IMPORT+'\n', diff)
        self.assertIn(f'rename from {target}\nrename to {OLD_IMPORT}\n', diff)
        self.assertNotIn('rename to '+target+'\n', diff)

    def test_addressed_rename_replaces_sibling_import_without_full_cf(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        root = life.oid
        oid = write_reference(life.working)
        life.promote_locally(life.prepare())
        key = oid + '.0'
        config = (fixture.source_resource(root, set()).frozen / 'Configuration.xml').read_bytes()
        fixture.source_resource(oid, {key})
        declaration = life.working / DECLARATION
        write(life.working, DECLARATION.replace(NAME, RENAMED),
              declaration.read_bytes().replace(NAME.encode(), RENAMED.encode()))
        declaration.unlink()
        (life.working / WSDL).unlink()
        (life.working / OLD_IMPORT).unlink()
        write(life.working, 'Configuration.xml', config.replace(NAME.encode(), RENAMED.encode()))
        write(life.working, WSDL.replace(NAME, RENAMED), WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        write(life.working, NEW_IMPORT.replace(NAME, RENAMED), IMPORT_XML + b'\n')
        dto = life.prepare()
        self.assertFalse(dto['review']['complete_cf_required'])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(dto['changed_ids'], [oid])
        self.assertEqual(export_coverage.ws_definition(packet_objects(dto)[oid][2][key])[1],
                         {'2.xsd': IMPORT_XML + b'\n'})

    def test_addressed_create_edit_replace_definition_and_delete(self):
        fixture = fixtures.ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        owner = life.oid
        oid = write_reference(life.working)
        sent = packet_objects(created := life.prepare())
        key = oid + '.0'
        self.assertEqual(set(sent), {oid, owner})
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'1.xsd': IMPORT_XML})
        life.promote_locally(created)
        original_stream = life.model.image[key]

        fixture.source_resource(oid, {key})
        self.assertEqual((life.working / OLD_IMPORT).read_bytes(), IMPORT_XML)
        self.assertTrue(xml_compare.file_equal(WSDL, (life.working / WSDL).read_bytes(), WSDL_XML))
        files = {path: (life.working / path).read_bytes() for path in (DECLARATION, WSDL, OLD_IMPORT)}
        records = object_resources.xml_records(files)
        with self.assertRaisesRegex(ValueError, 'omitted native asset'):
            export_coverage.require_complete_export({key: original_stream}, records,
                {name: raw for name, raw in files.items() if name != OLD_IMPORT})
        files[OLD_IMPORT] += b'\n'
        with self.assertRaisesRegex(ValueError, 'changed native WSReference import'):
            export_coverage.require_complete_export({key: original_stream}, records, files)

        fixture.source_resource(oid, set())
        life.calls.clear()
        set_property(life.working / DECLARATION, 'LocationURL', 'https://example.invalid/updated.wsdl')
        sent = packet_objects(edited := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertFalse(sent[oid][2])
        self.assertNotIn(key, {row['name'] for _, streams in life.calls for row in streams})
        life.promote_locally(edited)
        self.assertEqual(life.model.image[key], original_stream)

        fixture.source_resource(oid, set())
        write(life.working, NEW_IMPORT, IMPORT_XML + b'\n')
        for with_declaration in (True, False):
            if not with_declaration:
                (life.working / DECLARATION).unlink()
            with self.assertRaisesRegex(ValueError, 'Materialize the whole WSReference definition'):
                life.prepare()
        write(life.working, WSDL, WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        body = life.model.image[oid]
        sent = packet_objects(replaced := life.prepare())
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1], body)
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'2.xsd': IMPORT_XML + b'\n'})
        self.assertIn(OLD_IMPORT, replaced['review']['deleted_files'])
        life.promote_locally(replaced)
        fixture.source_resource(oid, {key})
        self.assertEqual((life.working / NEW_IMPORT).read_bytes(), IMPORT_XML + b'\n')
        self.assertFalse((life.working / OLD_IMPORT).exists())

        configuration = life.root_source()
        remove_registrations(configuration, ('WSReference', NAME))
        sent = packet_objects(deleted := life.prepare())
        self.assertEqual(deleted['removed_ids'], [oid])
        self.assertEqual(set(sent), {owner})
        life.promote_locally(deleted)
        self.assertNotIn(key, life.model.image)

    def test_partial_baseline_replaces_same_bundle_and_tracks_import_removal(self):
        fixture = partial_fixtures.PartialResourceFamilyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        life.root_source()
        oid = write_reference(life.working)
        life.promote_locally(life.prepare())
        key = oid + '.0'
        fixture.initialize(oid)
        self.assertEqual(set(fixture.coverage['entries'][key]['outputs']), {WSDL, OLD_IMPORT})
        (fixture.working / DECLARATION).unlink()
        (fixture.working / OLD_IMPORT).unlink()
        write(fixture.working, WSDL, WSDL_XML.replace(b'1.xsd', b'2.xsd'))
        write(fixture.working, NEW_IMPORT, IMPORT_XML + b'\n')

        dto, _ = fixture.prepare()
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1], life.model.image[oid])
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'2.xsd': IMPORT_XML + b'\n'})

    def test_complete_swap_preserves_only_equivalent_resource_containers(self):
        for edits in (0, 1, 2):
            with self.subTest(edits=edits):
                fixture = complete_fixtures.CompleteStandaloneTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                working = fixture.working
                first = write_reference(working)
                second = write_reference(working, RENAMED, imported=IMPORT_XML + b'\n', schema='2.xsd')
                fixture.prepare_and_advance(direct_cache=True)
                frozen = Path(fixture.basis['baseline_directory'])
                original = {oid:fixture.image[oid+'.0'] for oid in (first, second)}
                def version(oid):
                    return fixture.state['objects'][oid]['externals'][oid+'.0']
                versions = {oid:version(oid) for oid in (first, second)}
                config = (frozen / 'Configuration.xml').read_bytes()
                write(working, 'Configuration.xml', config.replace(NAME.encode(), b'Placeholder')
                      .replace(RENAMED.encode(), NAME.encode()).replace(b'Placeholder', RENAMED.encode()))
                for old, new in ((NAME, RENAMED), (RENAMED, NAME)):
                    declaration = (frozen / DECLARATION.replace(NAME, old)).read_bytes()
                    write(working, DECLARATION.replace(NAME, new), declaration.replace(old.encode(), new.encode()))
                adopted = NEW_IMPORT.replace(NAME, RENAMED)
                if edits < 2:
                    (working / OLD_IMPORT).unlink()
                    for path in (WSDL, NEW_IMPORT):
                        write(working, path, (frozen / path.replace(NAME, RENAMED)).read_bytes())
                if not edits:
                    (working / adopted).unlink()
                    for path in (WSDL, OLD_IMPORT):
                        write(working, path.replace(NAME, RENAMED), (frozen / path).read_bytes())
                dto, sent = fixture.prepare_and_advance(direct_cache=True)
                changes = {row['object_id']:row['changed_files'] for row in fixture.last_plan['operations']}
                self.assertEqual(adopted in changes[first], edits > 0)
                self.assertEqual(OLD_IMPORT in changes[second], edits == 2)
                if edits == 2:
                    self.assertEqual(dto['native_file_changes'], {adopted:first+'.0', OLD_IMPORT:second+'.0'})
                self.assertEqual({row['name']:row['action'] for row in dto['externals']
                                  if row['object_id'] in original}, {first+'.0':int(edits>0), second+'.0':int(edits==2)})
                for index, oid in enumerate((first, second)):
                    if index < edits:
                        self.assertNotEqual(version(oid), versions[oid])
                        self.assertEqual(export_coverage.ws_definition(sent[oid][2][oid+'.0'])[1],
                                         {'2.xsd': IMPORT_XML + b'\n'} if oid == first else {'1.xsd': IMPORT_XML})
                    else:
                        self.assertEqual(version(oid), versions[oid])
                        self.assertEqual(fixture.image[oid+'.0'], original[oid])
                        self.assertNotIn(oid+'.0', sent[oid][2])

    def test_complete_xml_adds_reference_and_import_in_one_packet(self):
        fixture = complete_fixtures.CompleteStandaloneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        oid = write_reference(fixture.working)
        dto, sent = fixture.prepare_and_advance(direct_cache=True)
        key = oid + '.0'
        self.assertEqual(dto['new_ids'], [oid])
        self.assertEqual(set(sent), {fixture.root, oid})
        self.assertEqual(set(sent[oid][2]), {key})
        self.assertEqual(export_coverage.ws_definition(sent[oid][2][key])[1], {'1.xsd': IMPORT_XML})
