"""Sparse compiled deltas preserve opaque data; readback proves every stream."""
import base64,copy,hashlib,sys,tempfile,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.repository import external_data
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as s
from crs_tools.formats.native_storage_file import FileStorage
from test_repository_cache import CHILD,ROOT,OLD,NEW,docs,snapshot


class SparseContentTests(unittest.TestCase):
    def setUp(self):
        self.module=CHILD+'.0';self.opaque=CHILD+'.1';self.added=CHILD+'.2'
        self.saved=docs(CHILD,ROOT,streams={self.module:OLD,self.opaque:OLD})

    def test_sparse_update_addition_and_explicit_deletion(self):
        entry=native_content.compiled_stream_updates(copy.deepcopy(self.saved),self.saved,b'body',CHILD,
                                                     {self.module:None,self.added:b'new'})
        self.assertEqual([name for name,_ in entry.streams],[self.added])
        self.assertEqual({row['name']:row['action'] for row in entry.externals},{self.opaque:0,self.added:1})
        self.assertEqual(next(row for row in entry.externals if row['name']==self.opaque)['version'],uuid.UUID(OLD).bytes_le.hex()+'00000000')
        self.assertEqual(s.render(self.saved[2]),'{0}')

    def test_sparse_updates_reject_foreign_owners_absent_deletion_and_nonbytes(self):
        for updates in ({ROOT+'.0':b'foreign'},{self.added:None},{self.module:'text'}):
            with self.subTest(updates=list(updates)),self.assertRaises(ValueError):
                native_content.compiled_stream_updates(copy.deepcopy(self.saved),self.saved,b'body',CHILD,updates)

    def test_full_adapter_keeps_source_completeness_and_noop_checks(self):
        with self.assertRaisesRegex(ValueError,'Missing source'):
            native_content.compiled_stream_changes(copy.deepcopy(self.saved),self.saved,b'body',CHILD,
                                                  {self.module:b'old'},{self.module:b'new'},{self.module})
        before={self.module:b'old',self.opaque:b'opaque'}
        entry=native_content.compiled_stream_changes(copy.deepcopy(self.saved),self.saved,b'body',CHILD,before,before,{self.module})
        self.assertEqual(entry.streams,[]);self.assertTrue(all(row['action']==0 for row in entry.externals))


class ReadbackProofTests(unittest.TestCase):
    def setUp(self):
        self.changed=CHILD+'.0';self.opaque=CHILD+'.1';self.body=b'{1,"body"}';self.module=b'new module'
        self.saved=docs(CHILD,ROOT,streams={self.changed:NEW,self.opaque:OLD})
        self.streams={self.changed:self.module,self.opaque:b'opaque content'}
        self.proof=dict(id=CHILD,body_sha256=commit_artifacts.digest(self.body),streams=[
            dict(name=self.changed,sha256=commit_artifacts.digest(self.module)),
            dict(name=self.opaque,version=uuid.UUID(OLD).bytes_le.hex()+'00000000')])

    def source(self):return base64.b64decode(snapshot(CHILD,self.saved,self.body,self.streams))

    def test_mixed_proof_checks_full_manifest_without_decoding_preserved_data(self):
        inflate=s.inflate
        def checked(raw):
            if raw==s.compress(self.streams[self.opaque]):raise AssertionError('Preserved payload decoded')
            return inflate(raw)
        with mock.patch.object(s,'inflate',side_effect=checked):commit_artifacts.verify_contents(self.source(),CHILD,self.proof)

    def test_file_readback_never_materializes_preserved_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'snapshot.bin';path.write_bytes(self.source());source=FileStorage(path)
            key=hashlib.sha1(s.compress(self.streams[self.opaque])).hexdigest();read=FileStorage.__getitem__
            def checked(instance,name):
                if name==key:raise AssertionError('Preserved payload materialized')
                return read(instance,name)
            with mock.patch.object(FileStorage,'__getitem__',checked):commit_artifacts.verify_contents(source,CHILD,self.proof)

    def test_changed_hash_preserved_version_body_and_full_coverage_are_required(self):
        cases=[]
        for kind in ('hash','version','body','missing-proof'):
            proof=copy.deepcopy(self.proof)
            if kind=='hash':proof['streams'][0]['sha256']='0'*64
            elif kind=='version':proof['streams'][1]['version']=uuid.UUID(NEW).bytes_le.hex()+'00000000'
            elif kind=='body':proof['body_sha256']='0'*64
            else:proof['streams'].pop()
            cases.append((kind,proof))
        for kind,proof in cases:
            with self.subTest(kind=kind),self.assertRaisesRegex(commit_artifacts.CommitError,'native contents differ'):
                commit_artifacts.verify_contents(self.source(),CHILD,proof)
        self.streams.pop(self.opaque)
        commit_artifacts.verify_contents(self.source(),CHILD,self.proof)
        self.streams.pop(self.changed)
        with self.assertRaisesRegex(commit_artifacts.CommitError,'native contents differ'):
            commit_artifacts.verify_contents(self.source(),CHILD,self.proof)

    def test_body_only_readback_still_proves_every_preserved_stream_version(self):
        self.streams.clear()
        self.proof['streams'][0]=dict(name=self.changed,version=uuid.UUID(NEW).bytes_le.hex()+'00000000')
        commit_artifacts.verify_contents(self.source(),CHILD,self.proof)
        self.saved[0][11][-1]=s.atom(NEW)
        with self.assertRaisesRegex(commit_artifacts.CommitError,'native contents differ'):
            commit_artifacts.verify_contents(self.source(),CHILD,self.proof)

    def test_ambiguous_duplicate_or_malformed_proof_is_rejected(self):
        for row in (dict(name=self.changed),dict(name=self.changed,sha256='0'*64,version='0'*40),dict(name=self.changed,version='bad')):
            with self.subTest(row=row),self.assertRaises(commit_artifacts.CommitError):
                commit_artifacts.validate_stream_proof(dict(streams=[row]))
        with self.assertRaisesRegex(commit_artifacts.CommitError,'stream name'):
            commit_artifacts.validate_stream_proof(dict(streams=self.proof['streams']*2))


if __name__=='__main__':unittest.main()
