"""Default budgets, per-profile overrides and streaming boundaries."""
import tempfile
import unittest
from pathlib import Path

from crs_tools.formats import cf_records
from crs_tools.exports import configuration_export
from crs_tools.compiler import export_xml
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata
from crs_tools.formats import native_storage_file
from crs_tools.changes import preparation_journal
from crs_tools.runtime import resource_limits as limits


class ResourceLimitsTests(unittest.TestCase):
    def test_default_budgets_and_consumers(self):
        gib = 1024 ** 3
        expected = dict(message_bytes=8*gib, storage_bytes=4*gib, record_bytes=4*gib,
                        cf_bytes=4*gib, image_bytes=8*gib, export_file_bytes=4*gib,
                        export_total_bytes=16*gib, export_files=262144, packet_bytes=4*gib,
                        module_bytes=16*1024**2, read_context_bodies=256)
        with limits.scope({}):
            self.assertEqual({key: limits.get(key) for key in expected}, expected)
            self.assertEqual(native_metadata.MAX_BYTES, expected['record_bytes'])
            self.assertEqual(native_metadata.MAX_STORAGE_BYTES, expected['storage_bytes'])
            self.assertEqual(cf_records.MAX_CF_BYTES, expected['cf_bytes'])
            self.assertEqual(cf_records.MAX_IMAGE_BYTES, expected['image_bytes'])
            self.assertEqual(preparation_journal.MAX_PACKET, expected['packet_bytes'])
            self.assertEqual(module_commit.MAX_MODULE_BYTES, expected['module_bytes'])
            native_storage_file.check_record_length(4*gib, limits.get('record_bytes'))
            with self.assertRaises(ValueError):
                native_storage_file.check_record_length(4*gib+1, limits.get('record_bytes'))

    def test_large_record_and_explicit_limit(self):
        old = 16*1024**2
        raw = b'x' * (old + 1)
        packed = native_metadata.compress(raw)
        with limits.scope({}):
            self.assertEqual(native_metadata.inflate(packed), raw)
            with limits.scope(dict(record_bytes=old)):
                with self.assertRaises(native_metadata.OversizedNativeRecord):
                    native_metadata.inflate(packed)
            with self.assertRaises(ValueError):
                native_metadata.inflate(packed + b'junk')
            self.assertEqual(native_metadata.inflate(packed), raw)

    def test_file_backed_transfer_preserves_explicit_limits_only(self):
        for key in ('storage_bytes', 'message_bytes', 'cf_bytes', 'image_bytes',
                    'export_total_bytes', 'export_files', 'packet_bytes'):
            with self.subTest(key=key), limits.scope({}):
                self.assertIsNone(limits.get(key, file_backed=True))
                with limits.scope({key: 123}):
                    self.assertEqual(limits.get(key, file_backed=True), 123)
                self.assertIsNone(limits.get(key, file_backed=True))

    def test_export_budgets_are_independent(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'Configuration.xml'
            path.write_bytes(b'<root/>')
            with limits.scope(dict(record_bytes=1, export_file_bytes=7)):
                self.assertEqual(export_xml.read(path), '<root/>')
                self.assertEqual(configuration_export.index_files(temp, file_backed=False)[path.name], b'<root/>')
            with limits.scope(dict(export_file_bytes=6)):
                with self.assertRaises(ValueError):
                    export_xml.read(path)
            with limits.scope(dict(export_total_bytes=6)):
                with self.assertRaises(ValueError):
                    configuration_export.index_files(temp, file_backed=False)
