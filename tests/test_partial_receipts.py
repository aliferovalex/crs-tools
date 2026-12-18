"""Promotion uses confirmed native contents and immutable submitted whole files."""
import base64,copy,json,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_compilation as fixture
from crs_tools.exports import export_snapshot
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace import partial_receipts as receipts
from crs_tools.workspace import workspace_recovery
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache


class PartialReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case=fixture.PartialCompilationTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.source=self.case.case;self.cache=repository_cache.Cache(self.source.cache)
        state=self.source.state
        state['entries']={name:repository_cache.digest(raw) for name,raw in self.case.original_image.items()}
        self.state_file=self.source.cf.parent/'repository-state.json'
        self.state_file.write_text(json.dumps(state),encoding='utf-8')
        (self.cache.directory/'current.json').write_text(json.dumps(dict(generation=state['generation'],state_sha256=repository_cache.digest(self.state_file.read_bytes()))))
        self.case.edit();self.compiled=self.case.compile();self.directory=Path(self.compiled['review_file']).parent
        self.packet=b'exact prepared native packet';self.oid=self.source.selected;self.local=str(uuid.uuid4())
        row=state['objects'][self.oid]
        self.dto=dict(review=dict(packet_sha256=repository_cache.digest(self.packet),compilation_sha256=self.compiled['review_sha256']),
            changed_ids=[self.oid],new_ids=[],removed_ids=[],repository_version=state['repository_version'],
            descriptions=[dict(id=self.oid,class_id=row['class_id'],parent_id=row['parent_id'],local=uuid.UUID(self.local).bytes_le.hex()+'78563412')],
            externals=[dict(object_id=self.oid,name=name,action=0,version=uuid.UUID(value).bytes_le.hex()+'00000000') for name,value in row['externals'].items()],
            verification=[dict(id=self.oid,body_sha256=repository_cache.digest(b'compiled native body'),streams=[])])
        self.request=dict(cache_directory=str(self.cache.directory),compilation_directory=str(self.directory),
            review_sha256=self.compiled['review_sha256'],executable='compiler',python=sys.executable)

    def register(self):
        update=receipts.register(self.request,self.dto,self.packet)
        self.pending=self.cache.directory/'pending'/update['receipt_id']
        self.advance=dict(update,mode='advance',packet=base64.b64encode(self.packet).decode())
        return update

    def received(self,*,unrelated=False,wrong_version=False):
        image=cf_records.read_cf(self.directory/'compiled.cf');state=copy.deepcopy(self.source.state)
        state['repository_version']=str(uuid.uuid4());state['objects'][self.oid]['local']=str(uuid.uuid4()) if wrong_version else self.local
        if unrelated:image[self.source.missing]=b'concurrent new body'
        image['versions']=repository_cache.service_versions(image,state['objects'])
        result=self.cache.publish(image,state);self.advance['generation']=result['generation']
        return result

    def promote(self):
        with mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Full native image decoded')),\
             mock.patch.object(Driver,'execute',side_effect=AssertionError('Promotion invoked compiler')):
            return baseline.run(self.advance)

    def test_confirmed_submission_promotes_and_preserves_later_working_edits(self):
        old=self.case.basis;old_marker=(self.case.working/partial.MARKER).read_bytes()
        self.register();self.received()
        path=self.case.working/self.case.definition;path.write_bytes(b'new unsent local work')
        result=self.promote();self.assertTrue(result['updated'] and result['committed'])
        self.assertNotEqual(result['baseline_id'],old['baseline_id'])
        self.assertEqual(path.read_bytes(),b'new unsent local work')
        self.assertIn(b'whole XML edit',(Path(result['baseline_directory'])/self.case.definition).read_bytes())
        self.assertNotEqual((self.case.working/partial.MARKER).read_bytes(),old_marker)
        self.assertEqual(baseline.read(self.cache.directory,verify_all_files=True)['baseline_id'],result['baseline_id'])
        data=partial.verify(Path(result['manifest_file']).parent,result)
        self.assertEqual(data['objects'][self.oid]['local_version'],self.local)
        self.assertEqual(data['objects'][self.source.missing]['representation'],'unavailable')
        self.assertEqual((Path(old['baseline_directory'])/partial.MARKER).read_bytes(),old_marker)
        frozen=Path(result['baseline_directory']);state,_=self.cache.load_state()
        self.assertEqual(export_snapshot.version_map({'ConfigDumpInfo.xml':(frozen/'ConfigDumpInfo.xml').read_bytes()}),export_snapshot.expected_versions(state))

    def test_next_plan_uses_promoted_basis_ignoring_old_working_dump_info(self):
        self.register();self.received();result=self.promote()
        request=dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=result['baseline_id'])
        planned=baseline.run(request);self.assertFalse(planned['has_changes'])
        path=self.case.working/self.case.definition;raw=path.read_bytes();path.write_bytes(raw.replace(b'whole XML edit',b'next edit'))
        planned=baseline.run(request);self.assertEqual(planned['object_ids'],[self.oid])

    def test_no_confirmation_and_wrong_version_do_not_publish(self):
        self.register();pointer=(self.cache.directory/'baseline.json').read_bytes()
        self.advance['generation']=self.source.state['generation']
        with self.assertRaisesRegex(ValueError,'not confirmed'):self.promote()
        self.received(wrong_version=True)
        with self.assertRaisesRegex(ValueError,'object versions'):self.promote()
        self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_old_receipt_does_not_gain_unapproved_working_file_updates(self):
        self.register()
        path=self.pending/'receipt.json';receipt=json.loads(path.read_text(encoding='utf-8'));receipt.pop('workspace_policy')
        partial.json_file(path,receipt);self.advance['receipt_sha256']=repository_cache.digest(path.read_bytes())
        self.received(unrelated=True);pointer=(self.cache.directory/'baseline.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'native contents'):self.promote()
        self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_unselected_version_only_change_keeps_its_representation_and_refreshes_versions(self):
        self.register();self.received()
        state,image,_=self.cache.load();oid=self.source.missing;version=str(uuid.uuid4())
        state['objects'][oid]['local']=version;image['versions']=repository_cache.service_versions(image,state['objects'])
        current=self.cache.publish(image,state);self.advance['generation']=current['generation']
        result=self.promote();data=partial.verify(Path(result['manifest_file']).parent,result)
        self.assertEqual(data['objects'][oid]['local_version'],version)
        self.assertEqual(data['objects'][oid]['representation'],'unavailable')

    def test_changed_frozen_file_and_newer_active_basis_cannot_be_overwritten(self):
        self.register();self.received();path=Path(self.case.basis['baseline_directory'])/self.case.definition
        raw=path.read_bytes();path.write_bytes(b'tampered frozen XML')
        with self.assertRaisesRegex(ValueError,'[Ff]rozen'):self.promote()
        path.write_bytes(raw);result=self.promote()
        # A different receipt claiming the original basis cannot replace the
        # successfully promoted current one.
        receipt_path=self.pending/'receipt.json';receipt=json.loads(receipt_path.read_text(encoding='utf-8'))
        key='f'*32;folder=self.cache.directory/'pending'/key;folder.mkdir()
        receipt['receipt_id']=key;partial.json_file(folder/'receipt.json',receipt)
        self.advance.update(receipt_id=key,receipt_sha256=repository_cache.digest((folder/'receipt.json').read_bytes()))
        with self.assertRaisesRegex(ValueError,'baseline changed'):self.promote()
        self.assertEqual(baseline.read(self.cache.directory)['baseline_id'],result['baseline_id'])

    def test_tampered_submission_cannot_register_or_promote(self):
        path=self.directory/'submitted'/self.case.definition;original=path.read_bytes();path.write_bytes(b'modified submitted XML')
        with self.assertRaisesRegex(ValueError,'snapshot was modified'):self.register()
        path.write_bytes(original);self.register();self.received()
        (self.pending/'submitted'/self.case.definition).write_bytes(b'changed pending submission')
        with self.assertRaisesRegex(ValueError,'snapshot was modified'):self.promote()
        self.assertEqual(baseline.read(self.cache.directory)['baseline_id'],self.case.basis['baseline_id'])

    def test_packet_mismatch_cannot_advance(self):
        self.register();self.received();self.advance['packet']=base64.b64encode(b'another packet').decode()
        with self.assertRaisesRegex(ValueError,'Packet differs'):self.promote()

    def test_pointer_marker_interruption_recovers_without_second_publication(self):
        self.register();self.received();old=(self.case.working/partial.MARKER).read_bytes()
        replace=workspace_recovery.os.replace
        def interrupt(source,target):
            if Path(target).name==partial.MARKER:raise OSError('interrupted marker update')
            return replace(source,target)
        with mock.patch.object(workspace_recovery.os,'replace',side_effect=interrupt):
            with self.assertRaisesRegex(OSError,'interrupted'):self.promote()
        active=baseline.read(self.cache.directory);self.assertEqual(active['receipt_id'],self.advance['receipt_id'])
        self.assertEqual((self.case.working/partial.MARKER).read_bytes(),old)
        result=self.promote();self.assertEqual(result['baseline_id'],active['baseline_id'])
        pointer=(self.cache.directory/'baseline.json').read_bytes();self.promote()
        self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)
        self.assertEqual((self.case.working/partial.MARKER).read_bytes(),(Path(result['baseline_directory'])/partial.MARKER).read_bytes())

    def test_foreign_marker_and_receipt_are_never_overwritten(self):
        self.register();self.received();marker=self.case.working/partial.MARKER;marker.write_bytes(b'another workspace')
        with self.assertRaisesRegex(ValueError,'marker changed'):self.promote()
        self.assertEqual(marker.read_bytes(),b'another workspace')
        self.advance['receipt_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'receipt checksum'):self.promote()


if __name__=='__main__':unittest.main()
