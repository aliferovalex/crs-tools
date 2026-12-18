"""Whole aggregate collections through addressed and partial preparation."""
import os
from pathlib import Path
import re
import unittest
import uuid
from unittest import mock

import test_object_resources as addressed
import test_partial_resources as partial
from crs_tools.metadata import native_resource_references
from crs_tools.changes import packet_builder
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class RegisterAggregateTests(unittest.TestCase):
    def setUp(self):
        self.resource = addressed.ObjectResourceTests()
        self.resource.setUp()
        self.addCleanup(self.resource.doCleanups)
        self.life = self.resource.life
        self.aggregate_id = str(uuid.uuid4())
        self.register_name = 'CRSAPI_TestAccumulationRegister'
        self.definition = f'AccumulationRegisters/{self.register_name}.xml'
        self.relative = self.definition[:-4] + '/Ext/Aggregates.xml'

    def xml(self, period='Month'):
        rows = ''
        if period is not None:
            selector = f'AccumulationRegister.{self.register_name}.Dimension.Key'
            rows = (f'<Aggregate id="{self.aggregate_id}"><Use>Always</Use><Periodicity>{period}</Periodicity>'
                    f'<Dimensions><Dimension ref="{selector}">true</Dimension></Dimensions></Aggregate>')
        return ('<AccumulationRegisterAggregates xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
                + rows + '</AccumulationRegisterAggregates>').encode('utf-8')

    def create(self, period='Month'):
        self.oid, definition = self.resource.add_object('AccumulationRegister', self.register_name, [])
        fixture = Path(__file__).parent / 'fixtures/ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml'
        raw = fixture.read_text(encoding='utf-8-sig')
        tree, _ = xml_namespaces.parse(raw)
        raw = raw.replace(tree[0].get('uuid'), self.oid, 1)
        dimension = tree.find('.//' + self.life.model.inline.q + 'Dimension')
        self.dimension_id = dimension.get('uuid')
        definition.write_text(raw, encoding='utf-8')
        self.key = self.oid + '.3'
        path = self.life.working / self.relative
        path.parent.mkdir(parents=True)
        path.write_bytes(self.xml(period))
        return self.life.prepare()

    def partial_basis(self, created):
        self.life.promote_locally(created)
        self.case = partial.PartialResourceFamilyTests()
        self.case.life = self.life
        self.case.initialize(self.oid)
        return self.case.working / self.relative

    def assert_stream(self, result, *, dimension=None, empty=False):
        _, _, streams = packet_objects(result)[self.oid]
        self.assertEqual(set(streams), {self.key})
        observed = set()
        dimensions = native_resource_references.aggregates(streams[self.key], aggregate_ids=observed)
        self.assertEqual(dimensions, set() if empty else {dimension or self.dimension_id})
        self.assertEqual(observed, set() if empty else {self.aggregate_id})

    def rename_dimension(self,declaration,old,new):
        source=declaration.read_bytes()
        pattern=rb'<((?:\w+:)?Name)>'+old.encode()+rb'</\1>'
        renamed=re.sub(pattern,rb'<\1>'+new.encode()+rb'</\1>',source,count=1)
        self.assertNotEqual(renamed,source)
        declaration.write_bytes(renamed)

    def test_addressed_aggregate_change_uses_the_whole_file(self):
        self.life.promote_locally(self.create())
        self.resource.source_resource(self.oid, {self.key})
        path = self.life.working / self.relative
        self.assertTrue(xml_compare.file_equal(self.relative, path.read_bytes(), self.xml()))
        path.write_bytes(self.xml('Quarter'))
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [self.oid])
        self.assertEqual(packet_objects(result)[self.oid][1], self.life.model.image[self.oid])
        self.assert_stream(result)

    def test_addressed_aggregate_can_be_changed_with_the_register_help(self):
        self.life.promote_locally(self.create())
        self.resource.source_resource(self.oid, {self.key})
        path = self.life.working / self.relative
        path.write_bytes(self.xml('Quarter'))
        help_index = path.with_name('Help.xml')
        help_index.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page = help_index.with_suffix('') / 'ru.html'
        page.parent.mkdir()
        page.write_bytes(b'<html><body>Aggregate usage</body></html>')
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [self.oid])
        self.assertEqual(set(packet_objects(result)[self.oid][2]), {self.key, self.oid + '.0'})
        self.assertIn(page.relative_to(self.life.working).as_posix(), result['target_files'])

    def test_addressed_aggregate_period_edit_uses_the_retained_dimension_uuid(self):
        self.life.promote_locally(self.create())
        self.resource.source_resource(self.oid, {self.key})
        declaration=self.life.working/self.definition
        self.rename_dimension(declaration,'Key','RenamedKey')
        path=self.life.working/self.relative
        retained=self.life.prepare()
        self.assertNotIn(self.key,packet_objects(retained)[self.oid][2])
        path.write_bytes(self.xml('Quarter'))
        result=self.life.prepare()
        self.assert_stream(result)
        expected=self.xml('Quarter').replace(b'.Dimension.Key"',b'.Dimension.RenamedKey"')
        self.assertTrue(xml_compare.file_equal(self.relative,result['target_files'][self.relative],expected))
        self.assertEqual(path.read_bytes(),self.xml('Quarter'))

    def test_partial_aggregate_dimension_rename_keeps_stream_and_independent_edit(self):
        path=self.partial_basis(self.create())
        declaration=self.case.working/self.definition
        self.rename_dimension(declaration,'Key','RenamedKey')
        path.write_bytes(self.xml())
        result,compiled=self.case.prepare(compiler='ibcmd-bootstrap-inline')
        self.assertEqual(compiled['changed_records'],[self.oid])
        self.assertNotIn(self.key,packet_objects(result)[self.oid][2])
        self.case.advance(result,compiled)
        expected=self.xml().replace(b'.Dimension.Key"',b'.Dimension.RenamedKey"')
        self.assertTrue(xml_compare.file_equal(self.relative,path.read_bytes(),expected))
        self.rename_dimension(declaration,'RenamedKey','FinalKey')
        submitted=self.xml('Quarter').replace(b'.Dimension.Key"',b'.Dimension.RenamedKey"')
        path.write_bytes(submitted)
        result,compiled=self.case.prepare()
        self.assertEqual(set(compiled['changed_records']),{self.oid,self.key})
        self.assert_stream(result)
        self.assertEqual(path.read_bytes(),submitted)

    def test_complete_aggregate_dimension_rename_keeps_stream_and_independent_edit(self):
        from crs_tools.formats import cf_records
        from crs_tools.repository import metadata_context
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from test_configuration_commit import CompleteStandaloneTests

        self.partial_basis(self.create())
        model=CompleteStandaloneTests()
        model.cache=self.case.cache
        model.executable=self.life.request['executable']
        model.objects=metadata_context.context_objects(self.case.ctx)
        state,source=model.cache.load_state()
        old_version=repository_cache.versions(cf_records.read_records(source,{'versions'})['versions'])[self.key]
        model.basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(model.cache.directory),
            generation=state['generation'],executable=model.executable,
            working_directory=str(self.life.case.work/'complete-aggregates-working')))
        model.working=Path(model.basis['working_directory'])
        declaration=model.working/self.definition
        resource=model.working/self.relative
        native_before=self.life.model.image[self.key]
        old='Key'
        for edit,new in ((False,'RenamedKey'),(True,'FinalKey')):
            with self.subTest(edit=edit):
                self.rename_dimension(declaration,old,new)
                saved=resource.read_bytes()
                if edit:
                    self.assertIn(b'>Month<',saved)
                    resource.write_bytes(saved.replace(b'>Month<',b'>Quarter<'))
                dto,packet=model.prepare_and_advance(direct_cache=True)
                self.assertEqual(set(packet),{self.oid})
                self.assertIn(self.relative,dto['projected_reference_files'])
                if edit:
                    self.assert_stream(dto)
                else:
                    self.assertNotIn(self.key,packet[self.oid][2])
                    self.assertEqual(model.image[self.key],native_before)
                expected=self.xml('Quarter' if edit else 'Month').replace(b'.Dimension.Key"',f'.Dimension.{new}"'.encode())
                self.assertTrue(xml_compare.file_equal(self.relative,resource.read_bytes(),expected))
                version=repository_cache.versions(model.image['versions'])[self.key]
                if edit:
                    self.assertNotEqual(version,old_version)
                else:
                    self.assertEqual(version,old_version)
                old=new

    def test_partial_clear_keeps_the_empty_native_table_and_promotes(self):
        path = self.partial_basis(self.create())
        self.assertEqual(self.case.coverage['entries'][self.key]['outputs'], [self.relative])
        path.write_bytes(self.xml(None))
        result, compiled = self.case.prepare()
        self.assert_stream(result, empty=True)
        self.assertEqual(compiled['changed_records'], [self.key])
        self.case.advance(result, compiled)
        self.assertEqual(self.case.coverage['entries'][self.key]['outputs'], [self.relative])
        self.assertEqual(path.read_bytes(), self.xml(None))

    def test_partial_unchanged_aggregate_rebinds_a_replaced_dimension(self):
        path = self.partial_basis(self.create())
        declaration = self.case.working / self.definition
        source = declaration.read_bytes()
        replacement = str(uuid.uuid4())
        declaration.write_bytes(source.replace(self.dimension_id.encode(), replacement.encode()))
        self.native_preserved = {self.relative: path.read_bytes()}
        result, compiled = self.case.prepare(stored=True)
        self.assert_stream(result, dimension=replacement)
        self.assertEqual(set(compiled['changed_records']), {self.key, self.oid})
        self.case.advance(result, compiled)

    def test_retained_aggregate_blocks_an_unaccompanied_dimension_replacement(self):
        self.life.promote_locally(self.create())
        self.resource.source_resource(self.oid, set())
        declaration = self.life.working / self.definition
        declaration.write_bytes(declaration.read_bytes().replace(self.dimension_id.encode(), str(uuid.uuid4()).encode()))
        with mock.patch.object(packet_builder, 'assemble', side_effect=AssertionError('Unresolved aggregate reached packet')):
            with self.assertRaisesRegex(ValueError, 'references deleted metadata'):
                self.life.prepare()

    def test_partial_refills_an_initially_unrepresented_empty_aggregate_table(self):
        self.refill()

    def test_partial_refills_an_empty_table_with_a_retired_dimension_column(self):
        self.refill(historical_dimension=True)

    def refill(self, *, historical_dimension=False):
        path = self.partial_basis(self.create(None))
        self.assertEqual(self.case.coverage['entries'][self.key]['outputs'], [])
        self.assertFalse(path.exists())
        dimension = self.dimension_id
        if historical_dimension:
            declaration = self.case.working / self.definition
            dimension = str(uuid.uuid4())
            declaration.write_bytes(declaration.read_bytes().replace(self.dimension_id.encode(), dimension.encode()))
            result, compiled = self.case.prepare(compiler='ibcmd-bootstrap-inline')
            self.assertEqual(compiled['changed_records'], [self.oid])
            self.assertNotIn(self.key, packet_objects(result)[self.oid][2])
            self.case.advance(result, compiled)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.xml())
        result, compiled = self.case.prepare(stored=True)
        self.assert_stream(result, dimension=dimension)
        self.assertEqual(compiled['changed_records'], [self.key])
        self.case.advance(result, compiled)
        self.assertEqual(self.case.coverage['entries'][self.key]['outputs'], [self.relative])
