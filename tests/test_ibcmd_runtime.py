"""Verify the supported compiler versions at the shared boundary."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.compiler import ibcmd_runtime as runtime


class CompilerVersionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.exe = Path(temporary.name) / 'ibcmd-rs'
        self.exe.write_bytes(b'compiler')

    def test_rejects_unapproved_or_misreported_versions(self):
        cases = (
            (b'ibcmd-rs 0.7.0', 0, 'Found 0.7.0'),
            (b'ibcmd-rs 0.0.3-alpha', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.0.10-alpha', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.0.13-alpha', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.0.14-alpha.1', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.0.14-alpha', 1, 'Expected a stable'),
            (b'ibcmd 0.0.14-alpha', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.9.0-rc.1', 0, 'Expected a stable'),
            (b'ibcmd 0.9.0', 0, 'Expected a stable'),
            (b'ibcmd-rs 0.9.0', 1, 'Expected a stable'),
        )
        for output, returncode, message in cases:
            with self.subTest(output=output, returncode=returncode):
                result = subprocess.CompletedProcess([], returncode, stdout=output)
                with mock.patch.object(subprocess, 'run', return_value=result):
                    with self.assertRaisesRegex(ValueError, message):
                        runtime.require(self.exe)

    def test_preview_is_specific_to_ibcmd_and_preserves_its_label(self):
        output = subprocess.CompletedProcess([], 0, stdout=b'ibcmd-rs 0.0.14-alpha\r\n')
        with mock.patch.object(subprocess, 'run', return_value=output):
            self.assertEqual(runtime.require(self.exe), '0.0.14-alpha')
            with self.assertRaisesRegex(ValueError, 'Expected a stable'):
                runtime.tool_version.require(self.exe, 'ibcmd-rs', runtime.MINIMUM_VERSION)

    def test_caches_release_info_until_the_executable_is_replaced(self):
        minimum = subprocess.CompletedProcess([], 0, stdout=b'ibcmd-rs 0.9.0\r\n')
        replacement = subprocess.CompletedProcess([], 0, stdout=b'ibcmd-rs 0.10.0+build\n')
        with mock.patch.object(subprocess, 'run', side_effect=(minimum, replacement)) as run:
            self.assertEqual(runtime.require(self.exe), (0, 9, 0))
            self.assertEqual(runtime.require(self.exe), (0, 9, 0))
            run.assert_called_once_with([str(self.exe.resolve()), '--version'], capture_output=True, timeout=15)
            self.exe.write_bytes(b'new compiler')
            self.assertEqual(runtime.require(self.exe), (0, 10, 0))
            self.assertEqual(run.call_count, 2)

    def test_missing_executable_returns_a_configuration_error(self):
        with self.assertRaisesRegex(ValueError, 'executable not found'):
            runtime.require(self.exe.with_name('missing'))
