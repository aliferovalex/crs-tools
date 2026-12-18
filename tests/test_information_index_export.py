"""Verify additional index reading and preparation against Designer output."""

import base64
from contextlib import nullcontext
import copy
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
from uuid import uuid4
from xml.etree import ElementTree as ET
import zlib

from test_repository_cache import context, docs, snapshot
from test_settings_storage import set_property
from test_web_services import register

from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiled_image
from crs_tools.exports import configuration_export
from crs_tools.agent import partial as agent_partial
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.ibcmd import Driver
from crs_tools.exports import projected_index_export
from crs_tools.repository import metadata_context
from crs_tools.metadata import native_collections
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_resource_references
from crs_tools.exports import object_xml_changes
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_compilation
from crs_tools.build import partial_preparation
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.repository import repository_metadata
from crs_tools.changes import root_registration_edits
from crs_tools.changes import xml_compare
import test_configuration_commit as complete_fixtures
import test_partial_structure_preparation as lifecycle_fixtures


FIXTURE = Path(__file__).with_name('fixtures') / 'native_information_register_indexes.json'
RECORDER_FIXTURE = FIXTURE.with_name('native_recorder_register_indexes.json')
PROJECTED_FIXTURE = FIXTURE.with_name('native_accounting_and_chart_indexes.json')
PROJECTED_CLASSES_FIXTURE = FIXTURE.with_name('native_projected_index_owners.json')
ORIGINAL_CLASSES_FIXTURE = FIXTURE.with_name('native_original_index_owners.json')


class InformationRegisterIndexTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.oid = fixture['owner']
        self.key = self.oid + '.3'
        self.platform = fixture['platform']
        self.relative = fixture['path']
        self.expected = fixture['indexes_xml'].encode('utf-8')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.source = self.work / 'indexed.cf'
        self.source.write_bytes(zlib.decompress(base64.b64decode(fixture['cf_zlib'])))

    def test_native_reader_matches_designer_and_rejects_an_unknown_selector(self):
        records = cf_records.read_records(self.source, {self.oid, self.key})
        owner = dict(kind='InformationRegister', owner_id=self.oid, name='CRSAPI_TestInformationRegister')
        result = projected_index_export.render(owner, records[self.oid], records[self.key], '2.21')
        self.assertTrue(xml_compare.file_equal(self.relative, self.expected, result))
        unknown = records[self.key].replace(b'-2}', b'-99}', 1)
        self.assertNotEqual(unknown, records[self.key])
        with self.assertRaisesRegex(ValueError, 'Unrepresented additional index field'):
            projected_index_export.render(owner, records[self.oid], unknown, '2.21')

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_accounting_register_and_chart_indexes_share_the_projection_pipeline(self):
        self.check_projected_indexes(PROJECTED_FIXTURE, {'AccountingRegister':'.8', 'ChartOfAccounts':'.16'},
                                     donor_kind='ChartOfAccounts')

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_projected_indexes_for_owner_tables_and_tabular_sections(self):
        self.check_projected_indexes(PROJECTED_CLASSES_FIXTURE, {
            'BusinessProcess':'.9', 'Task':'.8', 'ExchangePlan':'.4', 'ChartOfAccounts':'.16', 'ChartOfCalculationTypes':'.4',
            'ChartOfCharacteristicTypes':'.17', 'CalculationRegister':'.3', 'DocumentJournal':'.2', 'Sequence':'.1',
        })

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_projected_indexes_for_catalog_document_and_accumulation_register(self):
        self.check_projected_indexes(ORIGINAL_CLASSES_FIXTURE, {
            'Catalog':'.1d', 'Document':'.3', 'AccumulationRegister':'.4',
        })

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_correct_stock_index_names_and_preserve_unrelated_export_failures(self):
        executable = os.environ['CRS_IBCMD_TEST_EXE']
        fixture = json.loads(ORIGINAL_CLASSES_FIXTURE.read_bytes())
        owner = fixture['owners']['Document']
        path, key = owner['path'], owner['owner']+owner['suffix']
        source = self.work/'native-indexes.cf'
        source.write_bytes(zlib.decompress(base64.b64decode(fixture['cf_zlib'])))
        image = cf_records.read_cf(source)
        document, = native.Parser(image[key].decode('utf-8-sig')).documents()
        selected = [entry for entry in document[1][1:] if native.val(entry[2][4]) in ('ProbeNumber','ProbeDeletionMark')]
        document[1] = [native.atom(len(selected)), *selected]
        compact = self.work/'number-and-deletion-mark.cf'
        removed = {row['owner']+row['suffix'] for kind, row in fixture['owners'].items() if kind != 'Document'}
        compact_image = compiled_image.install_versioned_streams(
            image, {key:native.text_bytes([document])}, {key:str(uuid4())}, removed=removed)
        cf_records.write_cf(compact, compact_image)

        config = dict(compiler=dict(backend='ibcmd',executable=executable,base_cf=str(source)))
        with ibcmd_backend.Compiler(config) as tool:
            stock, checked = self.work/'stock', self.work/'checked'
            tool._stock_export(compact, stock, self.platform, allow_partial=True, indexed=True)
            stock_xml = (stock/path).read_bytes()
            tool.export_configuration(compact, checked, self.platform,indexed=True)
            checked_xml = (checked/path).read_bytes()
            self.assertFalse(xml_compare.file_equal(path,stock_xml,checked_xml))
            ns = '{'+projected_index_export.NAMESPACE+'}'
            self.assertEqual([field.text for field in ET.fromstring(checked_xml).findall('.//'+ns+'Field')],
                             ['Number','DeletionMark'])
            index = (checked/'.ibcmd/index.tsv').read_text(encoding='utf-8')
            self.assertIn(f'{hashlib.sha256(checked_xml).hexdigest()}\t{key}\t', index)

            partial = self.work/'failed'
            report = tool._stock_export(source, partial, self.platform,allow_partial=True,indexed=True)
            storage = report['export']['storage']
            self.assertEqual(storage['failed'],3)
            missing = str(uuid4())
            storage['entries'].append(dict(logical_name=missing,logical_key=missing,part_count=1,
                                           disposition='failed',outputs=[],message='Unrelated test failure'))
            storage['failed'] += 1
            projected_index_export.supplement(source,partial,report,indexed=True,failed_only=True)
            self.assertEqual(storage['failed'],1)
            self.assertFalse(report['ok'])
            self.assertEqual([row['logical_key'] for row in storage['entries'] if row['disposition']=='failed'], [missing])

    def check_projected_indexes(self, fixture_path, expected_suffixes, *, donor_kind=None):
        executable = os.environ['CRS_IBCMD_TEST_EXE']
        fixture = json.loads(fixture_path.read_text(encoding='utf-8'))
        self.assertEqual(self.platform, fixture['platform'])
        source = self.work / 'projected-indexes.cf'
        source.write_bytes(zlib.decompress(base64.b64decode(fixture['cf_zlib'])))
        compiler_config = dict(backend='ibcmd', executable=executable, base_cf=str(source))
        target = self.work / 'reference'
        image = cf_records.read_cf(source)
        root = str(cf_records.root_identity(image['root']))
        versions = repository_cache.versions(image['versions'])
        with ibcmd_backend.Compiler(dict(compiler=compiler_config)) as tool:
            report = tool.export_configuration(source, target, self.platform, indexed=True)
            (target / '.ibcmd/index.tsv').unlink()
            _, _, records, _ = configuration_export.inventory(target, file_backed=True)
            files = configuration_export.index_files(target)
            routes = projected_index_export.routes_for_paths(records, files)
            self.assertEqual(set(routes), {fixture['owners'][kind]['owner'] + suffix
                                          for kind, suffix in expected_suffixes.items()})
            for key, route in routes.items():
                item = fixture['owners'][route['kind']]
                expected = item['xml'].encode()
                path = item['path']
                self.assertTrue(xml_compare.file_equal(path, expected, files[path]))
                row, = (entry for entry in report['export']['storage']['entries'] if entry['logical_key'] == key)
                self.assertEqual((row['disposition'], row['outputs']), ('supported', [path]))
            donor, donor_versions = projected_index_export.read_donor(source, root, self.platform, routes, files)
            self.assertEqual(donor, {key: image[key] for key in routes})
            self.assertEqual(donor_versions, {key: versions[key] for key in routes})
        with self.assertRaisesRegex(ValueError, 'Missing projected additional index field'):
            native_resource_references.project_additional_index_selectors(image[next(iter(routes))], {str(uuid4()):-100})
        ns = '{' + projected_index_export.NAMESPACE + '}'
        updates, expected_rows = {}, {}
        for key, route in routes.items():
            path = route['path']
            document = ET.fromstring(files[path])
            rows = native_resource_references.additional_index_rows(image[key])
            section_rows = [row for row in rows if row.table != route['owner_id']]
            self.assertEqual([row.table for row in section_rows], fixture['owners'][route['kind']].get('tables', []))
            edited = {row.identity for row in section_rows} or {rows[0].identity}
            target_names = {row.identity:row.name+'Edited' for row in rows if row.identity in edited}
            for index in document:
                if index.get('id') in target_names:
                    index.find(ns+'Name').text = target_names[index.get('id')]
            updates[path] = ET.tostring(document,encoding='utf-8')
            expected_rows[key] = [row._replace(name=target_names[row.identity]) if row.identity in edited else row for row in rows]
            if route['kind'] == 'BusinessProcess':
                first, second = section_rows
                first_field, second_field = first.indexed_fields[0], second.indexed_fields[0]
                self.assertNotEqual(first.table, second.table)
                self.assertNotEqual(first_field, second_field)
                swapped = image[key].replace(first_field.encode(), second_field.encode(), 1)
                with self.assertRaisesRegex(ValueError, 'Unrepresented additional index field'):
                    projected_index_export.render(route,image[route['owner_id']],swapped,'2.21')

        objects = self.descriptors(image, records, versions)
        native_context = context(objects)
        _, rows, _ = repository_cache.inventory(native_context)
        image['versions'] = repository_cache.service_versions(image, rows)

        def verify_packet(packet, keys):
            self.assertEqual(set(packet), {routes[key]['owner_id'] for key in keys})
            for key in keys:
                oid = routes[key]['owner_id']
                headers, body, streams = packet[oid]
                self.assertEqual(body, image[oid])
                self.assertEqual(set(streams), {key})
                current = repository_metadata.stream_versions(headers[0])
                previous = repository_metadata.stream_versions(objects[oid][0])
                self.assertNotEqual(current.pop(key), previous.pop(key))
                self.assertEqual(current, previous)
                self.assertEqual(native_resource_references.additional_index_rows(streams[key]), expected_rows[key])

        harness = lifecycle_fixtures.PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.case.image = image
        harness.case.data.update(context=native_context, repository_version=str(uuid4()))
        harness.case.working = self.work / 'addressed-indexes'
        for key, route in routes.items():
            path = harness.case.working / route['path']
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(updates[route['path']])
            dto = harness.prepare_addressed(route['owner_id'], [path], set())
            verify_packet(lifecycle_fixtures.packet_objects(dto), {key})

        if donor_kind is not None:
            donor_key, = (key for key, route in routes.items() if route['kind'] == donor_kind)
            route = routes[donor_key]
            path = harness.case.working / route['path']
            path.write_bytes(files[route['path']])
            first = native_resource_references.additional_index_rows(image[donor_key])[0].name.encode()
            older = image[donor_key].replace(b'"'+first+b'"', b'"OlderIndex"')
            self.assertNotEqual(older, image[donor_key])
            harness.case.image = dict(image, **{donor_key:older})
            dto = harness.prepare_addressed(route['owner_id'], [path], set(), resource_cf=str(source))
            recovered = lifecycle_fixtures.packet_objects(dto)
            self.assertEqual(set(recovered), {route['owner_id']})
            self.assertEqual(recovered[route['owner_id']][2], {donor_key:image[donor_key]})

        for partial in (False, True):
            with self.subTest(partial=partial):
                folder = self.work / ('partial' if partial else 'complete')
                cache = repository_cache.Cache(folder / 'cache')
                state = dict(repository_id=str(uuid4()),repository_version=str(uuid4()),
                             platform=self.platform,root_id=root,objects=rows)
                generation = cache.publish(image,state)['generation']
                working = folder / 'working'
                options = dict(cache_directory=str(cache.directory),executable=executable)
                basis = repository_baseline.initialize(dict(options,allow_partial=partial,generation=generation,
                                                            working_directory=str(working)))
                if partial:
                    partial_workspace.materialize(dict(cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],
                                                      object_ids=[route['owner_id'] for route in routes.values()]))
                for path, raw in updates.items():
                    (working / path).write_bytes(raw)
                if partial:
                    compiled = partial_compilation.compile_xml(dict(options,baseline_id=basis['baseline_id'],
                                                                    output_directory=str(folder/'compiled')))
                    snapshots = {oid:snapshot(oid,objects[oid],image[oid],
                                              {key:image[key] for key in row['externals']}) for oid,row in rows.items()}
                    dto = partial_preparation.prepare(dict(cache_directory=str(cache.directory),repository='fixture',
                        compilation_directory=str(folder/'compiled'),review_sha256=compiled['review_sha256'],
                        repository_id=state['repository_id'],platform=self.platform,repository_version=state['repository_version'],
                        repository_version_after=state['repository_version'],context=native_context,snapshots=snapshots))
                    packet = lifecycle_fixtures.packet_objects(dto)
                else:
                    complete = complete_fixtures.CompleteStandaloneTests()
                    complete.objects, complete.cache, complete.executable = copy.deepcopy(objects), cache, executable
                    complete.basis, complete.working = basis, working
                    _, packet = complete.prepare_and_advance(direct_cache=True)
                verify_packet(packet, routes.keys())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_read_and_prepare_indexes_from_cf(self):
        executable = os.environ['CRS_IBCMD_TEST_EXE']
        request = dict(compiler=dict(backend='ibcmd', executable=executable, base_cf=str(self.source)))
        with ibcmd_backend.Compiler(request) as tool:
            target = self.work / 'xml'
            report = tool.export_configuration(self.source, target, self.platform, indexed=True)
            row, = (row for row in report['export']['storage']['entries'] if row['logical_key'] == self.key)
            self.assertEqual(row['outputs'], [self.relative])
            self.assertEqual(row['disposition'], 'supported')
        index_file = target / '.ibcmd/index.tsv'
        self.assertIn('\t' + self.relative + '\n', index_file.read_text(encoding='utf-8'))
        index_file.unlink()
        self.assertTrue(xml_compare.file_equal(self.relative, self.expected, (target / self.relative).read_bytes()))

        image = cf_records.read_cf(self.source)
        versions = repository_cache.versions(image['versions'])
        _, _, records, _ = configuration_export.inventory(target, file_backed=True)
        objects = self.descriptors(image, records, versions)
        root = str(cf_records.root_identity(image['root']))
        snapshots = [snapshot(oid, objects[oid], image[oid],
                     {native.val(key): image[native.val(key)] for key in objects[oid][0][11][1::2]})
                     for oid in (root, self.oid)]
        addressed = object_xml_changes.export(Path(executable), self.platform, snapshots, self.oid, self.work / 'addressed')
        self.assertTrue(xml_compare.file_equal(self.relative, self.expected, addressed[self.relative]))

        cache = repository_cache.Cache(self.work / 'cache')
        _, rows, _ = repository_cache.inventory(context(objects))
        state = dict(repository_id=str(uuid4()), repository_version=str(uuid4()), platform=self.platform, root_id=root, objects=rows)
        image['versions'] = repository_cache.service_versions(image, rows)
        generation = cache.publish(image, state)['generation']
        for partial in (False, True):
            basis = repository_baseline.initialize(dict(allow_partial=partial, cache_directory=str(cache.directory),
                generation=generation, executable=executable, working_directory=str(self.work / ('basis-' + str(partial)))))
            saved = Path(basis['baseline_directory']) / self.relative
            self.assertTrue(xml_compare.file_equal(self.relative, self.expected, saved.read_bytes()))
            if partial:
                coverage = partial_baseline.verify(Path(basis['manifest_file']).parent, basis)
                self.assertEqual(coverage['entries'][self.key]['outputs'], [self.relative])
                self.assertEqual(coverage['entries'][self.key]['owner_id'], self.oid)
                self.assertEqual(coverage['entries'][self.key]['version'], versions[self.key])

        index = image.pop(self.key)
        objects[self.oid][0][11] = [native.atom(0)]
        _, rows, _ = repository_cache.inventory(context(objects))
        image['versions'] = repository_cache.service_versions(image, rows)
        harness = lifecycle_fixtures.PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.case.image = image
        harness.case.working = self.work / 'addressed-input'
        harness.case.data.update(context=context(objects), repository_version=str(uuid4()))
        requested = harness.case.working / self.relative
        requested.parent.mkdir(parents=True)
        requested.write_bytes(self.expected.replace(b'ProbeCompositeIndex', b'StaleIndex'))
        with self.assertRaisesRegex(ValueError, 'resource_cf index differs from the whole target file'):
            harness.prepare_addressed(self.oid, [requested], set(), resource_cf=str(self.source))
        requested.write_bytes(self.expected)
        for existing in (False, True):
            with self.subTest(existing_index=existing):
                if existing:
                    prior = index.replace(b'ProbeCompositeIndex', b'PreviousIndex')
                    self.assertNotEqual(prior, index)
                    image[self.key] = prior
                    objects[self.oid][0][11] = [native.atom(1), native.atom(self.key, True), native.atom(str(uuid4()))]
                    _, rows, _ = repository_cache.inventory(context(objects))
                    image['versions'] = repository_cache.service_versions(image, rows)
                    harness.case.data.update(context=context(objects), repository_version=str(uuid4()))
                for donor in (str(self.source), None):
                    with self.subTest(donor=bool(donor)):
                        packet = harness.prepare_addressed(self.oid, [requested], set(), resource_cf=donor)
                        self.assert_index_packet(packet, self.oid, self.key, image[self.oid], index, donor=bool(donor))
        for field in (b'Recorder', b'NoSuchField'):
            with self.subTest(invalid_field=field):
                requested.write_bytes(self.expected.replace(b'<Field>Period</Field>', b'<Field>' + field + b'</Field>'))
                with self.assertRaisesRegex(ValueError, 'field is unavailable in the target InformationRegister'):
                    harness.prepare_addressed(self.oid, [requested], set())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_index_field_identity_across_cf_preparation_routes(self):
        executable=os.environ['CRS_IBCMD_TEST_EXE']
        reference=self.work/'rename-source'
        options=dict(compiler=dict(backend='ibcmd',executable=executable,base_cf=str(self.source)))
        with ibcmd_backend.Compiler(options) as tool:
            tool.export_configuration(self.source,reference,self.platform)
        records=configuration_export.inventory(reference)[2]
        declaration=records[self.oid]['path']
        root=str(cf_records.root_identity(cf_records.read_records(self.source,{'root'})['root']))
        for mode,scenario in product(('full','partial','addressed'),('rename','edit-index','replace-uuid')):
            with self.subTest(mode=mode,scenario=scenario):
                edit=scenario=='edit-index'
                replace_uuid=scenario=='replace-uuid'
                stream_changed=edit or replace_uuid
                image=cf_records.read_cf(self.source)
                versions=repository_cache.versions(image['versions'])
                original_index,=native_resource_references.additional_index_rows(image[self.key])
                objects=self.descriptors(image,records,versions)
                native_context=context(objects)
                _,rows,_=repository_cache.inventory(native_context)
                image['versions']=repository_cache.service_versions(image,rows)
                state=dict(repository_id=str(uuid4()),repository_version=str(uuid4()),platform=self.platform,
                           root_id=root,objects=rows)
                folder=self.work/f'{mode}-{scenario}'
                cache=repository_cache.Cache(folder/'cache')
                generation=cache.publish(image,state)['generation']
                working=folder/'working'
                basis=repository_baseline.initialize(dict(cache_directory=str(cache.directory),executable=executable,
                    generation=generation,allow_partial=mode!='full',working_directory=str(working)))
                if mode!='full':
                    partial_workspace.materialize(dict(cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],
                                                      object_ids=[self.oid]))
                owner_xml=working/declaration
                raw=owner_xml.read_bytes()
                expected=original_index
                if replace_uuid:
                    old_key=original_index.indexed_fields[-1]
                    new_key=str(uuid4())
                    self.assertIn(old_key.encode(),raw)
                    raw=raw.replace(old_key.encode(),new_key.encode())
                    expected=expected._replace(indexed_fields=expected.indexed_fields[:-1]+(new_key,))
                else:
                    for before,after in ((b'Key',b'RenamedKey'),(b'Amount',b'RenamedAmount')):
                        updated=raw.replace(b'<Name>'+before+b'</Name>',b'<Name>'+after+b'</Name>')
                        self.assertNotEqual(updated,raw)
                        raw=updated
                if edit:
                    expected=expected._replace(name='EditedCompositeIndex')
                owner_xml.write_bytes(raw)
                resource=working/self.relative
                if edit:
                    resource.write_bytes(resource.read_bytes().replace(b'ProbeCompositeIndex',b'EditedCompositeIndex'))
                if mode=='addressed':
                    harness=lifecycle_fixtures.PartialStoredPreparationTests()
                    harness.setUp()
                    self.addCleanup(harness.doCleanups)
                    harness.case.image=image
                    harness.case.working=working
                    harness.case.data.update(context=native_context,repository_version=state['repository_version'])
                    dto=harness.prepare_addressed(self.oid,[owner_xml,resource],set())
                    packet=lifecycle_fixtures.packet_objects(dto)
                    exported=dto['target_files'][self.relative]
                    self.assertEqual(next(row['action'] for row in dto['externals'] if row['name']==self.key),int(stream_changed))
                elif mode=='partial':
                    compiled=partial_compilation.compile_xml(dict(cache_directory=str(cache.directory),executable=executable,
                        baseline_id=basis['baseline_id'],output_directory=str(folder/'compiled')))
                    snapshots={oid:snapshot(oid,objects[oid],image[oid],{key:image[key] for key in row['externals']})
                               for oid,row in rows.items()}
                    dto=partial_preparation.prepare(dict(cache_directory=str(cache.directory),repository='fixture',
                        compilation_directory=str(Path(compiled['review_file']).parent),review_sha256=compiled['review_sha256'],
                        repository_id=state['repository_id'],platform=self.platform,repository_version=state['repository_version'],
                        repository_version_after=state['repository_version'],context=native_context,snapshots=snapshots))
                    packet=lifecycle_fixtures.packet_objects(dto)
                    exported=(Path(compiled['review_file']).parent/'submitted'/self.relative).read_bytes()
                    if not stream_changed:
                        saved=cf_records.read_records(compiled['compiled_cf'],{self.key,'versions'})
                        self.assertEqual(saved[self.key],image[self.key])
                        self.assertEqual(repository_cache.versions(saved['versions'])[self.key],versions[self.key])
                else:
                    model=complete_fixtures.CompleteStandaloneTests()
                    model.objects,model.cache,model.executable=objects,cache,executable
                    model.basis,model.working=basis,working
                    _,packet=model.prepare_and_advance(direct_cache=True)
                    exported=resource.read_bytes()
                    if not stream_changed:
                        self.assertEqual(model.image[self.key],image[self.key])
                        native_version=repository_cache.versions(model.image['versions'])[self.key]
                        self.assertEqual(native_version,versions[self.key])
                self.assertEqual(set(packet),{self.oid})
                streams=packet[self.oid][2]
                self.assertEqual(set(streams),{self.key} if stream_changed else set())
                actual,=native_resource_references.additional_index_rows(streams.get(self.key,image[self.key]))
                self.assertEqual(actual,expected)
                self.assertIn(b'>Key<' if replace_uuid else b'>RenamedKey<',exported)
                self.assertIn(b'>Amount<' if replace_uuid else b'>RenamedAmount<',exported)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_workspace_packets_add_and_replace_supplied_indexes(self):
        executable = os.environ['CRS_IBCMD_TEST_EXE']
        compiler = dict(backend='ibcmd', executable=executable, base_cf=str(self.source))
        target = self.work / 'reference'
        with ibcmd_backend.Compiler(dict(compiler=compiler)) as tool:
            tool.export_configuration(self.source, target, self.platform)
        _, _, records, _ = configuration_export.inventory(target, file_backed=True)
        native_image = cf_records.read_cf(self.source)
        index = native_image[self.key]
        versions = repository_cache.versions(native_image['versions'])
        root = str(cf_records.root_identity(native_image['root']))

        for scenario in ('replace-index', 'add-index', 'create-register'):
            image = dict(native_image)
            source_records = dict(records)
            source_versions = dict(versions)
            if scenario == 'replace-index':
                image[self.key] = index.replace(b'ProbeCompositeIndex', b'OlderIndex')
                self.assertNotEqual(image[self.key], index)
                source_versions[self.key] = str(uuid4())
            else:
                del image[self.key]
                del source_versions[self.key]
            if scenario == 'create-register':
                del image[self.oid]
                del source_records[self.oid]
                image[root] = native_collections.project_members(
                    image[root], root, 'Configuration', self.platform, source_records.keys())
                self.check_addressed_register_creation(image, source_records, source_versions, root, target, records[self.oid], index)

            modes = [(False, False, False), (True, False, False)]
            if scenario == 'create-register':
                modes.append((True, True, False))
            if scenario == 'replace-index':
                modes.append((True, False, True))
            for (partial, opaque_root, legacy_index), use_donor in product(modes, (True, False)):
                resource_cf = str(self.source) if use_donor else None
                root_export = lifecycle_fixtures.PartialStoredPreparationTests().hide_from_export({root}) if opaque_root else nullcontext()
                with self.subTest(scenario=scenario, partial=partial, opaque_root=opaque_root, legacy_index=legacy_index,
                                  use_donor=use_donor), root_export:
                    objects = self.descriptors(image, source_records, source_versions)
                    original_context = context(objects)
                    _, rows, _ = repository_cache.inventory(original_context)
                    image['versions'] = repository_cache.service_versions(image, rows)
                    directory = self.work / f'{scenario}-{partial}-{opaque_root}-{legacy_index}-{use_donor}'
                    cache = repository_cache.Cache(directory / 'cache')
                    state = dict(repository_id=str(uuid4()), repository_version=str(uuid4()),
                                 platform=self.platform, root_id=root, objects=rows)
                    generation = cache.publish(image, state)['generation']
                    working = directory / 'working'
                    options = dict(cache_directory=str(cache.directory), executable=executable)
                    baseline_export = self.hide_index_from_baseline() if legacy_index else nullcontext()
                    with baseline_export:
                        basis = repository_baseline.initialize(dict(options, allow_partial=partial, generation=generation,
                                                                    working_directory=str(working)))
                    owner_path = records[self.oid]['path']
                    if scenario == 'create-register':
                        if opaque_root:
                            partial_baseline.json_file(working / root_registration_edits.PLAN_FILE, dict(schema=1,
                                collections={'InformationRegister': dict(before=[], after=[self.oid])}))
                        else:
                            register(working / 'Configuration.xml', 'InformationRegister', records[self.oid]['name'])
                        (working / owner_path).parent.mkdir(parents=True, exist_ok=True)
                        (working / owner_path).write_bytes((target / owner_path).read_bytes())
                    elif partial:
                        partial_workspace.materialize(dict(cache_directory=str(cache.directory),
                                                          baseline_id=basis['baseline_id'], object_ids=[self.oid]))
                        if legacy_index:
                            self.assertFalse((working / self.relative).exists())
                    if not opaque_root:
                        set_property(working / 'Configuration.xml', 'Comment', 'Independent workspace edit')
                    resource = working / self.relative
                    resource.parent.mkdir(parents=True, exist_ok=True)
                    resource.write_bytes(self.expected)

                    if partial:
                        compiled = partial_compilation.compile_xml(dict(options, baseline_id=basis['baseline_id'],
                            output_directory=str(directory / 'compiled'), resource_cf=resource_cf))
                        snapshots = {oid: snapshot(oid, objects[oid], image[oid],
                            {name: image[name] for name in row['externals']}) for oid, row in rows.items()}
                        prepare_request = dict(cache_directory=str(cache.directory),
                            compilation_directory=str(directory / 'compiled'), review_sha256=compiled['review_sha256'],
                            repository='fixture', repository_id=state['repository_id'], platform=self.platform,
                            repository_version=state['repository_version'], repository_version_after=state['repository_version'],
                            context=original_context, snapshots=snapshots)
                        dto = partial_preparation.prepare(prepare_request)
                        self.check_rejects_changed_compiled_index(compiled, prepare_request, index)
                        proof = dto['review']
                        sent = lifecycle_fixtures.packet_objects(dto)
                        if legacy_index:
                            self.assertIn(self.relative, compiled['source_proof']['source_files'])
                            self.assertIn('OlderIndex', Path(compiled['diff_file']).read_text(encoding='utf-8'))
                            output = directory / 'agent'
                            output.mkdir()

                            def read_current(selection):
                                return dict(repository='fixture', repository_id=state['repository_id'], platform=self.platform,
                                    repository_version=state['repository_version'], repository_version_after=state['repository_version'],
                                    context=original_context, snapshots={oid: snapshots[oid] for oid in selection['snapshot_ids']})

                            agent = agent_partial.prepare(dict(directory=str(working), output_directory=str(output),
                                **({'resource_cf': resource_cf} if resource_cf else {})),
                                dict(cache_directory=str(cache.directory), platform=self.platform,
                                url='tcp://localhost:1542/fixture', repository='fixture',
                                ibcmd=executable, python=sys.executable), basis, read_current)
                            self.assertIn(dict(path=self.relative, action='modify'), agent['files'])
                    else:
                        complete = complete_fixtures.CompleteStandaloneTests()
                        complete.objects, complete.cache, complete.executable = objects, cache, executable
                        complete.basis, complete.working = basis, working
                        dto, sent = complete.prepare_and_advance(direct_cache=True, resource_cf=resource_cf)
                        proof = dto
                    field = 'supplied_resource_records' if use_donor else 'compiled_information_index_records'
                    self.assertEqual(proof[field], [self.key])
                    self.assertEqual(set(sent), {root, self.oid})
                    self.assertEqual(sent[self.oid][2], {self.key: index})
                    self.assertEqual(dto['new_ids'], [self.oid] if scenario == 'create-register' else [])

    def check_addressed_register_creation(self, image, records, versions, root, target, definition, index):
        harness = lifecycle_fixtures.PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        objects = self.descriptors(image, records, versions)
        _, rows, _ = repository_cache.inventory(context(objects))
        harness.case.image = dict(image, versions=repository_cache.service_versions(image, rows))
        harness.case.data.update(context=context(objects), repository_version=str(uuid4()))
        harness.case.working = self.work / 'addressed-new'
        declaration = harness.case.working / definition['path']
        resource = harness.case.working / self.relative
        resource.parent.mkdir(parents=True)
        declaration.write_bytes((target / definition['path']).read_bytes())
        resource.write_bytes(self.expected)
        collection = harness.case.working / root_registration_edits.PLAN_FILE
        partial_baseline.json_file(collection, dict(schema=1, collections={'InformationRegister': dict(before=[], after=[self.oid])}))
        packet = harness.prepare_addressed(root, [collection, declaration, resource], set())
        self.assertEqual(packet['new_ids'], [self.oid])
        self.assertEqual(packet['review']['compiled_information_index_records'], [self.key])
        sent = lifecycle_fixtures.packet_objects(packet)
        self.assertEqual(set(sent), {root, self.oid})
        self.assertEqual(sent[self.oid][2], {self.key: index})

    def hide_index_from_baseline(self):
        export = Driver.export_configuration

        def omit(compiler, source, directory, *args, **kwargs):
            report = export(compiler, source, directory, *args, **kwargs)
            storage = report['export']['storage']
            row, = (row for row in storage['entries'] if row['logical_key'] == self.key)
            self.assertEqual(row['outputs'], [self.relative])
            (directory / self.relative).unlink()
            report['export']['files_written'] -= 1
            storage['supported'] -= 1
            storage['opaque'] += 1
            row.update(disposition='opaque', outputs=[])
            return report

        return mock.patch.object(Driver, 'export_configuration', omit)

    def recorder_capture(self):
        fixture = json.loads(RECORDER_FIXTURE.read_text(encoding='utf-8'))
        indexed = self.work / 'recorder-indexed.cf'
        cleared = self.work / 'recorder-cleared.cf'
        for path, key in ((indexed, 'indexed_cf_zlib'), (cleared, 'cleared_cf_zlib')):
            path.write_bytes(zlib.decompress(base64.b64decode(fixture[key])))
        return fixture, indexed, cleared

    def test_recorder_standard_fields_match_designer(self):
        fixture, indexed, cleared = self.recorder_capture()
        oid, relative = fixture['owner'], fixture['path']
        key = oid + '.3'
        records = cf_records.read_records(indexed, {oid, key})
        owner = dict(kind='InformationRegister', owner_id=oid, name='CRSMode7')
        rendered = projected_index_export.render(owner, records[oid], records[key], '2.21')
        self.assertTrue(xml_compare.file_equal(relative, fixture['indexes_xml'].encode('utf-8'), rendered))
        rows = native_resource_references.additional_index_rows(records[key])
        self.assertEqual([row.indexed_fields[-1] for row in rows], [-2, -3, -5, -4])
        raw = cf_records.read_records(cleared, {key})[key]
        self.assertEqual(native_resource_references.additional_index_rows(raw), [])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_prepare_recorder_index_clear_and_restore(self):
        fixture, indexed, cleared = self.recorder_capture()
        executable = os.environ['CRS_IBCMD_TEST_EXE']
        oid, relative = fixture['owner'], fixture['path']
        key = oid + '.3'
        image = cf_records.read_cf(indexed)
        cleared_image = cf_records.read_records(cleared, {oid, key})
        self.assertEqual(cleared_image[oid], image[oid])
        empty_stream = cleared_image[key]
        requested = b'<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        target = self.work / 'recorder-xml'
        compiler = dict(backend='ibcmd', executable=executable, base_cf=str(indexed))
        with ibcmd_backend.Compiler(dict(compiler=compiler)) as tool:
            tool.export_configuration(indexed, target, self.platform)
        _, _, records, _ = configuration_export.inventory(target, file_backed=True)
        root = str(cf_records.root_identity(image['root']))

        versions = repository_cache.versions(image['versions'])
        objects = self.descriptors(image, records, versions)
        _, rows, _ = repository_cache.inventory(context(objects))
        image['versions'] = repository_cache.service_versions(image, rows)
        harness = lifecycle_fixtures.PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.case.image = image
        harness.case.working = self.work / 'addressed-clear'
        harness.case.data.update(context=context(objects), repository_version=str(uuid4()))
        path = harness.case.working / relative
        path.parent.mkdir(parents=True)
        path.write_bytes(requested)
        for donor in (str(cleared), None):
            addressed = harness.prepare_addressed(oid, [path], set(), resource_cf=donor)
            self.assert_index_packet(addressed, oid, key, image[oid], empty_stream, donor=bool(donor))

        empty_source = dict(image)
        empty_source[key] = empty_stream
        empty_versions = dict(versions)
        cleared_versions = cf_records.read_records(cleared, {'versions'})['versions']
        empty_versions[key] = repository_cache.versions(cleared_versions)[key]
        empty_objects = self.descriptors(empty_source, records, empty_versions)
        _, empty_rows, _ = repository_cache.inventory(context(empty_objects))
        empty_source['versions'] = repository_cache.service_versions(empty_source, empty_rows)
        with self.subTest(operation='restore standard selectors'):
            harness.case.image = empty_source
            harness.case.data.update(context=context(empty_objects), repository_version=str(uuid4()))
            path.write_bytes(fixture['indexes_xml'].encode('utf-8'))
            for donor in (str(indexed), None):
                restored = harness.prepare_addressed(oid, [path], set(), resource_cf=donor)
                self.assert_index_packet(restored, oid, key, image[oid], image[key], donor=bool(donor))

        scenarios = (
            ('clear', image, versions, cleared, requested, empty_stream),
            ('restore', empty_source, empty_versions, indexed, fixture['indexes_xml'].encode('utf-8'), image[key]),
        )
        for operation, source, source_versions, donor, xml, expected_stream in scenarios:
            for partial, use_donor in product((False, True), repeat=2):
                resource_cf = str(donor) if use_donor else None
                with self.subTest(operation=operation, partial=partial, use_donor=use_donor):
                    directory = self.work / f'{operation}-{partial}-{use_donor}'
                    cache = repository_cache.Cache(directory / 'cache')
                    objects = self.descriptors(source, records, source_versions)
                    original_context = context(objects)
                    _, source_rows, _ = repository_cache.inventory(original_context)
                    state = dict(repository_id=str(uuid4()), repository_version=str(uuid4()),
                                 platform=self.platform, root_id=root, objects=source_rows)
                    generation = cache.publish(source, state)['generation']
                    working = directory / 'working'
                    options = dict(cache_directory=str(cache.directory), executable=executable)
                    basis = repository_baseline.initialize(dict(options, allow_partial=partial, generation=generation,
                                                                working_directory=str(working)))
                    if partial:
                        partial_workspace.materialize(dict(cache_directory=str(cache.directory),
                                                          baseline_id=basis['baseline_id'], object_ids=[oid]))
                    (working / relative).write_bytes(xml)
                    if partial:
                        compiled = partial_compilation.compile_xml(dict(options, baseline_id=basis['baseline_id'],
                            output_directory=str(directory / 'compiled'), resource_cf=resource_cf))
                        packet = partial_preparation.prepare(dict(cache_directory=str(cache.directory),
                            compilation_directory=str(directory / 'compiled'), review_sha256=compiled['review_sha256'],
                            repository='fixture', repository_id=state['repository_id'], platform=self.platform,
                            repository_version=state['repository_version'], repository_version_after=state['repository_version'],
                            context=original_context, snapshots={oid: snapshot(oid, objects[oid], source[oid], {key: source[key]})}))
                    else:
                        complete = complete_fixtures.CompleteStandaloneTests()
                        complete.objects, complete.cache, complete.executable = objects, cache, executable
                        complete.basis, complete.working = basis, working
                        packet, _ = complete.prepare_and_advance(direct_cache=True, resource_cf=resource_cf)
                    self.assert_index_packet(packet, oid, key, source[oid], expected_stream, donor=use_donor)

    def assert_index_packet(self, packet, oid, key, body, stream, *, donor=True):
        proof = packet.get('review', packet)
        field = 'supplied_resource_records' if donor else 'compiled_information_index_records'
        self.assertEqual(proof[field], [key])
        sent = lifecycle_fixtures.packet_objects(packet)
        self.assertEqual(set(sent), {oid})
        self.assertEqual(sent[oid][1:], (body, {key: stream}))

    def check_rejects_changed_compiled_index(self, compiled, prepare_request, index):
        source = Path(compiled['compiled_cf'])
        replaced = source.with_suffix('.tampered.cf')
        bad_index = index.replace(b'ProbeCompositeIndex', b'TamperedIndex')
        self.assertNotEqual(bad_index, index)
        cf_records.replace_records(source, replaced, {self.key: bad_index})
        replaced.replace(source)
        review_file = Path(compiled['review_file'])
        review = json.loads(review_file.read_text(encoding='utf-8'))
        review['compiled_cf_sha256'] = repository_cache.digest(source.read_bytes())
        raw = json.dumps(review).encode('utf-8')
        review_file.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'Partial compiled index differs from the whole target file'):
            partial_preparation.prepare(dict(prepare_request, review_sha256=repository_cache.digest(raw)))

    def descriptors(self, image, records, versions):
        objects = {}
        for oid, row in records.items():
            features = sorted(compiled_graph.features(row))
            externals = {name: versions[name] for name in image
                         if '.' in name and name.partition('.')[0] in {oid, *features}}
            descriptor = docs(oid, row['parent_id'], versions[oid], externals)
            header = descriptor[0]
            header[2] = native.atom(bound_class_id(row, records))
            header[9] = native.atom(row['name'], True)
            header[13] = [native.atom(len(features)), *(native.atom(value) for value in features)]
            if row['parent_id'] != native.ZERO:
                header[14] = [native.atom(1), native.atom(row['parent_id']), native.atom(1)]
            objects[oid] = descriptor
        for parent, (header, _, _) in objects.items():
            classes = {native.val(row[0][2]) for row in objects.values() if native.val(row[0][3]) == parent}
            if not classes:
                continue
            _, groups, _ = native_collections.groups(image[parent], parent, records[parent]['kind'], self.platform, classes)
            header[12] = metadata_context.children_row({cls: children for cls, children in groups.items() if children})
            for children in groups.values():
                for position, child in enumerate(children):
                    objects[child][0][10] = native.atom(position)
        return objects
