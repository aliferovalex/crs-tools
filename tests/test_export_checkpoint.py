"""Resume a converter result and repeat the real coverage check before Git."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from crs_tools.exports import export_checkpoint as checkpoint, partial_rows
from crs_tools.runtime import resource_limits
import test_workspace_rows as fixtures


class ExportResults(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.SingleConversionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.work = fixture.target
        self.cache = self.work/'cache'
        self.cache.mkdir()
        self.calls = []
        self.exe = self.work/'tool'
        self.exe.write_bytes(b'v1')
        self.driver = SimpleNamespace(executable=self.exe, timeout_seconds=30, work=self.work)
        self.state = dict(generation='g', repository_id='r', repository_version='v',
                          root_id='root', platform='8.3.27', cf_sha256='hash')
        self.raw = (self.work/fixture.path).read_bytes()

    @contextmanager
    def attempt(self, *context):
        with checkpoint.attempt() as batch:
            batch.bind(self.cache, self.state, context)
            yield batch

    def convert(self, driver, folder, image, selected, platform):
        self.calls.append(selected)
        xml = folder/'xml'
        path = xml/self.fixture.path
        path.parent.mkdir(parents=True)
        path.write_bytes(self.raw)
        (xml/'manifest.json').write_bytes(b'{}')
        return dict(tables=[self.fixture.table]), xml

    def rows(self, dependency=b'provider', *, convert=None):
        f = self.fixture
        with patch.object(partial_rows, '_convert', side_effect=convert or self.convert):
            return partial_rows.verified_conversion(
                self.driver, self.work, {f.oid:b'body', 'provider':dependency}, {f.oid}, self.state['platform'],
                f.declarations, {f.path:f.oid}, {}, {}, {f.oid})

    def test_check_again_after_crash_until_git_acknowledges(self):
        for mode in ('partial','complete'):
            with self.attempt(mode), patch.object(partial_rows, '_verify', side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):
                    self.rows()
            count = len(self.calls)
            with self.attempt(mode):
                self.assertEqual(self.rows(), {self.fixture.path:self.raw})
            with self.attempt(mode) as batch:
                self.assertEqual(self.rows(), {self.fixture.path:self.raw})
                self.assertEqual(len(self.calls), count)
                with self.attempt(mode), self.assertRaisesRegex(ValueError, 'in progress'):
                    self.rows()
                batch.finish()
            self.assertFalse(list(self.cache.rglob('seal.json')))

    def test_seal_never_proves_semantics_or_replaces_independent_readback(self):
        with self.attempt('partial'):
            with patch.dict(self.fixture.inventory['entries'][0], uuid='foreign'):
                self.assertIsNone(self.rows())
        with self.attempt('partial'):
            self.assertIsNone(self.rows())
            f = self.fixture
            data = dict(objects={f.oid:dict(entries=[f.oid], definition=f.declarations[f.oid])},
                        entries={f.oid:dict(outputs=[f.path])})
            with patch.object(partial_rows, '_convert', side_effect=self.convert):
                partial_rows.verify_owner(self.driver, data, f.oid, {}, {f.path:self.raw}, {}, '8.3.27')
        self.assertEqual(len(self.calls), 2)

    def test_corruption_and_extra_output_never_reach_verification(self):
        for name in ['report.json', 'xml/'+self.fixture.path, 'xml/manifest.json', 'xml/unexpected.bin']:
            with self.attempt(name) as batch:
                self.rows()
                point, = batch.points.values()
            (point.root/name).write_bytes(b'x')
            with self.attempt(name), patch.object(partial_rows, '_verify', side_effect=AssertionError):
                with self.assertRaises(ValueError):
                    self.rows()

    def test_input_changes_and_attempt_isolation(self):
        for mode,tree in [('partial','one'), ('complete','one'), ('complete','two')]:
            with self.attempt(mode, tree):
                self.rows()
        self.state['generation'] = 'another'
        with self.attempt('complete', 'two') as batch:
            self.rows()
            self.rows(b'new provider')
            self.exe.write_bytes(b'tool replacement')
            self.rows()
            batch.finish()
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(len(list(self.cache.rglob('seal.json'))), 3)

    def test_group_before_after_and_relocated_fragment(self):
        def run(side, source):
            def export(output):
                self.calls.append(side)
                output.mkdir()
                (output/'data.bin').write_bytes(b'bytes')
                return dict(ok=True, input=str(source), output_dir=str(output))
            result = batch.obtain(self.driver, [resource_limits.file_digest(source),side], export, source)
            self.assertEqual(Path(result[0]['input']), source)
            self.assertEqual(result[2]['data.bin']['bytes'], 5)

        first = self.work/'one.cf'
        other = self.work/'other.cf'
        first.write_bytes(b'cf')
        other.write_bytes(b'cf')
        with self.attempt('groups') as batch:
            run('before', first)
            with self.assertRaises(RuntimeError):
                batch.obtain(self.driver, ['unfinished'], lambda path: self.fail_group(path), None)
        first.unlink()
        with self.attempt('groups') as batch:
            run('before', other)
            run('after', other)
            self.assertEqual(self.calls, ['before','after'])
            batch.finish()

    @staticmethod
    def fail_group(path):
        path.mkdir()
        (path/'incomplete.xml').write_bytes(b'')
        raise RuntimeError('interrupted')
