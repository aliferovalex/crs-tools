"""Verify container data independently of compiler execution and XML conversion."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.changes import extension_image


FIXTURES = Path(__file__).with_name('fixtures')
CF = FIXTURES / 'cf_adopted_catalog_main_851.cf'
CFE = FIXTURES / 'cfe_catalog_predefined_851' / 'with-items.cfe'


class RecordLayerTests(unittest.TestCase):
    def test_real_main_cf_with_service_value_can_supply_an_adopted_object(self):
        from crs_tools.changes.extension_inherited_fields import MainCF

        catalog = 'b4b86818-cac6-4297-91ac-892430772b59'
        with cf_records.open_cf_records(CF) as read, MainCF(CF, '8.5.1.1529') as main:
            root = read('root')[1]
            self.assertIn(b'\r', root)
            cf_records.require_root(root, 'dbce6d2f-1ace-431c-b0e9-f84d3fe84d65')
            self.assertEqual(main.body(catalog, 'Catalog'), read(catalog)[1])

    def test_select_and_replace_in_isolated_process(self):
        code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from crs_tools.formats import cf_records
source, target = map(Path, sys.argv[2:])
proofs, service = cf_records.record_fingerprints(source)
cf_records.replace_records(source, target, {'probe': b'changed'}, expected_source=proofs)
assert cf_records.read_records(target, {'probe'}) == {'probe': b'changed'}
assert cf_records.record_fingerprints(target)[1] == service
assert not {'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'ibcmd_runtime', 'crs_tools.compiler.ibcmd_runtime', 'compiled_image', 'repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
"""
        with tempfile.TemporaryDirectory() as work:
            subprocess.run([sys.executable, '-I', '-c', code, str(Path(cf_records.__file__).resolve().parents[2]),
                            str(CF), str(Path(work) / 'changed.cf')], check=True)

    def test_cfe_packed_replacement_keeps_native_manifest_versions(self):
        required = {extension_image.MANIFEST}
        source = extension_image.read(CFE)
        proofs, service = cf_records.record_fingerprints(CFE, required=required)
        key, = (name for name in proofs if name.endswith('.1c'))
        with cf_records.open_cf_records(CFE, required=required) as read:
            packed, _ = read(key)
        update = cf_records.RecordUpdate(len(packed), proofs[key]['sha256'], lambda: packed)
        for wide in (False, True):
            with self.subTest(wide=wide), tempfile.TemporaryDirectory() as work:
                target = Path(work) / 'output.cfe'
                with mock.patch.object(cf_records, 'FORMAT15_OFFSET_LIMIT', 1 if wide else 2**31-1):
                    cf_records.replace_records(CFE, target, {}, packed_updates={key: update},
                                               required=required, expected_source=proofs, file_backed=True)
                with target.open('rb') as handle:
                    self.assertEqual(cf_records.primary_container_offset(handle),
                                     cf_records.FORMAT16_BASE_OFFSET if wide else 0)
                self.assertEqual(cf_records.record_fingerprints(target, required=required), (proofs, service))
                self.assertEqual(extension_image.read(target).manifest, source.manifest)
                with cf_records.open_cf_records(target, expected_names=proofs, required=required) as read:
                    for name, version in source.manifest.entries.items():
                        self.assertEqual(hashlib.sha1(read(name)[0]).digest(), version)
