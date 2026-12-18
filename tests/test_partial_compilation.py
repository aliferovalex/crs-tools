"""Sparse XML edits compile without deleting or decoding absent native objects."""
import copy,json,shutil,sys,unittest,uuid
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_baseline as fixture
from crs_tools.formats import cf_records
from crs_tools.changes import compiled_metadata
from crs_tools.build import ibcmd_backend
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.build import partial_records as compilation
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.repository import cf_versions
from crs_tools.formats import native_metadata as s


class PartialCompilationTests(unittest.TestCase):
    def test_selected_declaration_uses_one_verified_buffer_per_side(self):
        self.edit()
        data=json.loads(Path(self.basis['coverage_file']).read_bytes())
        frozen=Path(self.basis['baseline_directory'])
        snapshot=partial.scan(self.working)
        name=self.definition
        reads={frozen/name:[],self.working/name:[]}
        read=Path.read_bytes
        def track(path):
            raw=read(path)
            if path in reads:reads[path].append(raw)
            return raw
        with mock.patch.object(Path,'read_bytes',track), mock.patch.object(
                cf_versions,'digest',wraps=cf_versions.digest) as digest:
            _,_,expected,changed,_=compilation.sources(
                data,frozen,self.working,[self.case.selected],snapshot=snapshot)
        self.assertEqual(changed,[name])
        self.assertEqual(len(reads[frozen/name]),1)
        self.assertEqual(len(reads[self.working/name]),1)
        self.assertIs(expected[name],reads[self.working/name][0])
        self.assertEqual(sum(call.args[0] is expected[name] for call in digest.call_args_list),1)

    def test_unprojected_input_checks_the_actual_returned_buffer(self):
        name='Catalogs/Example.xml'
        path=self.working/'unprojected'/name
        path.parent.mkdir(parents=True)
        path.write_bytes(b'<A/>')
        proofs=compilation.projection_proofs({name:b'<A/>'})
        review=dict(submitted_files=proofs,projected_reference_files=proofs)
        self.assertEqual(compilation.unprojected_files(self.working,review),{name:b'<A/>'})
        read=Path.read_bytes
        with mock.patch.object(Path,'read_bytes',lambda p:b'<B/>' if p==path else read(p)):
            with self.assertRaisesRegex(ValueError,'Frozen source file was modified'):
                compilation.unprojected_files(self.working,review)

    def test_unchanged_metadata_requires_a_verified_whole_declaration_at_its_source_path(self):
        data=json.loads(Path(self.basis['coverage_file']).read_text(encoding='utf-8'))
        oid=self.case.selected;name=self.definition;frozen=Path(self.basis['baseline_directory'])
        original=(frozen/name).read_bytes();target={name:original+b'\n'}
        self.assertEqual(compilation.unchanged_metadata(data,frozen,target,{oid}),{oid})
        self.assertEqual(compilation.unchanged_metadata(data,frozen,{'Other.xml':original},{oid}),set())
        target[name]=original.replace(b'<Comment/>',b'<Comment>Changed</Comment>')
        self.assertNotEqual(target[name],original)
        self.assertEqual(compilation.unchanged_metadata(data,frozen,target,{oid}),set())
        (frozen/name).write_bytes(original+b'\n')
        with self.assertRaisesRegex(ValueError,'frozen|checksum|changed|Partial'):
            compilation.unchanged_metadata(data,frozen,{name:original},{oid})

    def test_identity_guard_includes_names_of_inline_metadata_children(self):
        raw='<Catalog xmlns="http://v8.1c.ru/8.3/MDClasses" uuid="11111111-1111-4111-8111-111111111111"><Properties><Name>CatalogA</Name></Properties><ChildObjects><Attribute uuid="22222222-2222-4222-8222-222222222222"><Properties><Name>OldAttribute</Name></Properties></Attribute></ChildObjects></Catalog>'
        source=compiled_metadata.topology(E.fromstring(raw))
        self.assertNotEqual(source,compiled_metadata.topology(E.fromstring(raw.replace('OldAttribute','NewAttribute'))))

    def test_partial_identity_guard_retains_child_positions_within_each_class(self):
        def topology(content):return compiled_metadata.topology(E.fromstring('<Configuration uuid="11111111-1111-4111-8111-111111111111"><ChildObjects>'+content+'</ChildObjects></Configuration>'))
        source=topology('<Catalog>A</Catalog><Catalog>B</Catalog><Document>C</Document>')
        self.assertNotEqual(source,topology('<Catalog>B</Catalog><Catalog>A</Catalog><Document>C</Document>'))
        self.assertEqual(source,topology('<Catalog>A</Catalog><Document>C</Document><Catalog>B</Catalog>'))

    def test_partial_identity_guard_protects_generated_type_roles_as_well_as_uuids(self):
        text='<Configuration uuid="11111111-1111-4111-8111-111111111111" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable"><xr:GeneratedType category="Ref" name="CatalogRef.A"><xr:TypeId>22222222-2222-4222-8222-222222222222</xr:TypeId><xr:ValueId>33333333-3333-4333-8333-333333333333</xr:ValueId></xr:GeneratedType></Configuration>'
        source=compiled_metadata.topology(E.fromstring(text))
        self.assertNotEqual(source,compiled_metadata.topology(E.fromstring(text.replace('category="Ref"','category="Object"'))))
        self.assertNotEqual(source,compiled_metadata.topology(E.fromstring(text.replace('CatalogRef.A','CatalogRef.B'))))

    def setUp(self):
        self.case=fixture.PartialBaselineTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.mode=None;self.initialize()

    def initialize(self):
        case=self.case;self.basis=case.initialize();self.working=Path(self.basis['working_directory'])
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(case.state,case.cf)):
            partial_workspace.materialize(dict(cache_directory=str(case.cache),baseline_id=self.basis['baseline_id'],object_ids=[case.selected]))
        data=json.loads(Path(self.basis['coverage_file']).read_text(encoding='utf-8'))
        self.definition=data['objects'][case.selected]['definition']['path']
        self.request=dict(mode='compile_partial',cache_directory=str(case.cache),baseline_id=self.basis['baseline_id'],
            object_ids=[case.selected],executable=str(case.work/'compiler.exe'),output_directory=str(case.work/'compiled'))
        Path(self.request['executable']).touch()
        self.original_image=cf_records.read_cf(case.cf)
        (case.cf.parent/'repository-state.json').write_text(json.dumps(case.state),encoding='utf-8')

    def edit(self):
        path=self.working/self.definition;raw=path.read_text(encoding='utf-8-sig');self.assertIn('<Comment/>',raw)
        path.write_text(raw.replace('<Comment/>','<Comment>whole XML edit</Comment>',1),encoding='utf-8-sig')

    def execute(self,compiler,*args):
        case=self.case
        if args[1]=='bootstrap':raise ibcmd_backend.CompilationRejected('Fixture compiler has no bootstrap constructor',{'fixture_unsupported'},None)
        if args[1]=='overlay':
            self.staged={}
            image=dict(self.original_image)
            for i in range(6,len(args),2):
                option=args[i];key,path=args[i+1].split('=',1);raw=Path(path).read_bytes()
                self.staged[key]=raw
                image[key]=b'compiled native body' if option=='--metadata-xml' else raw
            if self.mode=='foreign-record':image[case.missing]=b'changed unknown record'
            if self.mode=='remove-record':image.pop(case.missing)
            versions=repository_cache.versions(image['versions'])
            for key in {*self.staged,*repository_cache.SERVICE,''}:versions[key]=str(uuid.uuid4())
            if self.mode=='foreign-version':versions[case.missing]=str(uuid.uuid4())
            image['versions']=s.text_bytes([[s.atom(1),s.atom(len(versions))]+[v for key,value in versions.items() for v in (s.atom(key,True),s.atom(value))]])
            cf_records.write_cf(Path(args[3]),image)
            if self.mode=='working-race':(self.working/self.definition).write_bytes(b'racing edit')
            return dict(ok=True)
        self.assertEqual(args[1],'export');directory=Path(args[3])
        shutil.copytree(case.xml,directory,ignore=shutil.ignore_patterns(partial.MARKER))
        if self.mode!='lost-edit':(directory/self.definition).write_bytes(self.staged[case.selected])
        report=copy.deepcopy(case.report);report.update(input=str(args[2]),output_dir=str(directory))
        if self.mode=='foreign-export':report['input']=str(case.work/'unrelated.cf')
        if self.mode=='failed-selected':
            row=next(r for r in report['export']['storage']['entries'] if r['logical_key']==case.selected)
            row.update(disposition='failed',outputs=[])
            report['export']['storage']['supported']-=1;report['export']['storage']['failed']+=1
            report.update(ok=False,errors=[dict(code='entry_export_failed')])
            raise ibcmd_backend.CompilationRejected('selected entry failed',{'entry_export_failed'},report)
        return report

    def compile(self):
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.case.state,self.case.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',autospec=True,side_effect=self.execute):
            return baseline.run(self.request)

    def plan(self):
        request=dict(self.request,mode='plan_partial');request.pop('object_ids');request.pop('executable');request.pop('output_directory')
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.case.state,self.case.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Planner invoked compiler')):
            return baseline.run(request)

    def test_plan_infers_owner_from_whole_file_without_compiler_or_output_directory(self):
        self.edit();result=self.plan()
        self.assertEqual(result['kind'],'partial-compilation-plan');self.assertTrue(result['has_changes'])
        self.assertEqual(result['object_ids'],[self.case.selected]);self.assertEqual(result['snapshot_ids'],[self.case.selected])
        self.assertEqual(result['external_snapshot_ids'],[])
        self.assertEqual(result['routed_records'],[dict(name=self.case.selected,owner_id=self.case.selected,option='--metadata-xml',path=self.definition)])
        self.assertFalse(Path(self.request['output_directory']).exists())

    def test_plan_does_not_treat_absent_unmaterialized_or_removed_files_as_deletions(self):
        result=self.plan();self.assertFalse(result['has_changes']);self.assertEqual(result['object_ids'],[])
        (self.working/self.definition).unlink()
        result=self.plan();self.assertFalse(result['has_changes']);self.assertEqual(result['snapshot_ids'],[])

    def test_plan_rejects_unknown_files_and_fills_verified_sparse_files(self):
        added=self.working/'new.xml';added.write_bytes(b'<New/>')
        with self.assertRaisesRegex(ValueError,'explicit creation'):self.plan()
        added.unlink();self.edit()
        data=json.loads(Path(self.basis['coverage_file']).read_text(encoding='utf-8'))
        companion=next(name for name,row in data['files'].items() if self.case.selected in row['owner_ids'] and name.endswith('.bsl'))
        (self.working/companion).unlink()
        result=self.plan()
        self.assertEqual(result['object_ids'],[self.case.selected])
        self.assertEqual(result['changed_files'],[self.definition])
        self.assertEqual(result['external_snapshot_ids'],[])
        self.assertFalse((self.working/companion).exists())

    def test_compilation_can_use_the_same_inferred_owner_selection(self):
        self.edit();self.request.pop('object_ids');result=self.compile()
        self.assertEqual(result['object_ids'],[self.case.selected]);self.assertEqual(result['changed_records'],[self.case.selected])

    def test_whole_xml_compilation_keeps_unmaterialized_native_object_and_basis(self):
        self.edit();before=self.case.cf.read_bytes();pointer=(self.case.cache/'baseline.json').read_bytes()
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Full native image decoded')):
            result=self.compile()
        self.assertTrue(result['has_changes']);self.assertTrue(result['compilation_only'])
        self.assertFalse(result['captured']);self.assertFalse(result['committed']);self.assertNotIn('packet_file',result)
        self.assertEqual(result['changed_records'],[self.case.selected])
        original,_=cf_records.record_fingerprints(self.case.cf);changed,_=cf_records.record_fingerprints(result['compiled_cf'])
        self.assertEqual(original[self.case.missing],changed[self.case.missing])
        self.assertEqual(self.case.cf.read_bytes(),before);self.assertEqual((self.case.cache/'baseline.json').read_bytes(),pointer)
        self.assertTrue(Path(result['review_file']).is_file())
        self.assertIn(b'whole XML edit',Path(result['diff_file']).read_bytes())
        self.assertEqual(repository_cache.digest(Path(result['diff_file']).read_bytes()),result['diff_sha256'])
        submitted=Path(result['review_file']).parent/'submitted'
        for name,row in result['submitted_files'].items():
            self.assertEqual((submitted/name).read_bytes(),(self.working/name).read_bytes())
            self.assertEqual(repository_cache.digest((submitted/name).read_bytes()),row['sha256'])
        saved=(submitted/self.definition).read_bytes()
        (self.working/self.definition).write_bytes(b'later edit')
        self.assertEqual((submitted/self.definition).read_bytes(),saved)

    def test_old_working_dump_info_does_not_become_an_application_change(self):
        (self.working/'ConfigDumpInfo.xml').write_bytes(b'older administrative version map')
        result=self.plan();self.assertFalse(result['has_changes'])
        self.edit();result=self.compile()
        self.assertNotIn('ConfigDumpInfo.xml',result['submitted_files'])

    def test_absence_of_unmaterialized_xml_is_never_deletion(self):
        result=self.compile();self.assertFalse(result['has_changes'])
        self.assertFalse(Path(self.request['output_directory']).exists())
        self.assertFalse((self.working/'Constants').exists())

    def test_compilation_carries_verified_sparse_companion_but_rejects_unknown_files(self):
        self.edit();data=json.loads(Path(self.basis['coverage_file']).read_text())
        module=next(name for name in data['files'] if name.endswith('.bsl'));path=self.working/module;raw=path.read_bytes();path.unlink()
        result=self.compile()
        self.assertEqual(result['changed_records'],[self.case.selected])
        self.assertEqual((Path(result['review_file']).parent/'submitted'/module).read_bytes(),raw)
        self.assertFalse(path.exists())
        (self.working/'new.xml').write_bytes(b'<New/>')
        with self.assertRaisesRegex(ValueError,'explicit creation'):self.compile()

    def test_unrelated_record_removal_versions_and_failed_reverse_export_do_not_publish(self):
        self.edit()
        for mode in ('foreign-record','remove-record','foreign-version','lost-edit','foreign-export','failed-selected'):
            with self.subTest(mode=mode):
                self.mode=mode
                with self.assertRaises(ValueError):self.compile()
                self.assertFalse(Path(self.request['output_directory']).exists())

    def test_publication_refuses_a_substituted_source_buffer_for_diff(self):
        self.edit()
        source=Path(self.basis['baseline_directory'])/self.definition
        read=Path.read_bytes
        compiled=False
        execute=self.execute
        def compile_locally(*args):
            nonlocal compiled
            result=execute(*args)
            compiled=True
            return result
        def staged(path):
            raw=read(path)
            return raw.replace(b'Comment',b'Changed') if compiled and path==source else raw
        self.execute=compile_locally
        with mock.patch.object(Path,'read_bytes',staged):
            with self.assertRaisesRegex(ValueError,'Frozen partial source changed'):
                self.compile()
        self.assertFalse(Path(self.request['output_directory']).exists())

    def test_coverage_parses_only_authenticated_bytes(self):
        path=Path(self.basis['coverage_file'])
        read=Path.read_bytes
        with mock.patch.object(Path,'read_bytes',lambda p:b'!' + read(p)[1:] if p==path else read(p)):
            with self.assertRaisesRegex(ValueError,'Partial coverage map was modified'):
                partial.verify(path.parent,self.basis)

    def test_local_race_is_preserved(self):
        self.edit();self.mode='working-race'
        with self.assertRaisesRegex(ValueError,'changed during compilation'):self.compile()
        self.assertEqual((self.working/self.definition).read_bytes(),b'racing edit')

    def test_existing_destination_and_cache_directory_cannot_be_overwritten(self):
        self.edit();output=Path(self.request['output_directory']);output.mkdir();sentinel=output/'mine.txt';sentinel.write_bytes(b'user data')
        with self.assertRaisesRegex(ValueError,'must be new'):self.compile()
        self.assertEqual(sentinel.read_bytes(),b'user data')
        self.request['output_directory']=str(self.case.cache/'unsafe')
        with self.assertRaisesRegex(ValueError,'overlaps cache'):self.compile()

    def test_unregistered_structural_child_is_rejected_before_artifact_compilation(self):
        path=self.working/self.definition;original=path.read_text(encoding='utf-8-sig')
        # Retaining an orphaned child body would not be a valid sparse deletion.
        path.write_text(original.replace('<ChildObjects/>','<ChildObjects><Form>NewForm</Form></ChildObjects>'),encoding='utf-8-sig')
        self.assertNotEqual(path.read_text(encoding='utf-8-sig'),original)
        with self.assertRaisesRegex(ValueError,'Missing or inconsistent new partial declaration'):self.compile()

    def test_owned_opaque_stream_is_preserved_without_requiring_its_xml(self):
        # Rebuild the fixture in an independent cache with an unrepresented
        # native companion of the selected owner, then change its whole XML.
        self.case.doCleanups();self.setUp_without_initialize()
        asset=next(row for row in self.case.rows if row['logical_key']==self.case.selected+'.0')
        asset.update(disposition='opaque',outputs=[]);self.case.recount();self.initialize();self.edit()
        result=self.compile();self.assertTrue(result['has_changes'])
        before,_=cf_records.record_fingerprints(self.case.cf);after,_=cf_records.record_fingerprints(result['compiled_cf'])
        self.assertEqual(before[self.case.selected+'.0'],after[self.case.selected+'.0'])

    def setUp_without_initialize(self):
        self.case=fixture.PartialBaselineTests();self.case.setUp();self.addCleanup(self.case.doCleanups);self.mode=None


if __name__=='__main__':unittest.main()
