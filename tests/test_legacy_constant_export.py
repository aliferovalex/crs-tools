"""Verify whole legacy constant reads and packet preparation with ibcmd-rs."""

import os
import re
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from crs_tools.build import configuration_commit
from crs_tools.exports import export_coverage
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.exports import legacy_constant_export
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_targets
from crs_tools.changes import metadata_type_references
from crs_tools.exports import module_asset_export
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_references
from crs_tools.changes import packet_builder
from crs_tools.workspace import repository_baseline
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
import test_partial_resources as fixtures
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CompositeConstantTests(unittest.TestCase):
    def test_reads_mixed_constant_from_verified_native_cf(self):
        self.verify_compound_constant('boolean', '{"B"}')

    def test_reads_mixed_constant_with_qualified_string(self):
        self.verify_compound_constant('string', '{"S",9,0}',
            '<v8:StringQualifiers><v8:Length>9</v8:Length><v8:AllowedLength>Fixed</v8:AllowedLength></v8:StringQualifiers>')

    def test_reads_mixed_constant_with_several_primitives(self):
        self.verify_compound_constant('boolean', '{"B"},{"S",9,0}',
            '<v8:StringQualifiers><v8:Length>9</v8:Length><v8:AllowedLength>Fixed</v8:AllowedLength></v8:StringQualifiers>',
            second_primitive='string')

    def test_reads_constant_with_only_primitive_alternatives(self):
        self.verify_compound_constant('boolean', '{"B"},{"S",9,0}',
            '<v8:StringQualifiers><v8:Length>9</v8:Length><v8:AllowedLength>Fixed</v8:AllowedLength></v8:StringQualifiers>',
            second_primitive='string',reference_kinds=())

    def test_reads_constant_combining_boolean_and_catalog_reference(self):
        self.verify_compound_constant('boolean','{"B"}',reference_kinds=('Catalog',))

    def test_reads_constant_combining_direct_references_and_a_type_set(self):
        self.verify_compound_constant('boolean','{"B"}',reference_kinds=('Catalog','Document','DefinedType'))

    def test_reads_constant_with_only_reference_alternatives(self):
        self.verify_compound_constant(None,'',reference_kinds=('Catalog','Document','DefinedType'))

    def verify_compound_constant(self,primitive,native_primitive,qualifiers='',*,second_primitive=None,
                                 reference_kinds=('DefinedType',)):
        from test_defined_types import DefinedTypePreparationTests, TYPE_ALIAS, TYPE_NAME
        from test_web_services import register
        from crs_tools.metadata import native_object_reader

        with TemporaryDirectory() as temporary:
            folder=Path(temporary)
            source=folder/'sources'
            fixture=Path(__file__).with_name('fixtures')/'ibcmd_document/baseline'
            shutil.copytree(fixture,source,ignore=shutil.ignore_patterns('ConfigDumpInfo.xml'))
            defined='12345678-71a8-4001-80a3-817362514020'
            type_id=('01010101-a63a-4b80-8101-7c84db010101' if second_primitive
                     else 'eeeeeeee-82e4-48b0-8eee-29d52beeeeee')
            value_id='12345678-71a8-4001-80a3-817362514021'
            reference_xml=[]
            reference_ids=[]
            for offset,kind in enumerate(reference_kinds):
                identity=type_id[:-1]+format(offset,'x')
                reference_ids.append(identity)
                if kind=='DefinedType':
                    provider=source/'DefinedTypes'/(TYPE_NAME+'.xml')
                    provider.parent.mkdir()
                    provider.write_bytes(DefinedTypePreparationTests().type_xml(defined,identity,value_id,32))
                    register(source/'Configuration.xml','DefinedType',TYPE_NAME)
                    reference_xml.append(f'<v8:TypeSet>{TYPE_ALIAS}</v8:TypeSet>')
                else:
                    provider,=(source/(kind+'s')).glob('*.xml')
                    alias=kind+'Ref.'+provider.stem
                    match=re.search(rb'(?s)name="'+re.escape(alias.encode())+rb'".*?<xr:TypeId>([^<]+)',provider.read_bytes())
                    provider.write_bytes(provider.read_bytes().replace(match[1],identity.encode(),1))
                    reference_xml.append(f'<v8:Type>cfg:{alias}</v8:Type>')
            constant,=(source/'Constants').glob('*.xml')
            oid=ET.parse(constant).getroot()[0].get('uuid')
            original=constant.read_bytes()
            second=f'<v8:Type>xs:{second_primitive}</v8:Type>' if second_primitive else ''
            first=f'<v8:Type>xs:{primitive}</v8:Type>' if primitive else ''
            declaration=(f'<Type>{first}{second}'
                         +''.join(reference_xml)+f'{qualifiers}</Type>').encode()
            constant.write_bytes(re.sub(rb'<Type>.*?</Type>',declaration,original,flags=re.S))
            cf=folder/'composition.cf'
            platform='8.5.1.1529'
            compiler_options=dict(backend='ibcmd',executable=os.environ['CRS_IBCMD_TEST_EXE'])
            with ibcmd_backend.Compiler(dict(compiler=compiler_options),base_free=True) as compiler:
                compiler.execute('cf','bootstrap',source,cf,'--platform',platform,'--base-free')
                records=cf_records.read_records(cf,{oid})
                documents=native.Parser(records[oid].decode('utf-8-sig')).documents()
                pattern=native_object_reader.declaration_type_pattern(documents,oid,'Constant')
                arms=native_primitive
                if reference_ids:
                    reference=','.join(f'{{"#",{identity}}}' for identity in reference_ids)
                    if not arms:
                        arms=reference
                    else:
                        arms=f'{reference},{arms}' if second_primitive else f'{arms},{reference}'
                self.assertEqual(native.render(pattern),f'{{"Pattern",{arms}}}')
                exported=folder/'exported'
                report=compiler.export_configuration(cf,exported,platform,indexed=True)
                row=next(row for row in report['export']['storage']['entries'] if row['logical_key']==oid)
                relative='Constants/'+constant.name
                output=exported/relative
                self.assertEqual(row['disposition'],'supported',row)
                self.assertTrue(output.is_file())
                self.assertTrue(xml_compare.file_equal('Constants/'+constant.name,constant.read_bytes(),output.read_bytes()))
                from compiler_fixtures import assert_index_entry
                assert_index_entry(self,exported,cf,oid,relative)
                self.assertEqual(cf_records.read_records(cf,{oid}),records)

                if reference_ids:
                    unregistered=folder/'unregistered.cf'
                    missing=b'11111111-2222-4333-8444-555555555555'
                    raw=records[oid].replace(reference_ids[0].encode(),missing,1)
                    cf_records.replace_records(cf,unregistered,{oid:raw})
                    result=compiler.export_configuration(unregistered,folder/'unregistered-xml',platform)
                    row=next(row for row in result['export']['storage']['entries'] if row['logical_key']==oid)
                    unknown=folder/'unregistered-xml'
                    if row['disposition']=='opaque':
                        self.assertFalse((unknown/relative).exists())
                    else:
                        self.assertEqual(row['disposition'],'supported')
                        self.assertEqual(row['outputs'],[relative])
                        field=ET.parse(unknown/relative).find('./{*}Constant/{*}Properties/{*}Type')
                        self.assertEqual([node.text for node in field.findall('{*}TypeId')],[missing.decode()])
                        rebuilt=folder/'unregistered-rebuilt.cf'
                        compiler.execute('cf','bootstrap',unknown,rebuilt,'--platform',platform,'--base-free')
                        restored=cf_records.read_records(rebuilt,{oid})[oid]
                        def type_arms(body):
                            docs=native.Parser(body.decode('utf-8-sig')).documents()
                            parts=native_object_reader.declaration_type_pattern(docs,oid,'Constant')
                            self.assertEqual(native.val(parts[0]),'Pattern')
                            return [native.render(arm) for arm in parts[1:]]
                        # A base-free bootstrap writes explicit TypeId arms first.
                        # Editing the real baseline below must still preserve its exact pattern.
                        self.assertCountEqual(type_arms(restored),type_arms(raw))

                text=output.read_text(encoding='utf-8-sig')
                tree,scopes=xml_namespaces.parse(text)
                q=export_coverage.Q
                tree[0].find(q+'Properties/'+q+'Comment').text='Verified compound type'
                output.write_bytes(xml_namespaces.render(tree,text,scopes).encode())
                candidate=folder/'updated.cf'

                def verify(path):
                    from crs_tools.exports.configuration_export import index_files

                    directory=folder/'updated-xml'
                    compiler.export_configuration(path,directory,platform)
                    files=index_files(exported)
                    ibcmd_backend.verify_export(files.select(files.keys()-{module_asset_export.INDEX}),directory)

                with cf_records.open_compiler_image(cf) as before:
                    compiler.compile_tree(exported,cf,candidate,before,platform,verify=verify,
                                          metadata_edits={oid:('--metadata-xml',relative)})
                saved=cf_records.read_records(candidate,{oid})[oid]
                self.assertIn(b'Verified compound type',saved)
                documents=native.Parser(saved.decode('utf-8-sig')).documents()
                self.assertEqual(native.render(native_object_reader.declaration_type_pattern(documents,oid,'Constant')),
                                 native.render(pattern))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class LegacyConstantTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PartialResourceFamilyTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        self.oid = next(oid for oid, row in self.life.case.objects.items()
                        if native.val(row[0][2]) == metadata_identifiers.class_id('Constant'))
        self.image = self.life.model.image
        body, = native.Parser(self.image[self.oid].decode('utf-8-sig')).documents()
        header = body[1]
        detail = header[1]
        common = detail[1][1]
        self.assertEqual(native.val(header[0]), '16')
        header[0] = native.atom(14)
        del header[12:]
        common[0] = native.atom(1)
        common[1][0] = native.atom(0)
        del common[7:]
        detail[14][0] = native.atom(5004)
        self.original = self.image[self.oid] = native.text_bytes([body])
        _, self.proof = legacy_constant_export.project(self.original, self.oid)

    def edit(self, path):
        q = export_coverage.Q
        raw = path.read_bytes()
        edited, count = re.subn(rb'<Comment\s*/>|<Comment>[^<]*</Comment>',
                                b'<Comment>Prepared legacy constant</Comment>', raw, count=1)
        self.assertEqual(count, 1)
        path.write_bytes(edited)
        self.assertEqual(ET.fromstring(edited)[0].findtext(q+'Properties/'+q+'Comment'),
                         'Prepared legacy constant')

    def assert_packet(self, packet):
        self.assertEqual(packet['changed_ids'], [self.oid])
        _, body, streams = packet_objects(packet)[self.oid]
        self.assertEqual(streams, {})
        source = self.life.case.objects[self.oid][0]
        descriptor = next(row for row in packet['requested'] if row['id'] == self.oid)
        self.assertEqual(descriptor['original'], packet_builder.descriptor_version(source, 7).hex())
        self.assertIn(b'Prepared legacy constant', body)
        header = native.Parser(body.decode('utf-8-sig')).documents()[0][1]
        self.assertEqual(tuple(native.val(header[slot]) for slot in (2, 3, 4, 5, 13, 14)), self.proof[-1])

    def test_addressed_packet_uses_verified_legacy_identity(self):
        self.assertIsNone(legacy_constant_export.project(self.original.replace(b'{5004,0}', b'{5004,1}'),
                                                        self.oid))
        self.assert_packet(self.prepare_addressed())
        self.assertEqual(self.image[self.oid], self.original)

    def prepare_addressed(self):
        view = self.case.resource.source_resource(self.oid, set())
        definition = view.data['objects'][self.oid]['definition']['path']
        self.edit(self.life.working / definition)
        return self.life.prepare()

    def test_packets_from_partial_and_complete_workspaces(self):
        partial, complete = self.prepare_workspaces()
        self.assert_packet(partial)
        self.assert_packet(complete)

    def prepare_workspaces(self):
        self.case.initialize(self.oid)
        definition = self.case.coverage['objects'][self.oid]['definition']['path']
        self.edit(self.case.working / definition)
        partial, compiled = self.case.prepare(compiler='ibcmd-bootstrap-metadata')
        self.assertEqual(compiled['changed_records'], [self.oid])
        complete, source = self.prepare_complete(definition, file_name='complete-constant')
        self.assertEqual(cf_records.read_records(source, {self.oid})[self.oid], self.original)
        return partial, complete

    def test_reference_constant_retains_catalog_type_in_each_preparation_route(self):
        catalog = self.life.oid
        meta = self.life.case.objects[catalog][0]
        identity = metadata_targets.Target(catalog, *(native.val(meta[index]) for index in (2, 3, 4, 9)))
        owner = SimpleNamespace(identity=identity, body=self.image[catalog], features=native_references.feature_ids(meta))
        type_id = native_references.reference_type_id(owner, 'Catalog', self.life.request['platform'])
        body, = native.Parser(self.original.decode('utf-8-sig')).documents()
        header = body[1]
        header[1][1][2] = [native.atom('Pattern', True), [native.atom('#', True), native.atom(type_id)]]
        header[6] = header[7] = native.atom(0)
        self.original = self.image[self.oid] = native.text_bytes([body])
        _, self.proof = legacy_constant_export.project(self.original, self.oid)

        source = self.life.case.objects[self.oid][0]
        relations = native.metadata_relations(source[14])
        relations[catalog] = 0
        source[14] = [native.atom(len(relations)), *map(native.atom, relations), *map(native.atom, relations.values())]
        self.life.case.fixture['context'] = self.life.case.sources['context'] = context(self.life.case.objects)

        for packet in (self.prepare_addressed(), *self.prepare_workspaces()):
            self.assert_packet(packet)
            docs, payload, _ = packet_objects(packet)[self.oid]
            compiled = native.Parser(payload.decode('utf-8-sig')).documents()
            self.assertEqual(metadata_type_references.type_ids(compiled), {type_id})
            self.assertEqual(native.metadata_relations(docs[0][14])[catalog], 0)

    def test_unrelated_complete_edit_keeps_legacy_constant_body(self):
        self.case.initialize(self.oid)
        catalog = self.life.oid
        definition = self.case.coverage['objects'][catalog]['definition']['path']
        packet, _ = self.prepare_complete(definition, file_name='complete-catalog')
        self.assertEqual(packet['changed_ids'], [catalog])

    def prepare_complete(self, definition, *, file_name):
        state, source = self.case.cache.load_state()
        basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(self.case.cache.directory),
            generation=state['generation'], executable=self.life.request['executable'],
            working_directory=str(self.life.case.work / file_name)))
        working = Path(basis['working_directory'])
        self.edit(working / definition)
        request = dict(context=self.case.ctx, repository_id=state['repository_id'], repository='fixture',
            platform=state['platform'], repository_version=state['repository_version'],
            repository_version_after=state['repository_version'], directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd', executable=self.life.request['executable'], base_cf=str(source)))
        plan, _ = configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            packet = configuration_commit.compile_configuration(request, compiler,
                cache_source=(self.case.cache, state['generation']))
            if self.oid not in packet['changed_ids']:
                self.assertEqual(compiler.before[self.oid], compiler.after[self.oid])
        return packet, source
