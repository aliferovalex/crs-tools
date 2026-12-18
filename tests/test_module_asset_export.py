"""Regression coverage for readable native modules omitted by ibcmd-rs."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.exports import module_asset_export
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import resource_limits as limits


FIXTURE = Path(__file__).parent/'fixtures'/'native_recalculation_module.json'
VERSION = 'dafafee0-85dc-41db-a567-261d8dac4cce'


class ModuleAssetExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.source = base/'source.cf'
        self.directory = base/'xml'
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.oid = fixture['object_id']
        self.key = self.oid+'.0'
        self.module_name = fixture['path'][:-4]+'/Ext/RecordSetModule.bsl'
        self.module = self.directory/self.module_name
        self.raw_module = base64.b64decode(fixture['module'])
        self.write_cf(base64.b64decode(fixture['stream']))
        declaration = self.directory/fixture['path']
        declaration.parent.mkdir(parents=True)
        declaration.write_text(fixture['xml'], encoding='utf-8')
        self.row = dict(logical_name=self.key, logical_key=self.key, part_count=1,
                        disposition='opaque', outputs=[])
        declaration_row = dict(logical_name=self.oid, logical_key=self.oid, part_count=1,
                               disposition='supported', outputs=[fixture['path']])
        self.storage = dict(schema_version=1, supported=1, opaque=1, entries=[declaration_row, self.row])
        self.report = dict(command='export', schema_version=1, input=str(self.source),
                           output_dir=str(self.directory), export=dict(files_written=1, storage=self.storage))

    def write_cf(self, raw, *, name='CRSAPI_Recalculation'):
        versions = ['', 'root', 'version', 'versions', self.oid, self.key]
        stamps = [atom for key in versions for atom in (native.atom(key, True), native.atom(VERSION))]
        definition = native.text_bytes([[native.atom(3),
            [native.atom(1), native.atom(0), native.atom(self.oid)], native.atom(name, True)]])
        cf_records.write_cf(self.source, {
            'root': native.text_bytes([[native.atom(2), native.atom(self.oid)]]),
            'version': b'service',
            'versions': native.text_bytes([[native.atom(1), native.atom(len(versions)), *stamps]]),
            self.oid: definition,
            self.key: raw,
        })

    def make_index(self, stamp):
        path = self.directory/module_asset_export.INDEX
        path.parent.mkdir()
        path.write_text(f'{module_asset_export.INDEX_HEADER}\nbase\t{limits.file_digest(self.source)}\n'
                        f'dialect\t2.21\nwritten\t0\nversion\t{self.key}\t{stamp}\n', encoding='utf-8')
        return path

    def test_recovers_bsl_and_index_without_changing_original_cf(self):
        index = self.make_index(uuid.UUID(VERSION).bytes_le.hex()+'00000000')
        before = self.source.read_bytes()
        module_asset_export.supplement(self.source, self.directory, self.report, indexed=True)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(self.module.read_bytes(), self.raw_module)
        self.assertEqual(self.row['outputs'], [self.module_name])
        self.assertEqual(self.row['disposition'], 'supported')
        self.assertEqual((self.storage['supported'], self.storage['opaque']), (2, 0))
        self.assertEqual(self.report['export']['files_written'], 2)
        self.assertTrue(index.read_text(encoding='utf-8').endswith(f'\t{self.key}\t0.0\t{self.module_name}\n'))

    def test_rejects_index_for_other_native_version_before_writing(self):
        index = self.make_index('f'*40)
        before = index.read_bytes()
        with self.assertRaisesRegex(ValueError, 'index version differs'):
            module_asset_export.supplement(self.source, self.directory, self.report, indexed=True)
        self.assertEqual(index.read_bytes(), before)
        self.assertFalse(self.module.exists())
        self.assertEqual(self.row['disposition'], 'opaque')

    def test_preserves_unconfirmed_owner_and_protected_stream(self):
        for raw, name in ((self.raw_module, 'DifferentOwner'), (b'protected', 'CRSAPI_Recalculation')):
            with self.subTest(name=name):
                self.write_cf(raw, name=name)
                module_asset_export.supplement(self.source, self.directory, self.report)
                self.assertFalse(self.module.exists())
                self.assertEqual(self.row['disposition'], 'opaque')
