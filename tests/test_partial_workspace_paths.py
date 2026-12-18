"""Windows path aliases must not turn a case-only rename into deletion."""
import os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import partial_refresh as refresh
from crs_tools.cache import repository_cache


@unittest.skipUnless(os.name=='nt','Windows filename aliases')
class PartialWindowsPathsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.working=root/'working';self.frozen=root/'frozen'
        self.working.mkdir();self.frozen.mkdir()
        self.before='Catalogs/CaseName.xml';self.after='Catalogs/casename.xml'
        path=self.working/self.before;path.parent.mkdir();path.write_bytes(b'old owner')
        target=self.frozen/self.after;target.parent.mkdir();target.write_bytes(b'new owner')
        def files(name,raw):return dict(files={name:dict(sha256=repository_cache.digest(raw),bytes=len(raw),owner_ids=['owner'])})
        self.old=files(self.before,b'old owner');self.new=files(self.after,b'new owner')

    def test_case_only_rename_replaces_one_file_without_unlinking_the_result(self):
        updates=refresh.plan(self.working,self.old,self.new,set())
        self.assertEqual(len(updates),1);self.assertEqual(updates[0]['path'],self.after)
        refresh.apply(self.working,self.frozen,updates)
        self.assertEqual((self.working/self.after).read_bytes(),b'new owner')
        self.assertEqual(list(partial.scan(self.working)),[self.after])
        refresh.apply(self.working,self.frozen,updates)
        self.assertEqual((self.working/self.after).read_bytes(),b'new owner')

    def test_case_only_rename_conflict_preserves_local_bytes(self):
        (self.working/self.before).write_bytes(b'late local work')
        with self.assertRaises(refresh.WorkspaceConflict) as caught:refresh.plan(self.working,self.old,self.new,set())
        self.assertEqual(caught.exception.paths,[self.after]);self.assertEqual(len(caught.exception.updates),1)
        self.assertEqual((self.working/self.before).read_bytes(),b'late local work')


if __name__=='__main__':unittest.main()
