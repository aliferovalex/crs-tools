"""Native plan streams and complete forms compiled/accepted by real tools."""
import base64
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest import mock
from xml.etree import ElementTree as E
import zlib

from test_predefined_references import reference_request
from crs_tools.metadata import compiled_graph as graph
from crs_tools.changes import compiled_metadata as compiled
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.changes import metadata_references as references
from crs_tools.changes import metadata_type_references
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers as identifiers
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_predefined_reader as predefined


def plan_stage(data, case):
    before = {name: base64.b64decode(raw) for name, raw in data['image'].items()}
    after = dict(before)
    after.update({name: base64.b64decode(raw) for name, raw in case['changes'].items()})
    for name in case['removed']:after.pop(name)
    def index(image):
        return graph.TypeIndex({r['id']: dict(r, node=E.fromstring(r['xml'])) for r in data['records']}, image)
    source, target = index(before), index(after)
    return source, target, reference_request(target, source)


class PlanPredefinedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved = json.loads((Path(__file__).parent / 'fixtures' / 'compiled_plan_predefined_references.json').read_text(encoding='utf-8'))
        cls.fixture = json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))

    def stage(self, case):
        return plan_stage(self.fixture, case)

    def test_native_and_compiled_plan_streams_prove_the_same_real_value_uuids(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                source, target, _ = self.stage(case)
                name = case['id'] + predefined.FAMILIES[case['kind']][1]
                for index in (source, target):
                    self.assertEqual(predefined.read(index.image[name], case['kind']), {'First': case['value']})
                    self.assertEqual(index.facts(case['id']).object_id, case['id'])

    def test_named_value_empty_ref_and_complete_native_form_use_verified_types(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                _, target, request = self.stage(case)
                prefix = case['kind'] + '.' + case['name']
                type_id, owner = target.reference('cfg:' + case['kind'] + 'Ref.' + case['name'])
                self.assertEqual(owner, case['id'])
                self.assertEqual(references.resolve_values(case['form_xml'], request),
                                 {prefix + '.First': (type_id, case['value']), prefix + '.EmptyRef': (type_id, s.ZERO)})
                parent = self.fixture['form_owner_id']
                definition = s.Parser(target.image[parent].decode('utf-8-sig')).documents()[0]
                compiled.validate_form_interface(case['form_xml'], definition, 'Catalog',
                    target.image[self.fixture['form_id'] + '.0'], request)

    def test_plan_dependencies_are_added_and_removed_as_owner_objects(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                _, target, request = self.stage(case)
                parent = self.fixture['form_owner_id']
                result = references.form_relations(case['form_xml'], request, parent, {})
                self.assertEqual(s.metadata_relations(result), {parent: 1, case['id']: 1})
                # This form is the source of the next edit, which removes the value.
                request['_source_types'] = target
                result = references.form_relations('<Form/>', request, parent, s.metadata_relations(result),
                                                   target.image[self.fixture['form_id'] + '.0'])
                self.assertEqual(s.metadata_relations(result), {parent: 1})

    def test_plan_selects_native_metadata_uuids_using_schema_class_aliases(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                _, target, request = self.stage(case)
                result = references.plan(dict(request, xml=case['form_xml']))
                parent = target.facts(self.fixture['form_owner_id'])
                self.assertCountEqual(result['objects'], [dict(object_id=case['id'], name=case['name']),
                                                          dict(object_id=parent.object_id, name=parent.name)])
                self.assertEqual(identifiers.class_id(case['kind']),
                                 identifiers.class_id(graph.metadata_structure.profile(case['kind'])['runtime_name']))
        with self.assertRaisesRegex(ValueError, 'Unknown metadata class'):
            identifiers.class_id('UnknownPlanClass')

    def test_current_version_storage_resolves_all_plan_families(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                _, target, request = self.stage(case)
                owner = case['id']; name = owner + predefined.FAMILIES[case['kind']][1]
                objects = metadata_context.context_objects(request['context']); docs = objects[owner]; a = s.atom
                docs[0][11] = [a(1), a(name, True), a(s.ZERO)]
                metadata = s.text_bytes(docs); body = s.compress(target.image[owner]); stream = s.compress(target.image[name])
                digest = lambda value: a(hashlib.sha1(value).hexdigest(), True)
                storage = s.storage([metadata, body, stream], s.text_bytes([[a(0), a(1), a(owner),
                    digest(metadata), digest(body), a(1), a(name, True), digest(stream)]]))
                context = s.storage([s.text_bytes(row) for row in objects.values()], s.text_bytes([[a(0)]]))
                source_request = dict(context=base64.b64encode(context).decode(), platform='8.5.1.1529')
                self.assertEqual(references.resolve_values(case['form_xml'], source_request, storage),
                                 references.resolve_values(case['form_xml'], request))

    def test_calculation_values_validate_the_complete_form_using_one_version_index(self):
        case=next(row for row in self.fixture['cases'] if row['kind']=='ChartOfCalculationTypes')
        _,target,request=self.stage(case)
        owner=case['id'];name=owner+'.2';unselected=owner+'.0'
        a=s.atom;objects=metadata_context.context_objects(request['context']);docs=objects[owner]
        docs[0][11]=[a(2),a(name,True),a(s.ZERO),a(unselected,True),a(s.ZERO)]
        meta=s.text_bytes(docs);body=s.compress(target.image[owner]);stream=s.compress(target.image[name])
        unrelated=b'Only a selected stream should be inflated.'
        digest=lambda value:a(hashlib.sha1(value).hexdigest(),True)
        def version(packed_body=body):
            return s.storage([meta,packed_body,stream,unrelated],s.text_bytes([[a(0),a(1),a(owner),
                digest(meta),digest(packed_body),a(2),a(name,True),digest(stream),a(unselected,True),digest(unrelated)]]))
        def source_request(storage):
            context=s.storage([s.text_bytes(row) for row in objects.values()],s.text_bytes([[a(0)]]))
            return dict(context=base64.b64encode(context).decode(),platform='8.5.1.1529',storage=base64.b64encode(storage).decode())

        parent=self.fixture['form_owner_id']
        definition=s.Parser(target.image[parent].decode('utf-8-sig')).documents()[0]
        raw=target.image[self.fixture['form_id']+'.0']
        with mock.patch.object(external_data,'records',wraps=external_data.records) as index:
            compiled.validate_form_interface(case['form_xml'],definition,'Catalog',raw,source_request(version()))
        self.assertEqual(index.call_count,1)
        result=references.form_relations(case['form_xml'],source_request(version()),parent,{},storage=version())
        self.assertEqual(s.metadata_relations(result),{parent:1,owner:1})
        result=references.form_relations('<Form/>',source_request(version()),parent,s.metadata_relations(result),raw,version())
        self.assertEqual(s.metadata_relations(result),{parent:1})

        generated={alias:pair[0] for alias,pair in target.aliases.items()
            if pair[1]==owner and alias.endswith('.'+case['name'])}
        self.assertEqual(len(generated),11)
        self.assertEqual(metadata_type_references.resolve_required(generated,source_request(version())),generated)

        for bad in ('shape','identity','duplicate'):
            modified=s.Parser(target.image[owner].decode('utf-8-sig')).documents()
            if bad=='shape':modified[0][1][0]=a(99)
            elif bad=='identity':modified[0][1][1][1][2]=a('OtherPlan',True)
            else:modified[0][1][4]=a(s.val(modified[0][1][2]))
            corrupt=version(s.compress(s.native_body_bytes(modified)))
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'layout|identity|UUID'):
                references.resolve_values(case['form_xml'],source_request(corrupt),corrupt)
        stored=version()
        docs[0][11][2]=a('99999999-9999-4999-8999-999999999999')
        with self.assertRaisesRegex(ValueError,'external versions/context mismatch'):
            references.resolve_values(case['form_xml'],source_request(stored),stored)

    def test_missing_values_and_mismatched_form_value_uuids_are_rejected(self):
        for case in self.fixture['cases']:
            with self.subTest(kind=case['kind']):
                _, target, request = self.stage(case)
                with self.assertRaisesRegex(ValueError, 'predefined value is missing'):
                    references.resolve_values(case['form_xml'].replace('.First', '.Missing'), request)
                name = case['id'] + predefined.FAMILIES[case['kind']][1]
                target.image[name] = target.image[name].replace(case['value'].encode(), b'99999999-9999-4999-8999-999999999999')
                parent = self.fixture['form_owner_id']
                definition = s.Parser(target.image[parent].decode('utf-8-sig')).documents()[0]
                with self.assertRaisesRegex(ValueError, 'missing declared native reference identities'):
                    compiled.validate_form_interface(case['form_xml'], definition, 'Catalog',
                        target.image[self.fixture['form_id'] + '.0'], request)

    def test_real_characteristic_column_ids_and_calculation_root_extension_are_validated(self):
        for case in self.fixture['cases']:
            source, _, _ = self.stage(case)
            name = case['id'] + predefined.FAMILIES[case['kind']][1]
            docs = s.Parser(source.image[name].decode('utf-8-sig')).documents()
            if case['kind'] == 'ChartOfCharacteristicTypes':
                self.assertEqual(s.val(docs[0][1][1][1][0]), '1')
                docs[0][1][1][1][0] = s.atom(0)
            elif case['kind'] == 'ChartOfCalculationTypes':
                self.assertEqual(s.render(docs[0][3]), '{0,0}')
                docs[0][3][0] = s.atom(1)
            else:continue
            with self.subTest(kind=case['kind']), self.assertRaises(ValueError):
                predefined.read(s.native_body_bytes(docs), case['kind'])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_zero_subkonto_prepares_complete_and_addressed_account_changes(self):
        from crs_tools.exports import configuration_export
        from crs_tools.changes import xml_compare
        from crs_tools.changes import zero_subkonto_predefined as zero
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import context

        model = CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        source = self.fixture['zero_dimension_native']
        owner = source['id']
        kind = 'ChartOfAccounts'
        record = next(row for row in self.fixture['records'] if row['id'] == owner)
        relative = 'ChartsOfAccounts/' + record['name']
        name = relative + '/Ext/Predefined.xml'
        declaration = model.working/(relative + '.xml')
        path = model.working/name
        q = configuration_export.Q
        document = E.Element(q+'MetaDataObject', version='2.21')
        document.append(E.fromstring(record['xml']))
        properties = document[0].find(q+'Properties')
        properties.find(q+'ExtDimensionTypes').text = None
        properties.find(q+'MaxExtDimensionCount').text = '0'
        resource = f'''<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef"
            xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
            xsi:type="ChartOfAccountsPredefinedItems" version="2.21">
            <Item id="{source['value']}"><Name>First</Name><Code>1</Code><Description>First</Description>
                <AccountType>Active</AccountType><OffBalance>false</OffBalance><Order/><AccountingFlags/>
            </Item></PredefinedData>'''.encode('utf-8')
        path.parent.mkdir(parents=True)
        declaration.write_bytes(E.tostring(document, encoding='utf-8', xml_declaration=True))
        path.write_bytes(resource)
        model.register_root_child(kind, record['name'])

        dto, packet = model.prepare_and_advance(direct_cache=True)
        self.assertIn(owner, dto['new_ids'])
        key = owner + zero.SUFFIX
        self.assertEqual(predefined.read(packet[owner][2][key], kind), {'First':source['value']})
        self.assertTrue(all(s.render(cell) == zero.UNDEFINED
                            for _, _, _, cell in predefined.account_dimension_cells(packet[owner][2][key])))
        previous = model.image.copy()
        edited = resource.replace(b'<Description>First</Description>', b'<Description>Updated account</Description>')
        path.write_bytes(edited)

        harness = model.fixture.case
        harness.working = model.working
        harness.image = previous
        harness.data.update(context=context(model.objects), repository_version=model.state['repository_version'])
        addressed = packet_objects(model.fixture.prepare_addressed(owner, [path], set()))
        dto, complete = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'], [owner])
        self.assertEqual(set(addressed), {owner})
        for packet in (addressed, complete):
            self.assertEqual(packet[owner][1], previous[owner])
            self.assertEqual(set(packet[owner][2]), {key})
            body = packet[owner][2][key]
            self.assertEqual(predefined.read(body, kind), {'First':source['value']})
            self.assertIn(b'Updated account', body)
            self.assertTrue(all(s.render(cell) == zero.UNDEFINED
                                for _, _, _, cell in predefined.account_dimension_cells(body)))
        baseline = Path(model.basis['baseline_directory'])/name
        self.assertTrue(xml_compare.file_equal(name, edited, baseline.read_bytes()))

        empty = edited.partition(b'<Item ')[0] + b'</PredefinedData>'
        path.write_bytes(empty)
        previous = model.image.copy()
        harness.image = previous
        harness.data.update(context=context(model.objects), repository_version=model.state['repository_version'])
        addressed = packet_objects(model.fixture.prepare_addressed(owner, [path], set()))
        dto, complete = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'], [owner])
        self.assertEqual(set(addressed), {owner})
        for packet in (addressed, complete):
            self.assertEqual(packet[owner][1], previous[owner])
            self.assertEqual(set(packet[owner][2]), {key})
            self.assertFalse(predefined.read(packet[owner][2][key], kind))

    def test_zero_dimension_account_stream_is_readable_despite_compiler_export_limitation(self):
        case = self.fixture['zero_dimension_native']
        self.assertEqual(predefined.read(base64.b64decode(case['raw']), 'ChartOfAccounts'), {'First': case['value']})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_account_with_subkonto_prepares_from_designer_xml(self):
        self.check_account_with_subkonto()

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_predefined_account_and_subkonto_flags_keep_independent_values(self):
        self.check_account_with_subkonto(('FlagBool', 'FlagNumber'))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_cf_rebinds_unchanged_account_xml_from_a_predefined_value(self):
        model,paths,chart,provider=self.check_account_with_subkonto(('FlagBool','FlagNumber'))
        owner,context=chart['id'],provider['id']
        account_stream,provider_stream=owner+'.9',context+'.7'
        original=model.image.copy()
        account=paths['ChartOfAccounts']
        saved_xml=account.read_bytes()
        path=paths['ChartOfCharacteristicTypes']
        old=provider['value']
        replacement='7ebbfa98-40cc-477c-8875-028fa425c3b4'
        resource=path.read_bytes()
        self.assertIn(old.encode(),resource)
        path.write_bytes(resource.replace(old.encode(),replacement.encode()))
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-subkonto-resource')
        self.assertCountEqual(dto['changed_ids'],(context,owner))
        self.assertEqual(set(packet[owner][2]),{account_stream})
        self.assertEqual(set(packet[context][2]),{provider_stream})
        self.assertEqual(account.read_bytes(),saved_xml)
        account_rows=predefined.account_dimension_values(packet[owner][2][account_stream])
        self.assertEqual(predefined.read(packet[context][2][provider_stream],'ChartOfCharacteristicTypes'),{'First':replacement})
        self.assertEqual(account_rows[s.ZERO,chart['value'],'First'],((replacement,False),))
        self.assertEqual(model.image.keys(),original.keys())
        for name,raw in original.items():
            if name not in {account_stream,provider_stream,'versions'}:
                self.assertEqual(model.image[name],raw,name)
        path.unlink()
        with self.assertRaisesRegex(ValueError,'Predefined account retains a deleted subkonto name'):
            model.prepare_and_advance(direct_cache=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_cf_projects_retained_subkonto_names(self):
        model,paths,chart,provider=self.check_account_with_subkonto(('FlagBool','FlagNumber'))
        owner,provider_id=chart['id'],provider['id']
        account_key,provider_key=owner+'.9',provider_id+'.7'
        account,provider_xml=paths[chart['kind']],paths[provider['kind']]
        original_stream=model.image[account_key]
        links=predefined.account_dimension_values(original_stream)
        name='First'
        for edit,new_name in ((False,'Renamed'),(True,'RenamedAgain')):
            with self.subTest(edit=edit):
                raw=provider_xml.read_bytes()
                old_tag=f'<Name>{name}</Name>'.encode()
                self.assertIn(old_tag,raw)
                provider_xml.write_bytes(raw.replace(old_tag,f'<Name>{new_name}</Name>'.encode()))
                source=account.read_bytes()
                old_ref=f'{provider["kind"]}.{provider["name"]}.{name}'.encode()
                self.assertIn(old_ref,source)
                if edit:
                    changed=source.replace(b'<Description>First</Description>',b'<Description>Edited</Description>')
                    self.assertNotEqual(changed,source)
                    source=changed
                    account.write_bytes(source)
                _,packet=model.prepare_and_advance(direct_cache=True)
                expected={provider_id:{provider_key}}
                if edit:
                    expected[owner]={account_key}
                self.assertEqual({oid:set(row[2]) for oid,row in packet.items()},expected)
                self.assertEqual(predefined.account_dimension_values(model.image[account_key]),links)
                if not edit:
                    self.assertEqual(model.image[account_key],original_stream)
                self.assertIn(f'{provider["kind"]}.{provider["name"]}.{new_name}'.encode(),account.read_bytes())
                name=new_name

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_and_addressed_cf_project_retained_subkonto_names(self):
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import context,snapshot

        model,paths,chart,provider=self.check_account_with_subkonto(('FlagBool','FlagNumber'))
        owner,provider_id=chart['id'],provider['id']
        account_key,provider_key=owner+'.9',provider_id+'.7'
        account_path,provider_path=(paths[kind].relative_to(model.working) for kind in (chart['kind'],provider['kind']))
        sparse=model.working.with_name('sparse')
        settings=dict(cache_directory=str(model.cache.directory),executable=model.executable)
        state,_=model.cache.load_state()
        basis=repository_baseline.run(dict(settings,mode='initialize',generation=state['generation'],allow_partial=True,
                                            working_directory=str(sparse)))
        options=dict(settings,baseline_id=basis['baseline_id'],object_ids=[owner,provider_id])
        repository_baseline.run(dict(options,mode='materialize'))
        account,provider_xml=sparse/account_path,sparse/provider_path
        before=provider_xml.read_bytes()
        target=before.replace(b'<Name>First</Name>',b'<Name>Renamed</Name>')
        self.assertNotEqual(target,before)
        provider_xml.write_bytes(target)
        before=account.read_bytes()
        submitted=before.replace(b'<Description>First</Description>',b'<Description>Edited</Description>')
        self.assertNotEqual(submitted,before)
        account.write_bytes(submitted)
        compiled=repository_baseline.run(dict(options,mode='compile_partial',
                                              output_directory=str(sparse.with_name('compiled-subkonto'))))
        self.assertCountEqual(compiled['changed_records'],(account_key,provider_key))
        self.assertIn(account_path.as_posix(),compiled['projected_reference_files'])
        self.assertEqual(account.read_bytes(),submitted)
        snapshots={oid:snapshot(oid,docs,model.image[oid],
            {s.val(name):model.image[s.val(name)] for name in docs[0][11][1::2]}) for oid,docs in model.objects.items()}
        review=Path(compiled['review_file'])
        request=dict(cache_directory=settings['cache_directory'],compilation_directory=str(review.parent),
                     review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
                     platform=state['platform'],repository_version=state['repository_version'],
                     repository_version_after=state['repository_version'],context=context(model.objects),snapshots=snapshots)
        partial=packet_objects(partial_preparation.prepare(request))

        harness=model.fixture.case
        harness.working=sparse
        harness.image=model.image
        harness.data.update(context=context(model.objects),repository_version=state['repository_version'])
        addressed=packet_objects(model.fixture.prepare_addressed(provider_id,[provider_xml,account],set()))
        links=predefined.account_dimension_values(model.image[account_key])
        for packet in (partial,addressed):
            self.assertEqual({oid:set(row[2]) for oid,row in packet.items()},{provider_id:{provider_key},owner:{account_key}})
            self.assertEqual(predefined.account_dimension_values(packet[owner][2][account_key]),links)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_cf_infers_unmaterialized_account_subkonto_rebinding(self):
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.build import partial_preparation
        from crs_tools.formats import xml_namespaces
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import context,snapshot

        model,paths,chart,provider=self.check_account_with_subkonto(('FlagBool','FlagNumber'))
        state,source=model.cache.load_state()
        owner,context_id=chart['id'],provider['id']
        account_stream,provider_stream=owner+'.9',context_id+'.7'
        work=model.fixture.case.work
        sparse=work/'sparse-subkonto'
        options=dict(cache_directory=str(model.cache.directory))
        basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,generation=state['generation'],
                                            working_directory=str(sparse),executable=model.executable,**options))
        options['baseline_id']=basis['baseline_id']
        repository_baseline.run(dict(mode='materialize',object_ids=[context_id],**options))
        account_path=paths['ChartOfAccounts'].relative_to(model.working)
        provider_path=paths['ChartOfCharacteristicTypes'].relative_to(model.working)
        self.assertFalse((sparse/account_path).exists())
        replacement='7ebbfa98-40cc-477c-8875-028fa425c3b4'
        old=provider['value'].encode()
        path=sparse/provider_path
        resource=path.read_bytes()
        self.assertIn(old,resource)
        path.write_bytes(resource.replace(old,replacement.encode()))
        plan=repository_baseline.run(dict(mode='plan_partial',**options))
        self.assertCountEqual(plan['object_ids'],(context_id,owner))
        self.assertCountEqual(plan['external_snapshot_ids'],(context_id,owner))
        explicit=repository_baseline.run(dict(mode='plan_partial',object_ids=[context_id],**options))
        self.assertEqual(explicit['object_ids'],plan['object_ids'])
        compiled=repository_baseline.run(dict(mode='compile_partial',executable=model.executable,object_ids=[context_id],
            output_directory=str(work/'compiled-subkonto'),**options))
        self.assertCountEqual(compiled['changed_records'],(account_stream,provider_stream))
        self.assertFalse((sparse/account_path).exists())
        account_bytes=(Path(basis['manifest_file']).parent/'xml'/account_path).read_bytes()
        review_file=Path(compiled['review_file'])
        self.assertEqual((review_file.parent/'submitted'/account_path).read_bytes(),account_bytes)
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(before.keys(),after.keys())
        for key in before.keys()-{account_stream,provider_stream,'versions'}:
            self.assertEqual(before[key],after[key],key)

        snapshots={oid:snapshot(oid,docs,model.image[oid],
            {s.val(name):model.image[s.val(name)] for name in docs[0][11][1::2]}) for oid,docs in model.objects.items()}
        request=dict(cache_directory=options['cache_directory'],compilation_directory=str(review_file.parent),
            review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],
            repository_version_after=state['repository_version'],context=context(model.objects),snapshots=snapshots)
        dto=partial_preparation.prepare(request)
        self.assertCountEqual(dto['changed_ids'],(context_id,owner))
        packet=packet_objects(dto)
        self.assertEqual(set(packet[owner][2]),{account_stream})
        self.assertEqual(set(packet[context_id][2]),{provider_stream})
        rows=predefined.account_dimension_values(packet[owner][2][account_stream])
        self.assertEqual(rows[s.ZERO,chart['value'],'First'],((replacement,False),))
        saved_review=review_file.read_bytes()
        tampered=json.loads(saved_review)
        tampered['retargeted_values']['streams'].clear()
        review_file.write_text(json.dumps(tampered),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'predefined reference proof changed'):
            partial_preparation.prepare(dict(request,review_sha256=repository_cache.digest(review_file.read_bytes())))
        review_file.write_bytes(saved_review)
        provider_xml=path.read_text(encoding='utf-8-sig')
        empty_provider,provider_scopes=xml_namespaces.parse(provider_xml)
        empty_provider[:]=[]
        path.write_bytes(xml_namespaces.render(empty_provider,provider_xml,provider_scopes).encode('utf-8'))
        with self.assertRaisesRegex(ValueError,'Predefined account retains a deleted subkonto name'):
            repository_baseline.run(dict(mode='plan_partial',**options))
        repository_baseline.run(dict(mode='materialize',object_ids=[owner],**options))
        account=sparse/account_path
        raw=account.read_text(encoding='utf-8-sig')
        document,scopes=xml_namespaces.parse(raw)
        item=document[0]
        item.remove(item.find('{*}ExtDimensionTypes'))
        account.write_bytes(xml_namespaces.render(document,raw,scopes).encode('utf-8'))
        cleared=repository_baseline.run(dict(mode='compile_partial',executable=model.executable,
            output_directory=str(work/'cleared-subkonto'),**options))
        self.assertCountEqual(cleared['changed_records'],(account_stream,provider_stream))
        dto=partial_preparation.prepare(dict(request,compilation_directory=str(Path(cleared['review_file']).parent),
                                             review_sha256=cleared['review_sha256']))
        self.assertCountEqual(dto['changed_ids'],(context_id,owner))
        cleared_packet=packet_objects(dto)
        self.assertFalse(predefined.read(cleared_packet[context_id][2][provider_stream],'ChartOfCharacteristicTypes'))
        cleared_rows=predefined.account_dimension_values(cleared_packet[owner][2][account_stream])
        self.assertEqual(cleared_rows[s.ZERO,chart['value'],'First'],())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_addressed_predefined_edit_includes_unchanged_account_subkonto(self):
        from crs_tools.formats import xml_namespaces
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import context

        model,paths,chart,provider=self.check_account_with_subkonto(('FlagBool','FlagNumber'))
        owner,provider_id=chart['id'],provider['id']
        account_stream,provider_stream=owner+'.9',provider_id+'.7'
        account,path=paths[chart['kind']],paths[provider['kind']]
        harness=model.fixture.case
        harness.working=model.working
        harness.image=model.image
        harness.data.update(context=context(model.objects),repository_version=model.state['repository_version'])
        initial_account=account.read_bytes()
        original=path.read_bytes()
        replacement='7ebbfa98-40cc-477c-8875-028fa425c3b4'
        path.write_bytes(original.replace(provider['value'].encode(),replacement.encode()))

        dto=model.fixture.prepare_addressed(provider_id,[path],set())
        self.assertCountEqual(dto['changed_ids'],(provider_id,owner))
        packet=packet_objects(dto)
        self.assertEqual(set(packet[owner][2]),{account_stream})
        self.assertEqual(set(packet[provider_id][2]),{provider_stream})
        self.assertEqual(packet[owner][1],model.image[owner])
        self.assertEqual(packet[provider_id][1],model.image[provider_id])
        self.assertEqual(account.read_bytes(),initial_account)
        self.assertEqual(predefined.read(packet[provider_id][2][provider_stream],provider['kind']),{'First':replacement})
        rows=predefined.account_dimension_values(packet[owner][2][account_stream])
        self.assertEqual(rows[s.ZERO,chart['value'],'First'],((replacement,False),))
        self.assertEqual(dto['review']['retargeted_values']['streams'][account_stream],
                         [provider['kind']+'.'+provider['name']+'.First'])
        self.assertNotIn(model.module_key,dto['review']['compilation_context']['stream_names'])

        original=original.decode('utf-8-sig')
        document,scopes=xml_namespaces.parse(original)
        document[:]=[]
        path.write_bytes(xml_namespaces.render(document,original,scopes).encode('utf-8'))
        with self.assertRaisesRegex(ValueError,'Predefined account retains a deleted subkonto name'):
            model.fixture.prepare_addressed(provider_id,[path],set())

        original=initial_account.decode('utf-8-sig')
        document,scopes=xml_namespaces.parse(original)
        document[0].remove(document[0].find('{*}ExtDimensionTypes'))
        account.write_bytes(xml_namespaces.render(document,original,scopes).encode('utf-8'))
        declarations=[resource.parent.parent.with_suffix('.xml') for resource in (path,account)]
        cleared=model.fixture.prepare_addressed(provider_id,[path,account,*declarations],set())
        self.assertCountEqual(cleared['changed_ids'],(provider_id,owner))
        packet=packet_objects(cleared)
        self.assertFalse(predefined.read(packet[provider_id][2][provider_stream],provider['kind']))
        rows=predefined.account_dimension_values(packet[owner][2][account_stream])
        self.assertEqual(rows[s.ZERO,chart['value'],'First'],())

    def check_account_with_subkonto(self, flag_names=()):
        from crs_tools.exports import configuration_export
        from crs_tools.exports import object_xml_changes
        from crs_tools.changes import xml_compare
        from test_account_flag_forms import AccountFlagFormsTests
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import context

        model = CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        fixtures = {case['kind']:case for case in self.fixture['cases']}
        chart = fixtures['ChartOfAccounts']
        provider = fixtures['ChartOfCharacteristicTypes']
        q = configuration_export.Q
        qname = 'http://www.w3.org/2001/XMLSchema'
        prefix = ('<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" '
                  'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                  'xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:xs="'+qname+'" version="2.21" ')
        paths = {}
        for case in (chart, provider):
            kind = case['kind']
            row = next(row for row in self.fixture['records'] if row['id'] == case['id'])
            relative = Path(case['folder'])/row['name']
            path = model.working/relative/'Ext/Predefined.xml'
            path.parent.mkdir(parents=True)
            root = E.Element(q+'MetaDataObject', {'version':'2.21', 'xmlns:xs':qname})
            owner_node = E.fromstring(row['xml'])
            if kind == chart['kind'] and flag_names:
                AccountFlagFormsTests.setUpClass()
                fixture = next(row for row in AccountFlagFormsTests.cases['enabled']['records'] if row['kind'] == kind)
                source = E.fromstring(fixture['xml'])[0]
                children = owner_node.find(q+'ChildObjects')
                for tag in ('AccountingFlag', 'ExtDimensionAccountingFlag'):
                    by_name = {flag.findtext(q+'Properties/'+q+'Name'):flag
                               for flag in source.findall(q+'ChildObjects/'+q+tag)}
                    children.extend(by_name[name] for name in flag_names)
            root.append(owner_node)
            (model.working/relative.with_suffix('.xml')).write_bytes(E.tostring(root, encoding='utf-8'))
            paths[kind] = path
            model.register_root_child(kind, row['name'])

        account_path = paths[chart['kind']]
        def flags(scope, values):
            if not flag_names:
                return '<AccountingFlags/>'
            prefix = f'ChartOfAccounts.{chart["name"]}.{scope}.'
            rows = ''.join(f'<Flag ref="{prefix}{name}">{value}</Flag>' for name,value in zip(flag_names,values))
            return f'<AccountingFlags>{rows}</AccountingFlags>'

        item = '<Name>First</Name><Code>1</Code><Description>First</Description>'
        account_flags = flags('AccountingFlag', ('false','false'))
        initial = (prefix+'xsi:type="ChartOfAccountsPredefinedItems">'+f'<Item id="{chart["value"]}">'+item+
                   '<AccountType>Active</AccountType><OffBalance>false</OffBalance><Order/>'+account_flags+
                   '</Item></PredefinedData>')
        account_path.write_text(initial, encoding='utf-8')
        paths[provider['kind']].write_text(prefix+'xsi:type="PlanOfCharacteristicKindPredefinedItems">'+
            f'<Item id="{provider["value"]}">'+item+'<Type><v8:Type>xs:string</v8:Type>'
            '<v8:StringQualifiers><v8:Length>64</v8:Length><v8:AllowedLength>Variable</v8:AllowedLength>'
            '</v8:StringQualifiers></Type><IsFolder>false</IsFolder></Item></PredefinedData>', encoding='utf-8')
        dto, _ = model.prepare_and_advance(direct_cache=True)
        self.assertIn(chart['id'], dto['new_ids'])
        self.assertIn(provider['id'], dto['new_ids'])

        owner = chart['id']
        key = owner + predefined.FAMILIES[chart['kind']][1]
        old_image = model.image.copy()
        reference = f'{provider["kind"]}.{provider["name"]}.First'
        harness = model.fixture.case
        harness.working = model.working
        relative = account_path.relative_to(model.working)
        for turnover, other in (('true','false'), ('false','true')):
            with self.subTest(turnover=turnover):
                section = (f'<ExtDimensionTypes><ExtDimensionType name="{reference}"><Turnover>{turnover}</Turnover>'+
                           flags('ExtDimensionAccountingFlag', (other,turnover))+'</ExtDimensionType></ExtDimensionTypes>')
                resource = initial.replace(account_flags, flags('AccountingFlag', (turnover,other)))
                resource = resource.replace('</Item>', section+'</Item>')
                account_path.write_text(resource, encoding='utf-8')
                harness.image = model.image
                harness.data.update(context=context(model.objects), repository_version=model.state['repository_version'])
                addressed = packet_objects(model.fixture.prepare_addressed(owner, [account_path], set()))
                dto, full = model.prepare_and_advance(direct_cache=True)
                self.assertEqual(dto['changed_ids'], [owner])
                self.assertEqual(set(addressed), {owner})
                for packet in (addressed, full):
                    self.assertEqual(packet[owner][1], old_image[owner])
                    self.assertEqual(set(packet[owner][2]), {key})
                    self.assertIn(provider['value'].encode('ascii'), packet[owner][2][key])
                baseline = (Path(model.basis['baseline_directory'])/relative).read_bytes()
                self.assertTrue(xml_compare.file_equal(relative, baseline, resource.encode('utf-8')))
        plan = object_xml_changes.snapshot_context(owner, model.state['platform'], model.image[owner],
            model.objects[owner][0], {key:s.compress(model.image[key])})
        self.assertEqual(plan['predefined_resource_dependencies'], [provider['id']])
        self.assertEqual(model.image.keys(), old_image.keys())
        for name, raw in old_image.items():
            if name not in (key, 'versions'):
                self.assertEqual(model.image[name], raw, name)
        return model,paths,chart,provider

    def test_full_export_cannot_omit_nonempty_native_plan_assets(self):
        for case in self.fixture['cases']:
            source, _, _ = self.stage(case)
            record = dict(kind=case['kind'], path=case['folder']+'/'+case['name']+'.xml')
            filename = case['folder']+'/'+case['name']+'/Ext/Predefined.xml'
            with self.subTest(kind=case['kind']):
                with self.assertRaisesRegex(ValueError, 'omitted nonempty predefined data'):
                    ibcmd_backend.require_complete_export({k:v for k,v in source.image.items() if k==case['id']+predefined.FAMILIES[case['kind']][1]}, {case['id']: record}, {})
                ibcmd_backend.require_complete_export({k:v for k,v in source.image.items() if k==case['id']+predefined.FAMILIES[case['kind']][1]}, {case['id']: record}, {filename: b'present'})

    def test_missing_empty_predefined_asset_does_not_create_a_false_omission(self):
        case = next(row for row in self.fixture['cases'] if row['kind']=='ChartOfCharacteristicTypes')
        source, _, _ = self.stage(case)
        name = case['id']+'.7'; docs = s.Parser(source.image[name].decode('utf-8-sig')).documents()
        rows = docs[0][1][2]; root = rows[16][2]
        root[-2:] = [s.atom(0)]
        rows[-1] = s.atom(0)
        source.image[name] = s.native_body_bytes(docs)
        self.assertEqual(predefined.read(source.image[name], case['kind']), {})
        ibcmd_backend.require_complete_export({k:v for k,v in source.image.items() if k==case['id']+predefined.FAMILIES[case['kind']][1]},
            {case['id']: dict(kind=case['kind'], path=case['folder']+'/'+case['name']+'.xml')}, {})


if __name__ == '__main__':
    unittest.main()
