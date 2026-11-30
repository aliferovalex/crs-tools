"""Stock compiler form-module edits over a complete CF and sparse XML basis.

The seed is generated offline from the saved native demo. These tests prove
compilation and local packet preparation, not a new placement on a server.
"""
import base64,copy,hashlib,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/Сериализация'))
import external_data,ibcmd_backend,native_metadata as native,partial_baseline as partial
import repository_baseline as baseline,repository_cache,partial_receipts,metadata_context,partial_form_files
from test_repository_cache import context,snapshot
import test_partial_dependencies as fixtures


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialFormModuleTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.NativePartialDependencyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        case=self.case;state,cf=case.cache.load_state();self.oid=case.ids['CommonForm'];self.key=self.oid+'.0'
        definition=case.coverage['objects'][self.oid]['definition']['path']
        self.module_path=definition[:-4]+'/Ext/Form/Module.bsl'
        self.form_path=definition[:-4]+'/Ext/Form.xml'
        # Introduce an existing module with the compiler itself. The source
        # model retains the fixture's repository versions and native metadata.
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=case.compiler,base_cf=str(cf)))) as driver:
            tree=driver.work/'source';target=driver.work/'seed.cf'
            driver.execute('cf','export',cf,tree,'--platform',state['platform'],'--index')
            module=tree/self.module_path;module.parent.mkdir(parents=True)
            module.write_bytes(b'// existing form module\r\n')
            driver.execute('cf','load',tree,target,'--base',cf,'--platform',state['platform'])
            case.image.update(ibcmd_backend.read_records(target,{self.key}))
        case.image['versions']=repository_cache.service_versions(case.image,state['objects'])
        case.cache.publish(case.image,state);case.initialize();case.materialize('CommonForm')
        self.module=case.working/self.module_path;self.form=case.working/self.form_path
        self.original=self.module.read_bytes();self.assertIn(b'existing form module',self.original)
        # Build a coherent local snapshot with the compiler-produced seed
        # stream and the saved fixture's unchanged context and body.
        encoded=case.data['snapshots'][self.oid]
        _,docs,body,streams=next(external_data.iter_native(native.decode_storage(encoded),{self.oid}))
        streams[self.key]=native.compress(case.image[self.key]);metadata=native.text_bytes(docs)
        digest=lambda raw:hashlib.sha1(raw).hexdigest()
        manifest=[native.atom(0),native.atom(1),native.atom(self.oid),native.atom(digest(metadata)),native.atom(digest(body)),native.atom(len(streams))]
        for name,raw in streams.items():manifest.extend([native.atom(name,True),native.atom(digest(raw))])
        case.data['snapshots'][self.oid]=base64.b64encode(native.storage([metadata,body,*streams.values()],native.text_bytes([manifest]))).decode()

    def edit(self):
        self.module.write_bytes(b'// changed whole form module\r\n\r\nProcedure Test()\r\nEndProcedure\r\n')

    def test_module_only_uses_stock_load_and_preserves_form_and_unknown_record(self):
        self.edit();before=self.form.read_bytes();result,compiled=self.case.prepare()
        self.assertEqual(compiled['changed_records'],[self.key]);self.assertEqual(compiled['compiler'],'ibcmd-overlay+form-modules')
        self.assertEqual(compiled['changed_files'],[self.module_path]);self.assertEqual(result['changed_ids'],[self.oid])
        self.assertTrue(result['review']['reference_graph_unchanged']);self.assertEqual(self.form.read_bytes(),before)
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[self.key])
        a,_=ibcmd_backend.record_fingerprints(self.case.cache.load_state()[1]);b,_=ibcmd_backend.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(a[self.case.hidden],b[self.case.hidden])

    def test_layout_and_module_share_one_record_and_are_both_verified(self):
        self.edit();raw=self.form.read_text(encoding='utf-8-sig')
        self.assertNotIn('<AutoTitle>',raw)
        self.form.write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar'),encoding='utf-8')
        result,compiled=self.case.prepare()
        self.assertEqual(compiled['changed_records'],[self.key])
        self.assertEqual(set(compiled['changed_files']),{self.form_path,self.module_path})
        self.assertEqual(result['changed_ids'],[self.oid]);self.assertEqual(len(result['verification']),1)
        submitted=Path(compiled['review_file']).parent/'submitted'
        for name in (self.form_path,self.module_path):self.assertEqual((submitted/name).read_bytes(),(self.case.working/name).read_bytes())

    def test_plan_reads_both_files_and_needs_only_one_current_external_snapshot(self):
        self.edit();result=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))
        self.assertEqual(result['external_snapshot_ids'],[self.oid])
        self.assertEqual(result['compiler'],'ibcmd-overlay+form-modules')
        self.assertEqual(result['routed_records'],[dict(name=self.key,owner_id=self.oid,option='cf-load-form-module',path=self.module_path)])

    def test_lost_module_edit_is_rejected_by_independent_whole_file_export(self):
        import shutil
        self.edit();execute=ibcmd_backend.Compiler.execute
        def ignore(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','load'):
                shutil.copyfile(Path(args[args.index('--base')+1]),Path(args[3]))
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',ignore):
            with self.assertRaisesRegex(ValueError,'differs from whole target file'):self.case.prepare()

    def test_module_route_cannot_change_an_unselected_native_record(self):
        self.edit();execute=ibcmd_backend.Compiler.execute
        read_fixture=ibcmd_backend.read_cf
        def foreign(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','load'):
                output=Path(args[3]);image=read_fixture(output)
                image[self.case.hidden]=b'changed unselected body';ibcmd_backend.write_cf(output,image)
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',foreign):
            with self.assertRaisesRegex(ValueError,'changed unselected native CF records'):self.case.prepare()

    def test_nonempty_native_module_cannot_be_assumed_empty_from_file_absence(self):
        _,cf=self.case.cache.load_state()
        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
            partial_form_files.omitted_modules(cf,self.case.coverage,{self.module_path:b''},set())

    def test_absent_known_module_is_reported_without_clearing_a_sparse_resource(self):
        self.module.unlink();state,source=self.case.cache.load_state();before=repository_cache.digest(source.read_bytes())
        result=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))
        self.assertFalse(result['has_changes']);self.assertEqual(result['unmaterialized_form_modules'],[self.module_path])
        self.assertEqual(repository_cache.digest(source.read_bytes()),before);self.assertFalse(self.module.exists())

    def test_missing_module_can_be_explicitly_cleared_without_restoring_the_old_text(self):
        self.module.unlink()
        planned=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))
        self.assertEqual(planned['unmaterialized_form_modules'],[self.module_path])
        self.module.write_bytes(b'');dto,compiled=self.case.prepare()
        self.assertEqual(dto['changed_ids'],[self.oid]);self.assertEqual(compiled['changed_records'],[self.key])
        self.assertNotIn('unmaterialized_form_modules',compiled)
        raw=ibcmd_backend.read_records(compiled['compiled_cf'],{self.key})[self.key]
        import export_coverage
        self.assertEqual(export_coverage._form_module(raw),'')

    def test_incomplete_form_error_explains_how_to_explicitly_clear_the_module(self):
        self.module.unlink();self.form.write_bytes(self.form.read_bytes().replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('No compilation with a missing source part')):
            with self.assertRaisesRegex(ValueError,'empty Module.bsl.*sparse absence'):self.case.prepare()

    def test_structural_plan_also_reports_an_unmaterialized_unselected_form_module(self):
        import test_partial_structure_compilation as structure_fixture
        helper=structure_fixture.PartialStoredCompilationTests();helper.case=self.case;helper.root=self.case.materialize('Configuration')
        helper.clone('Catalog','WithSparseForm');self.module.unlink()
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Planning must not compile')):
            result=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))
        self.assertTrue(result['has_changes']);self.assertEqual(result['unmaterialized_form_modules'],[self.module_path])

    def test_unmaterialized_form_module_does_not_block_another_owner_edit(self):
        self.module.unlink();root=self.case.materialize('Configuration');text=root.read_text(encoding='utf-8-sig')
        import re
        text,count=re.subn(r'<Comment(?:\s*/>|>.*?</Comment>)','<Comment>Sparse neighboring form stays unchanged</Comment>',text,count=1,flags=re.S)
        self.assertEqual(count,1);root.write_text(text,encoding='utf-8')
        dto,compiled=self.case.prepare()
        self.assertEqual(dto['changed_ids'],[self.case.ids['Configuration']])
        self.assertEqual(compiled['unmaterialized_form_modules'],[self.module_path])
        self.assertEqual(ibcmd_backend.read_records(compiled['compiled_cf'],{self.key})[self.key],self.case.image[self.key])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class OptionalPartialFormModuleTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.NativePartialDependencyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        # Use genuine coverage for refresh. The dependency fixture deliberately
        # hides a supported constant; a fresh stock export would expose it and
        # correctly reject that unrelated inventory change.
        state,_=self.case.cache.load_state()
        self.case.basis=baseline.run(dict(mode='initialize',allow_partial=True,cache_directory=str(self.case.cache.directory),
            generation=state['generation'],working_directory=str(self.case.work/'module-working'),executable=self.case.compiler))
        self.case.coverage=partial.verify(Path(self.case.basis['manifest_file']).parent,self.case.basis)
        self.case.working=Path(self.case.basis['working_directory'])
        definition=self.case.materialize('CommonForm');self.oid=self.case.ids['CommonForm'];self.key=self.oid+'.0'
        self.module=definition.with_suffix('')/'Ext/Form/Module.bsl'
        self.module_path=self.module.relative_to(self.case.working).as_posix()
        self.assertFalse(self.module.exists())

    def edit(self,text=b'// added form module\r\n'):
        self.module.parent.mkdir(parents=True,exist_ok=True);self.module.write_bytes(text)

    def advance(self,dto,compiled,*,incoming=False):
        directory=Path(compiled['review_file']).parent;payload=base64.b64decode(dto['data'])
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(directory),
            review_sha256=compiled['review_sha256'],executable=self.case.compiler,python=sys.executable)
        update=partial_receipts.register(request,dto,payload)
        state,_=self.case.cache.load_state();state=copy.deepcopy(state)
        image=ibcmd_backend.read_cf(directory/'compiled.cf');state['repository_version']=str(uuid.uuid4())
        for row in dto['descriptions']:state['objects'][row['id']]['local']=partial_receipts.guid(row['local'])
        for row in dto['externals']:state['objects'][row['object_id']]['externals'][row['name']]=partial_receipts.guid(row['version'])
        if incoming:
            root=state['root_id'];source=self.case.work/('incoming-'+uuid.uuid4().hex+'.xml')
            raw=(Path(self.case.basis['baseline_directory'])/'Configuration.xml').read_bytes()
            import re
            raw,count=re.subn(b'<Comment(?:\\s*/>|>.*?</Comment>)',b'<Comment>unrelated incoming edit</Comment>',raw,count=1,flags=re.S)
            self.assertEqual(count,1);source.write_bytes(raw)
            current=self.case.work/('before-incoming-'+uuid.uuid4().hex+'.cf');ibcmd_backend.write_cf(current,image)
            with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=self.case.compiler,base_cf=str(current)))) as compiler:
                output=compiler.work/'received.cf';compiler.execute('cf','overlay',current,output,'--platform',state['platform'],'--metadata-xml',root+'='+str(source))
                image[root]=ibcmd_backend.read_records(output,{root})[root]
            state['objects'][root]['local']=str(uuid.uuid4())
        image['versions']=repository_cache.service_versions(image,state['objects'])
        published=self.case.cache.publish(image,state)
        result=baseline.run(dict(update,mode='advance',generation=published['generation'],packet=dto['data']))
        self.case.basis=result;self.case.coverage=partial.verify(Path(result['manifest_file']).parent,result,all_files=True)
        objects=metadata_context.context_objects(self.case.data['context'])
        touched={self.oid}|({state['root_id']} if incoming else set())
        for oid in touched:
            m=objects[oid][0];row=state['objects'][oid]
            m[8]=native.atom(row['local']);m[5]=native.atom(int(native.val(m[5]))+1);m[6]=native.atom(int(native.val(m[6]))+1)
            m[11]=[native.atom(len(row['externals']))]+[value for name,version in row['externals'].items() for value in (native.atom(name,True),native.atom(version))]
            proof=next((proof for proof in dto['verification'] if proof['id']==oid),{})
            if 'features' in proof:m[13]=[native.atom(len(proof['features']))]+[native.atom(value) for value in proof['features']]
            if 'relations' in proof:m[14]=[native.atom(len(proof['relations']))]+[native.atom(value) for value in proof['relations']]+[native.atom(value) for value in proof['relations'].values()]
            self.case.data['snapshots'][oid]=snapshot(oid,objects[oid],image[oid],{name:image[name] for name in row['externals']})
        self.case.data.update(context=context(objects),repository_version=state['repository_version'])
        # This is a local confirmed-readback model; it never calls a repository.
        return result

    def test_new_form_module_compiles_and_seals_a_normal_packet(self):
        self.edit();dto,compiled=self.case.prepare()
        self.assertEqual(compiled['changed_records'],[self.key]);self.assertEqual(dto['changed_ids'],[self.oid])
        self.assertIn(self.module_path,compiled['submitted_files'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.key])

    def test_new_module_is_promoted_and_next_plan_has_no_changes(self):
        self.edit();dto,compiled=self.case.prepare();result=self.advance(dto,compiled)
        self.assertEqual((Path(result['baseline_directory'])/self.module_path).read_bytes(),self.module.read_bytes())
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))
        self.assertFalse(plan['has_changes'])

    def test_new_module_promotion_preserves_later_local_text(self):
        self.edit();sent=self.module.read_bytes();dto,compiled=self.case.prepare()
        self.edit(b'// later unsent module edit\r\n');later=self.module.read_bytes()
        result=self.advance(dto,compiled)
        self.assertEqual((Path(result['baseline_directory'])/self.module_path).read_bytes(),sent)
        self.assertEqual(self.module.read_bytes(),later)
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))
        self.assertEqual(plan['object_ids'],[self.oid]);self.assertEqual(plan['changed_files'],[self.module_path])

    def test_empty_new_module_is_noop_but_other_new_files_are_rejected(self):
        self.edit(b'')
        request=dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'])
        self.assertFalse(baseline.run(request)['has_changes'])
        (self.module.parent/'Other.bsl').write_bytes(b'// wrong path')
        with self.assertRaisesRegex(ValueError,'New partial files'):baseline.run(request)

    def clear_promoted_module(self,*,incoming=False):
        self.edit();dto,compiled=self.case.prepare();self.advance(dto,compiled)
        self.edit(b'');dto,compiled=self.case.prepare();self.assertEqual(compiled['changed_files'],[self.module_path])
        result=self.advance(dto,compiled,incoming=incoming)
        self.assertEqual((Path(result['baseline_directory'])/self.module_path).read_bytes(),b'')
        self.assertEqual(self.module.read_bytes(),b'')
        planned=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=result['baseline_id']))
        self.assertFalse(planned['has_changes'])
        return result

    def test_clear_module_promotes_empty_file_and_next_plan_is_noop(self):
        self.clear_promoted_module()

    def test_clear_module_survives_concurrent_unselected_native_change(self):
        result=self.clear_promoted_module(incoming=True)
        self.assertIn(b'unrelated incoming edit',(Path(result['baseline_directory'])/'Configuration.xml').read_bytes())


if __name__=='__main__':unittest.main()
