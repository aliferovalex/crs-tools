"""Only verified unchanged CF generations may bypass full hashing."""
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from crs_tools.storage import cf_integrity
from crs_tools.cache import repository_cache as cache


class CFIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.path=self.root/'generations'/('a'*32)/'base.cf'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'original')
        self.proof=self.root/cf_integrity.PROOF
        self.basis=dict(base_cf=str(self.path),cf_sha256=cache.digest(b'original'))

    def prepare(self):
        with cache.preparation_generation(self.basis):
            for _ in range(3):
                if cache.cf_digest(self.path)!=self.basis['cf_sha256']:
                    raise ValueError('Frozen baseline CF was modified')

    def test_no_os_evidence_requires_a_hash_for_every_operation(self):
        with patch.object(cf_integrity,'pin',side_effect=lambda path:nullcontext(None)), \
             patch.object(cache.limits,'file_digest',wraps=cache.limits.file_digest) as digest:
            self.prepare()
            self.prepare()
            self.assertEqual(digest.call_count,2)
            self.assertFalse(self.proof.exists())
            self.path.write_bytes(b'modified')
            with self.assertRaisesRegex(ValueError,'modified'):
                self.prepare()

    def require_pin(self):
        with cf_integrity.pin(self.path) as evidence:
            if not evidence:
                self.skipTest('No local NTFS file USN available')

    def test_cold_then_warm_and_audit(self):
        self.require_pin()
        with patch.object(cache.limits,'file_digest',wraps=cache.limits.file_digest) as digest:
            self.prepare()
            self.assertEqual(digest.call_count,1)
            self.prepare()
            self.assertEqual(digest.call_count,1)
            cache.cf_digest(self.path)
            self.assertEqual(digest.call_count,2)

    def test_published_hash_and_pinned_generation(self):
        self.require_pin()
        self.assertEqual(cache.published_digest(self.path),self.basis['cf_sha256'])
        with patch.object(cache.limits,'file_digest',side_effect=AssertionError('rehashed')):
            with cache.preparation_generation(self.basis):
                self.assertEqual(cache.cf_digest(self.path),self.basis['cf_sha256'])
                with self.assertRaises(PermissionError):
                    self.path.write_bytes(b'modified')
                with self.assertRaises(PermissionError):
                    self.path.rename(self.root/'replaced.cf')
        self.path.write_bytes(b'modified')

    def test_changed_bytes_with_restored_time_and_stale_proof(self):
        self.require_pin()
        self.prepare()
        original=self.path.stat()
        self.path.write_bytes(b'modified')
        os.utime(self.path,ns=(original.st_atime_ns,original.st_mtime_ns))
        self.assertEqual(self.path.stat().st_mtime_ns,original.st_mtime_ns)
        with self.assertRaisesRegex(ValueError,'modified'):
            self.prepare()

    def test_replacement_and_tampered_proof_fall_back_to_full_hash(self):
        self.require_pin()
        self.prepare()
        with patch.object(cache.limits,'file_digest',wraps=cache.limits.file_digest) as digest:
            self.proof.write_bytes(b'not a proof')
            self.prepare()
            self.assertEqual(digest.call_count,1)
            self.prepare()
            self.assertEqual(digest.call_count,1)
            other=self.root/'new.cf'
            other.write_bytes(b'original')
            other.replace(self.path)
            self.prepare()
            self.assertEqual(digest.call_count,2)
            self.basis['cf_sha256']='a'*64
            with self.assertRaisesRegex(ValueError,'modified'):
                self.prepare()
            self.assertEqual(digest.call_count,3)

    def test_proof_cannot_be_used_for_another_generation(self):
        self.require_pin()
        self.prepare()
        new=self.root/'generations'/('b'*32)
        self.path.parent.rename(new)
        self.path=new/'base.cf'
        self.basis['base_cf']=str(self.path)
        with patch.object(cache.limits,'file_digest',wraps=cache.limits.file_digest) as digest:
            self.prepare()
            self.assertEqual(digest.call_count,1)

    def test_optional_proof_storage_unavailable(self):
        self.require_pin()
        with patch.object(cf_integrity,'_protect',side_effect=OSError('unavailable')), \
             patch.object(cache.limits,'file_digest',wraps=cache.limits.file_digest) as digest:
            self.prepare()
            self.prepare()
            self.assertEqual(digest.call_count,2)
            self.assertFalse(self.proof.exists())
