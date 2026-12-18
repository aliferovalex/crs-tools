"""Local resolution publishes only verified incoming baselines, never a put."""
import copy,sys,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_refresh as fixture
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import partial_refresh as refresh
from crs_tools.workspace import partial_receipts as receipts
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.workspace import workspace_recovery as recovery
from crs_tools.runtime import resource_limits as limits


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.case=fixture.PartialRefreshTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.case.received();self.working=self.case.working;self.path=self.working/'Configuration.xml'
        self.local=self.case.raw.replace(b'CRS851Vendor',b'LocalVendor')
        self.assertTrue(self.local!=self.case.raw);self.path.write_bytes(self.local)
        with self.assertRaises(refresh.WorkspaceConflict):self.case.promote()
        update=self.case.case.advance
        self.request={key:update[key] for key in ('cache_directory','receipt_id','receipt_sha256','workspace_policy')}
        self.request.update(packet_sha256=repository_cache.digest(self.case.case.packet),
            binding={key:self.case.source.state[key] for key in ('repository_id','platform')})

    def inspect(self,**extra):return recovery.inspect(dict(self.request,**extra))

    def resolve(self,choice='local',report=None,**extra):
        report=report or self.inspect();row=report['files'][0]
        selected=dict(path=row['path'],choice=choice,expected_local_sha256=row['current_local_sha256'],**extra)
        return recovery.resolve(dict(self.request,conflict_sha256=report['conflict_sha256'],resolutions=[selected]))

    def test_base_local_incoming_are_saved_and_local_choice_stays_an_edit(self):
        report=self.inspect();row=report['files'][0]
        self.assertEqual(Path(row['base_file']).read_bytes(),self.case.raw)
        self.assertEqual(Path(row['local_file']).read_bytes(),self.local)
        self.assertEqual(Path(row['incoming_file']).read_bytes(),self.case.incoming)
        with mock.patch.object(recovery.refresh.Driver,'execute',side_effect=AssertionError('No compiler during resolution')):
            result=self.resolve(report=report)
        self.assertTrue(result['updated']);self.assertFalse(result['repository_writes'] or result['commit_replayed'])
        self.assertEqual(self.path.read_bytes(),self.local)
        active=baseline.read(self.case.cache.directory,verify_all_files=True)
        self.assertEqual((Path(active['baseline_directory'])/'Configuration.xml').read_bytes(),self.case.incoming)
        self.assertTrue(self.resolve(report=report)['already_resolved'])

    def test_accept_incoming_keeps_local_backup(self):
        report=self.inspect();result=self.resolve('incoming',report)
        self.assertTrue(result['workspace_updated']);self.assertEqual(self.path.read_bytes(),self.case.incoming)
        self.assertEqual(Path(report['files'][0]['local_file']).read_bytes(),self.local)

    def test_merged_file_and_crash_recovery_do_not_require_original_merge_source(self):
        report=self.inspect();source=self.case.source.work/'merged.xml'
        merged=self.case.incoming.replace(b'CRS851Vendor',b'MergedVendor');source.write_bytes(merged)
        selection=dict(source_file=str(source),source_sha256=repository_cache.digest(merged))
        replace=recovery.os.replace
        def interrupted(before,after):
            if Path(after)==self.working/partial.MARKER:raise OSError('interrupted marker')
            return replace(before,after)
        with mock.patch.object(recovery.os,'replace',side_effect=interrupted):
            with self.assertRaisesRegex(OSError,'interrupted marker'):self.resolve('file',report,**selection)
        self.assertEqual(self.path.read_bytes(),merged);source.unlink()
        result=self.resolve('file',report,**selection)
        self.assertTrue(result['updated']);self.assertFalse(result['already_resolved'])
        self.path.write_bytes(b'edit after completed resolution')
        self.assertTrue(self.resolve('file',report,**selection)['already_resolved'])
        self.assertEqual(self.path.read_bytes(),b'edit after completed resolution')

    def test_changed_working_file_report_and_merge_checksum_refuse_writes(self):
        report=self.inspect();pointer=(self.case.cache.directory/'baseline.json').read_bytes()
        self.path.write_bytes(b'later local edit')
        with self.assertRaisesRegex(ValueError,'Local conflict file changed'):self.resolve('incoming',report)
        self.assertEqual(self.path.read_bytes(),b'later local edit')
        self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)
        current=self.inspect(refresh=True)
        with self.assertRaisesRegex(ValueError,'report changed'):self.resolve('incoming',report)
        source=self.case.source.work/'merged.xml';source.write_bytes(b'actual content')
        with self.assertRaisesRegex(ValueError,'checksum changed'):
            self.resolve('file',current,source_file=str(source),source_sha256='0'*64)

    def test_tampered_snapshot_and_new_cache_generation_cannot_be_accepted(self):
        report=self.inspect();path=Path(report['files'][0]['local_file']);raw=path.read_bytes();path.write_bytes(b'tampered backup')
        with self.assertRaisesRegex(ValueError,'[Ff]rozen'):self.inspect()
        path.write_bytes(raw);state,image,_=self.case.cache.load();self.case.cache.publish(image,state)
        with self.assertRaisesRegex(ValueError,'Cache changed'):self.resolve('local',report)
        self.assertEqual(self.path.read_bytes(),self.local)

    def test_user_can_preserve_an_absent_local_file_as_sparse(self):
        self.path.unlink();report=self.inspect(refresh=True)
        self.assertIsNone(report['files'][0]['current_local_sha256'])
        result=self.resolve('local',report);self.assertTrue(result['updated']);self.assertFalse(self.path.exists())

    def test_resolution_can_explicitly_restore_incoming_after_local_removal(self):
        self.path.unlink();report=self.inspect(refresh=True);self.resolve('incoming',report)
        self.assertEqual(self.path.read_bytes(),self.case.incoming)

    def test_snapshot_rediscovery_and_clean_interruption_resume_do_not_reuse_stale_candidate(self):
        old_report=self.inspect();self.path.write_bytes(self.case.raw)
        replace=recovery.os.replace
        def interrupted(before,after):
            if Path(after)==self.working/partial.MARKER:raise OSError('marker interrupted')
            return replace(before,after)
        with mock.patch.object(recovery.os,'replace',side_effect=interrupted):
            with self.assertRaises(OSError):self.case.promote()
        fresh=self.inspect();self.assertNotEqual(fresh['candidate_id'],old_report['candidate_id'])
        self.assertTrue(fresh['baseline_active']);self.assertFalse(fresh['workspace_updated'])
        self.assertEqual(fresh['files'],[])
        result=recovery.resolve(dict(self.request,conflict_sha256=fresh['conflict_sha256'],resolutions=[]))
        self.assertTrue(result['updated']);self.assertEqual(self.path.read_bytes(),self.case.incoming)

    def test_resolution_respects_aggregate_file_budget_before_publishing(self):
        report=self.inspect();pointer=(self.case.cache.directory/'baseline.json').read_bytes()
        with limits.scope(dict(export_total_bytes=1)):
            with self.assertRaisesRegex(ValueError,'byte limits'):self.resolve('local',report)
        self.assertEqual((self.case.cache.directory/'baseline.json').read_bytes(),pointer)
        self.assertEqual(self.path.read_bytes(),self.local)

    def test_conflict_after_pointer_publication_can_be_resolved_locally(self):
        # Complete the original pending conflict first; then model a marker
        # interruption with a fresh fixture to exercise the already-active case.
        self.case.doCleanups();self.case=fixture.PartialRefreshTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.case.received();self.working=self.case.working;self.path=self.working/'Configuration.xml'
        publish=baseline_publication.publish
        def racing(*args):
            result=publish(*args);self.path.write_bytes(b'late edit after pointer');return result
        with mock.patch.object(baseline_publication, 'publish',side_effect=racing):
            with self.assertRaises(refresh.WorkspaceConflict):self.case.promote()
        update=self.case.case.advance
        self.request={key:update[key] for key in ('cache_directory','receipt_id','receipt_sha256','workspace_policy')}
        self.request.update(packet_sha256=repository_cache.digest(self.case.case.packet),
            binding={key:self.case.source.state[key] for key in ('repository_id','platform')})
        report=self.inspect();self.assertTrue(report['baseline_active'])
        result=self.resolve('local',report);self.assertTrue(result['updated'])
        self.assertEqual(self.path.read_bytes(),b'late edit after pointer');self.assertEqual(self.case.exports,1)


if __name__=='__main__':unittest.main()
