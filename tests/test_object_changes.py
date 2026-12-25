"""Native comparison covers all object classes without XML serializers."""
import base64
import json
import sys
import unittest
import subprocess
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import object_changes as changes
from test_repository_cache import snapshot, docs, CHILD, ROOT, OLD
from test_version_labels import OSCRIPT, ROOT as PROJECT


class ObjectChangesTests(unittest.TestCase):
    def test_reused_source_without_incoming_move_is_a_new_file(self):
        origins = changes.file_origins({'a':'b', 'b':'c', 'gone':'out'}, {'a', 'b', 'c', 'out'})
        self.assertEqual(origins, {'a':None, 'b':'a', 'c':'b', 'out':'gone'})
        self.assertEqual(changes.file_diff(b'', b'', 'a', added=True), 'added file a\n')

    def test_move_review_distinguishes_native_only_edits_and_removed_members(self):
        origins = {'new.bsl': 'old.bsl', 'new.bin': 'old.bin'}
        native = {'new.bsl': 'module', 'stationary.xml': 'metadata'}
        pairs = list(changes.review_paths(native, {'old.bsl', 'old.bin'}, origins,
                                          {'new.bsl', 'stationary.xml'}, native))
        self.assertEqual(pairs, [('new.bsl', 'old.bsl', False), ('old.bin', 'old.bin', True)])
        self.assertEqual(changes.file_diff(b'same', b'same', 'new.bsl', before_name='old.bsl'),
                         'diff --git before/old.bsl after/new.bsl\nrename from old.bsl\nrename to new.bsl\n')
        self.assertEqual(changes.file_diff(b'', b'', 'old.bin', deleted=True), 'deleted file old.bin\n')

    def test_move_review_uses_one_hop_in_a_cycle(self):
        origins = {'a': 'c', 'b': 'a', 'c': 'b'}
        self.assertEqual(list(changes.review_paths(origins, set(), origins, origins, {})),
                         [('a', 'c', False), ('b', 'a', False), ('c', 'b', False)])

    def frame(self, body=b'body', streams=None):
        streams = streams or {}
        return snapshot(CHILD, docs(CHILD, ROOT, streams={n: OLD for n in streams}), body, streams)

    def compare(self, before, after):
        return changes.compare(dict(object_id=CHILD, before=before, after=after))

    def test_module_evidence_is_separate_from_native_changes(self):
        from test_module_commit import native_module
        from crs_tools.runtime import resource_limits
        name = CHILD + '.0'
        def diff(left, right, key=name):
            payload = dict(object_id=CHILD, include_payloads=False,
                           before=self.frame(streams={key:left} if left is not None else {}),
                           after=self.frame(streams={key:right} if right is not None else {}))
            result = changes.compare(payload, module_diffs=True)
            self.assertTrue(result['content_changed'])
            row, = result['streams']
            native, = changes.compare(payload)['streams']
            self.assertEqual({k:v for k,v in row.items() if k != 'bsl'}, native)
            return row.get('bsl')

        one = native_module('one\r\n')
        two = 'two\n'.encode('utf-8-sig')
        self.assertIn('-one\n+two\n', diff(one, two)['diff'])
        self.assertIn('+one\n', diff(None, one)['diff'])
        self.assertIn('-one\n', diff(one, None)['diff'])
        self.assertFalse(diff(one, native_module('one\n', info=b'changed'))['text_changed'])
        self.assertIsNone(diff(one, two, CHILD+'.unknown'))
        for opaque in (b'protected', b'\xff\xff\xff\x7f', native_module('a\0b')):
            failed = diff(opaque, two)
            self.assertEqual((failed['status'], failed['side']), ('unavailable', 'before'))
            self.assertNotIn('text_changed', failed)
        with resource_limits.scope(dict(module_bytes=2)):
            self.assertEqual(diff(one, two)['reason'], 'module_bytes')
        self.assertEqual(diff(one, native_module('x' * changes.MAX_DIFF_TEXT))['diff_omitted'], 'text_size_limit')

    def test_form_comparison_reads_only_the_module_slot(self):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.formats import native_metadata as native
        name = CHILD + '.0'
        def form(raw):
            body = docs(CHILD, ROOT, streams={name:OLD})
            body[0][2] = native.atom(metadata_identifiers.class_id('CommonForm'))
            return snapshot(CHILD, body, b'body', {name:raw})
        result = changes.compare(dict(object_id=CHILD, include_payloads=False,
                                      before=form(b'{2,{0},"left",1}'),
                                      after=form(b'{2,{1},"right",2}')), module_diffs=True)
        row, = result['streams']
        self.assertEqual(row['bsl']['path'], 'Ext/Form/Module.bsl')
        self.assertIn('-left\n', row['bsl']['diff'])
        self.assertNotIn('{2,', row['bsl']['diff'])

    def test_whole_body_and_module_diff(self):
        name = CHILD+'.0'
        result = self.compare(self.frame(b'{1,"Old"}', {name: b'old\n'}),
                              self.frame(b'{1,"New"}', {name: b'new\n'}))
        self.assertEqual([r['name'] for r in result['streams']], ['$body', name])
        row = result['streams'][1]
        self.assertIn('-old\n+new\n', row['diff'])
        self.assertEqual(row['after']['text'], 'new\n')
        self.assertEqual(result['representation'], 'native')

    def test_creation_and_deletion_preserve_binary_and_empty_streams(self):
        blob = b'\x00\xff\x01'
        frame = self.frame(b'', {CHILD+'.0': blob, CHILD+'.1': b''})
        for before, after, action, side in [(None, frame, 'create', 'after'), (frame, None, 'delete', 'before')]:
            result = self.compare(before, after)
            self.assertEqual(result['action'], action)
            self.assertEqual(len(result['streams']), 3)
            row = next(r for r in result['streams'] if r['name'] == CHILD+'.0')
            self.assertEqual(row[side]['format'], 'binary')
            self.assertEqual(base64.b64decode(row[side]['data']), blob)
            self.assertNotIn('diff', row)

    def test_identical_snapshots_and_stream_add_remove(self):
        frame = self.frame()
        self.assertFalse(self.compare(frame, frame)['content_changed'])
        result = self.compare(self.frame(streams={CHILD+'.0': b'old'}),
                              self.frame(streams={CHILD+'.1': b'new'}))
        self.assertEqual([r['action'] for r in result['streams']], ['delete', 'create'])

    def test_reject_missing_corrupt_wrong_object_and_incomplete_streams(self):
        incomplete = snapshot(CHILD, docs(CHILD, ROOT, streams={CHILD+'.0': OLD}), b'body')
        for before in [None, 'not base64', incomplete,
                       snapshot(ROOT, docs(ROOT, ROOT), b'wrong')]:
            with self.subTest(before=str(before)[:20]), self.assertRaises((ValueError, KeyError)):
                self.compare(before, None)

    def test_large_text_preserved_but_diff_bounded(self):
        raw = b'a'*(changes.MAX_DIFF_TEXT+1)
        row = self.compare(None, self.frame(raw))['streams'][0]
        self.assertEqual(row['after']['size'], len(raw))
        self.assertEqual(row['diff_omitted'], 'text_size_limit')

    def test_unterminated_lines_do_not_merge_in_diff(self):
        row = self.compare(self.frame(b'before'), self.frame(b'after'))['streams'][0]
        self.assertIn('-before\n\\ No newline at end of file\n+after\n', row['diff'])

    def test_script_delegates_both_modes_without_pythonpath(self):
        script = PROJECT / 'tools' / 'crs_onescript.py'
        before = self.frame(b'before', {CHILD + '.0': b'module'})
        after = self.frame(b'after')
        with tempfile.TemporaryDirectory() as directory:
            source, result = Path(directory) / 'request.json', Path(directory) / 'result.json'
            for request, handler in (
                (dict(object_id=CHILD, before=before, after=after), changes.compare),
                (dict(mode='streams', object_id=CHILD, snapshot=before), changes.stream_manifest),
            ):
                with self.subTest(mode=request.get('mode', 'compare')):
                    source.write_text(json.dumps(request), encoding='utf-8')
                    subprocess.run([sys.executable, '-E', '-s', '-B', script, 'object_changes', source, result],
                                   cwd=directory, check=True, timeout=30)
                    self.assertEqual(json.loads(result.read_text(encoding='utf-8')),
                                     dict(ok=True, **handler(request)))

    @unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript unavailable')
    def test_oscript_python_bridge(self):
        with tempfile.TemporaryDirectory() as directory:
            before, after = [Path(directory)/name for name in ('before.bin', 'after.bin')]
            before.write_bytes(base64.b64decode(self.frame(b'before')))
            after.write_bytes(base64.b64decode(self.frame(b'after')))
            result = subprocess.run([OSCRIPT, str(PROJECT/'tests/check-object-changes.os'), '--compare',
                                     str(before), str(after), sys.executable], cwd=PROJECT,
                                    capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout+result.stderr).decode('utf-8', errors='replace'))


if __name__ == '__main__':
    unittest.main()
