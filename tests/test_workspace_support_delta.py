"""Exercise support-list projection on independent native CF generations."""
import copy
import os
from pathlib import Path
import unittest
from unittest import mock
import uuid

import test_partial_vendor_support as fixtures
from crs_tools.cache import repository_cache as native
from crs_tools.exports import partial_baseline, partial_vendor_support as vendor
from crs_tools.exports.export_snapshot import expected_versions, version_map
from crs_tools.formats import cf_records
from crs_tools.workspace import baseline_reader, partial_delta as delta


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class WorkspaceSupportDeltaTests(unittest.TestCase):
    def start(self, embedded=True):
        fixture = fixtures.VendorPartialTests()
        fixture.embedded = embedded
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        case = self.case = fixture.case
        self.key = fixture.bindings[vendor.LIST_PATH]
        self.root = fixture.oid
        self.source = Path(case.basis['baseline_directory'])
        old, self.cf = case.cache.load_state()
        self.state = copy.deepcopy(case.state)
        self.state['repository_version'] = str(uuid.uuid4())
        self.streams = self.state['objects'][self.root]['externals']
        self.streams[self.key] = str(uuid.uuid4())
        self.image = cf_records.read_cf(self.cf)
        self.image[self.key] = self.image[self.key].replace(b'"1.0"', b'"2.0"')
        self.assertNotEqual(native.digest(self.image[self.key]), old['entries'][self.key])

    def publish(self):
        self.image['versions'] = native.service_versions(self.image, self.state['objects'])
        self.case.cache.publish(self.image, self.state)
        return self.case.cache.load_state()

    def compare(self):
        state, cf = self.publish()
        return delta.replacements(self.case.coverage, self.source, self.cf, state, cf, {'ibcmd': 'unused'})

    def test_list_only_refresh_without_compiler(self):
        for embedded in (False, True):
            with self.subTest(embedded=embedded):
                self.start(embedded)
                state, _ = self.publish()
                binding = {key: state[key] for key in ('repository_id', 'platform', 'repository_version')}
                repo = mock.Mock(spec=['check_version'])
                basis = baseline_reader.header(self.case.cache.directory)
                result = delta.refresh(repo, self.case.cache, basis, binding, {})
                self.assertEqual(set(result['changed_files']), {vendor.LIST_PATH, 'ConfigDumpInfo.xml'})
                folder = Path(result['manifest_file']).parent
                data = partial_baseline.verify(folder, result)
                self.assertEqual(data['vendor_support'], self.case.coverage['vendor_support'])
                self.assertEqual(data['entries'][self.key]['version'], self.streams[self.key])
                xml = folder / 'xml'
                self.assertEqual((xml / vendor.LIST_PATH).read_bytes(), self.image[self.key])
                versions = version_map({'ConfigDumpInfo.xml': (xml / 'ConfigDumpInfo.xml').read_bytes()})
                self.assertEqual(versions[self.key], expected_versions(state)[self.key])
                if embedded:
                    self.assertEqual((xml / fixtures.CF_PATH).read_bytes(), (self.source / fixtures.CF_PATH).read_bytes())

    def test_only_other_changes_reach_projection(self):
        self.start()
        self.image[self.root] += b' '
        with mock.patch.object(delta.partial_delta_export, 'project', return_value={'Configuration.xml': b'xml'}) as project:
            changes = self.compare()
            self.assertEqual(project.call_args.args[5], {self.root})
            self.assertEqual(changes['Configuration.xml'], b'xml')
            self.assertEqual(changes[vendor.LIST_PATH], self.image[self.key])
            project.return_value = {vendor.LIST_PATH: b'conflict'}
            with self.assertRaisesRegex(delta.UnsupportedDelta, 'Ambiguous vendor'):
                self.compare()

    def test_rejects_replaced_supplier_and_unverified_source(self):
        self.start()
        raw = self.image[self.key]
        self.image[self.key] = raw.replace(fixtures.VENDOR.encode(), fixtures.SECOND_VENDOR.encode())
        with self.assertRaisesRegex(ValueError, 'vendor support binding'):
            self.compare()
        self.image[self.key] = b'{6,99}'
        with self.assertRaisesRegex(ValueError, 'vendor support record'):
            self.compare()
        self.image[self.key] = raw
        self.case.coverage['vendor_support'].clear()
        with self.assertRaisesRegex(ValueError, 'Unverified vendor'):
            self.compare()

    def test_changed_attachment_version_or_bytes_reject_direct_projection(self):
        self.start()
        member = self.case.coverage['vendor_support'][fixtures.CF_PATH]
        version = self.streams[member]
        self.streams[member] = str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError, 'Changed vendor support attachment'):
            self.compare()
        self.streams[member] = version
        self.image[member] += b' '
        with self.assertRaisesRegex(ValueError, 'Changed vendor support attachment'):
            self.compare()

    def test_frozen_source_must_equal_the_native_list(self):
        self.start()
        raw = self.image[self.key]
        (self.source / vendor.LIST_PATH).write_bytes(raw)
        self.case.coverage['files'][vendor.LIST_PATH].update(bytes=len(raw), sha256=native.digest(raw))
        with self.assertRaisesRegex(ValueError, 'Frozen vendor support list differs'):
            self.compare()
