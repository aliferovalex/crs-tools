"""Incoming native changes reconcile sparse workspaces without losing edits."""
import copy,re,shutil,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_receipts as fixture
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import partial_refresh as refresh
from crs_tools.workspace import partial_receipts as receipts
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache


class PartialRefreshTests(unittest.TestCase):
    def setUp(self):
        self.case=fixture.PartialReceiptTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.case.register();self.cache=self.case.cache;self.source=self.case.source
        self.working=self.case.case.working;self.basis=self.case.case.basis
        self.root=self.source.state['root_id'];self.raw=(self.working/'Configuration.xml').read_bytes()
        self.incoming,count=re.subn(b'<Comment(?:\\s*/>|>.*?</Comment>)',b'<Comment>incoming root change</Comment>',self.raw,count=1,flags=re.S)
        self.assertEqual(count,1)
        self.mode=None;self.exports=0
        self.case.advance['executable']=self.case.case.request['executable']

    def received(self,opaque=False):
        image=cf_records.read_cf(self.case.directory/'compiled.cf');state=copy.deepcopy(self.source.state)
        state['repository_version']=str(uuid.uuid4());state['objects'][self.case.oid]['local']=self.case.local
        oid=self.source.missing if opaque else self.root
        image[oid]=b'new concurrent native record';state['objects'][oid]['local']=str(uuid.uuid4())
        image['versions']=repository_cache.service_versions(image,state['objects'])
        result=self.cache.publish(image,state);self.case.advance['generation']=result['generation'];self.received_state=state
        self.opaque=opaque

    def execute(self,compiler,*args):
        self.exports+=1;self.assertEqual(args[:2],('cf','export'));target=Path(args[3])
        shutil.copytree(self.source.xml,target,ignore=shutil.ignore_patterns(partial.MARKER))
        for path in (self.case.directory/'submitted').rglob('*'):
            if path.is_file():shutil.copyfile(path,target/path.relative_to(self.case.directory/'submitted'))
        if not self.opaque:(target/'Configuration.xml').write_bytes(self.incoming)
        else:(target/'Configuration.xml').write_bytes(self.raw.replace(b'\r\n',b'\n'))
        if self.mode=='identity':
            path=target/'Configuration.xml';raw=path.read_bytes();path.write_bytes(raw.replace(b'<Name>',b'<Name>Renamed',1))
        if self.mode=='format-only':(target/'Configuration.xml').write_bytes(self.raw.replace(b'\r\n',b'\n')+b'\n')
        # A compiler may change formatting even for a native-unchanged module;
        # refresh must retain the verified prior representation in that case.
        module=next(target.rglob('*.bsl'));module.write_bytes(b'// exporter normalized unchanged module\n')
        dump=target/'ConfigDumpInfo.xml';dump.write_bytes(partial.dump_info(dump.read_bytes(),self.received_state))
        report=copy.deepcopy(self.source.report);report.update(input=str(args[2]),output_dir=str(target))
        if self.mode=='bad-report':report['export']['storage']['logical_entries']+=1
        return report

    def promote(self):
        with mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Full image decoded')),\
             mock.patch.object(Driver,'execute',autospec=True,side_effect=self.execute):
            return baseline.run(self.case.advance)

    def test_clean_incoming_file_updates_without_changing_later_submitted_owner_edits(self):
        self.received();selected=self.working/self.case.case.definition;selected.write_bytes(b'new local edit after submit')
        module=next(self.working.rglob('*.bsl'));original_module=module.read_bytes()
        result=self.promote();self.assertTrue(result['updated']);self.assertEqual(self.exports,1)
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.incoming)
        self.assertEqual(selected.read_bytes(),b'new local edit after submit')
        self.assertEqual(module.read_bytes(),original_module)
        self.assertEqual((Path(result['baseline_directory'])/module.relative_to(self.working)).read_bytes(),original_module)
        baseline.read(self.cache.directory,verify_all_files=True)
        self.assertEqual(self.promote()['baseline_id'],result['baseline_id']);self.assertEqual(self.exports,1)

    def test_opaque_unmaterialized_incoming_record_is_kept_without_guessing_xml(self):
        self.received(opaque=True);result=self.promote()
        data=partial.verify(Path(result['manifest_file']).parent,result)
        self.assertEqual(data['objects'][self.source.missing]['representation'],'unavailable')
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.raw)
        self.assertFalse((self.working/'Constants').exists())

    def test_reviewed_representation_refresh_updates_derived_xml_but_retains_bsl(self):
        # A structural owner edit can change exported paths in another XML
        # without changing that other object's native record. Model only this
        # export-policy distinction here; real structural bytes have native tests.
        self.case.received();self.received_state=self.cache.load_state()[0];self.opaque=False
        path=self.case.pending/'receipt.json';receipt=receipts.commit_artifacts.load(path)
        receipt['refresh_representations']=True;partial.json_file(path,receipt)
        self.case.advance.update(refresh_representations=True,receipt_sha256=repository_cache.digest(path.read_bytes()))
        module=next(self.working.rglob('*.bsl'));original=module.read_bytes()
        result=self.promote();self.assertEqual(self.exports,1)
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.incoming)
        self.assertEqual(module.read_bytes(),original)
        self.assertEqual((Path(result['baseline_directory'])/module.relative_to(self.working)).read_bytes(),original)

    def test_local_conflict_retains_old_pointer_marker_and_both_inputs(self):
        self.received();local=b'local root edit';(self.working/'Configuration.xml').write_bytes(local)
        pointer=(self.cache.directory/'baseline.json').read_bytes();marker=(self.working/partial.MARKER).read_bytes()
        with self.assertRaises(refresh.WorkspaceConflict) as caught:self.promote()
        self.assertEqual(caught.exception.paths,['Configuration.xml'])
        self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)
        self.assertEqual((self.working/partial.MARKER).read_bytes(),marker)
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),local)

    def test_representation_refresh_retains_semantically_unchanged_xml_bytes(self):
        self.received(opaque=True);self.mode='format-only'
        path=self.case.pending/'receipt.json';receipt=receipts.commit_artifacts.load(path)
        receipt['refresh_representations']=True;partial.json_file(path,receipt)
        self.case.advance.update(refresh_representations=True,receipt_sha256=repository_cache.digest(path.read_bytes()))
        self.assertNotEqual(self.raw,self.raw.replace(b'\r\n',b'\n')+b'\n')
        local=self.raw.replace(b'CRS851Vendor',b'local vendor')
        self.assertNotEqual(local,self.raw);(self.working/'Configuration.xml').write_bytes(local)
        result=self.promote()
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),local)
        self.assertEqual((Path(result['baseline_directory'])/'Configuration.xml').read_bytes(),self.raw)

    def test_crash_after_pointer_recovers_clean_files_then_marker_without_export_again(self):
        self.received();marker=(self.working/partial.MARKER).read_bytes();replace=refresh.os.replace
        def interrupted(source,target):
            if Path(target)==self.working/'Configuration.xml':raise OSError('file publication interrupted')
            return replace(source,target)
        with mock.patch.object(refresh.os,'replace',side_effect=interrupted):
            with self.assertRaisesRegex(OSError,'publication interrupted'):self.promote()
        active=baseline.read(self.cache.directory)
        self.assertNotEqual(active['baseline_id'],self.basis['baseline_id'])
        self.assertEqual((self.working/partial.MARKER).read_bytes(),marker)
        result=self.promote();self.assertEqual(result['baseline_id'],active['baseline_id']);self.assertEqual(self.exports,1)
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.incoming)
        (self.working/'Configuration.xml').write_bytes(b'edit after completed refresh')
        self.promote();self.assertEqual((self.working/'Configuration.xml').read_bytes(),b'edit after completed refresh')

    def test_late_edit_during_publication_is_not_replaced_on_recovery(self):
        self.received();publish=baseline_publication.publish
        def racing(*args):
            result=publish(*args);(self.working/'Configuration.xml').write_bytes(b'late local edit');return result
        with mock.patch.object(baseline_publication, 'publish',side_effect=racing):
            with self.assertRaises(refresh.WorkspaceConflict):self.promote()
        with self.assertRaises(refresh.WorkspaceConflict):self.promote()
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),b'late local edit');self.assertEqual(self.exports,1)

    def test_identity_and_invalid_export_report_do_not_publish(self):
        self.received();pointer=(self.cache.directory/'baseline.json').read_bytes()
        for mode in ('identity','bad-report'):
            with self.subTest(mode=mode):
                self.mode=mode
                with self.assertRaises(ValueError):self.promote()
                self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)
                self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.raw)

    def test_changed_selected_native_record_is_rejected_before_export(self):
        self.received();state,image,_=self.cache.load();image[self.case.oid]=b'a conflicting selected body'
        image['versions']=repository_cache.service_versions(image,state['objects'])
        result=self.cache.publish(image,state);self.case.advance['generation']=result['generation']
        with self.assertRaisesRegex(ValueError,'native contents'):self.promote()
        self.assertEqual(self.exports,0)

    def test_missing_reviewed_workspace_policy_cannot_enable_clean_file_updates(self):
        self.received();self.case.advance.pop('workspace_policy')
        with self.assertRaisesRegex(ValueError,'old receipt'):self.promote()
        self.assertEqual(self.exports,0)

    def test_modified_recovery_plan_cannot_write_working_files(self):
        self.received();replace=refresh.os.replace
        def interrupted(source,target):
            if Path(target)==self.working/'Configuration.xml':raise OSError('interrupted')
            return replace(source,target)
        with mock.patch.object(refresh.os,'replace',side_effect=interrupted):
            with self.assertRaises(OSError):self.promote()
        active=baseline.read(self.cache.directory);plan=Path(active['manifest_file']).parent/'workspace-updates.json'
        plan.write_bytes(plan.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'plan was modified'):self.promote()
        self.assertEqual((self.working/'Configuration.xml').read_bytes(),self.raw)


if __name__=='__main__':unittest.main()
