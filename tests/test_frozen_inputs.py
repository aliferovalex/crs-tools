import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SOURCE))
from crs_tools.storage import frozen_inputs


class FrozenInputTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name) / 'snapshot'
        self.name = 'Catalogs/Example.xml'
        self.path = self.base / self.name
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'original')
        self.row = dict(bytes=8, sha256=hashlib.sha256(b'original').hexdigest())

    def read(self):
        return frozen_inputs.frozen_file(self.base, self.name, self.row)

    def test_isolated_import_and_verified_read(self):
        code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from crs_tools.storage.frozen_inputs import frozen_file
path=frozen_file(Path(sys.argv[2]),sys.argv[3],dict(bytes=8,sha256=sys.argv[4]))
assert path.read_bytes()==b'original'
assert not {'partial_compilation', 'crs_tools.build.partial_compilation','partial_baseline', 'partial_workspace', 'crs_tools.exports.partial_baseline','ibcmd_backend', 'crs_tools.build.ibcmd_backend','agent_preparation', 'crs_tools.agent.preparation'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-c', code, str(SOURCE),
                        str(self.base), self.name, self.row['sha256']], check=True)

    def test_manifest_paths(self):
        self.assertEqual(self.read(), self.path)
        for name in (None, '', '.', '..', 'a/../b', 'a/./b', '/absolute', 'a/', 'a//b',
                     'D:/data', 'a:b', 'a\\b', 'a\0b'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Invalid partial export path'):
                frozen_inputs.relative(name)

    def test_conflict_path_validation_does_not_import_workspace_or_compiler(self):
        code = """
import sys
sys.path.insert(0,sys.argv[1])
from crs_tools.agent import cli as agent_cli
params=dict(prepared_directory=sys.argv[2],conflict_sha256='1'*64,
            resolutions=[dict(path='Catalogs/Example.xml',choice='local',expected_local_sha256=None)])
before=set(sys.modules)
agent_cli.validate(dict(schema=1,action='workspace.resolve',profile='fixture',params=params), recovery=True)
assert not {'partial_baseline', 'partial_workspace', 'crs_tools.exports.partial_baseline','ibcmd_backend', 'crs_tools.build.ibcmd_backend','repository_cache', 'crs_tools.cache.repository_cache'} & (sys.modules.keys()-before)
"""
        subprocess.run([sys.executable, '-I', '-c', code, str(SOURCE),
                        str(self.base)], check=True)

    def test_frozen_bytes_verify_the_returned_buffer_in_one_read(self):
        with mock.patch.object(Path, 'read_bytes', return_value=b'original') as read, \
                mock.patch.object(frozen_inputs.resource_limits, 'file_digest') as digest:
            self.assertEqual(frozen_inputs.frozen_bytes(self.base, self.name, self.row), b'original')
            read.assert_called_once_with()
            digest.assert_not_called()
        for data in (b'modified', b'short'):
            with self.subTest(data=data), mock.patch.object(Path, 'read_bytes', return_value=data):
                with self.assertRaisesRegex(ValueError, 'Frozen source file was modified'):
                    frozen_inputs.frozen_bytes(self.base, self.name, self.row)

    def test_missing_size_and_same_size_change(self):
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.read()
        self.path.write_bytes(b'short')
        with self.assertRaisesRegex(ValueError, 'unsafe frozen'):
            self.read()
        self.path.write_bytes(b'modified')
        with self.assertRaisesRegex(ValueError, 'was modified'):
            self.read()

    def test_rejects_file_link_and_parent_redirect_before_hashing(self):
        outside = self.base.parent / 'other.xml'
        resolve = Path.resolve
        with mock.patch.object(frozen_inputs.resource_limits, 'file_digest') as digest:
            with mock.patch.object(Path, 'is_symlink', return_value=True):
                with self.assertRaisesRegex(ValueError, 'unsafe frozen'):
                    self.read()
            with mock.patch.object(Path, 'resolve', lambda p: outside if p == self.path else resolve(p)):
                with self.assertRaisesRegex(ValueError, 'unsafe frozen'):
                    self.read()
            digest.assert_not_called()
