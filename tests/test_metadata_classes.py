import base64
import json
from pathlib import Path
import subprocess
import tempfile
import sys
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SOURCE))
from crs_tools.metadata import metadata_classes as m

ROOT = '11111111-1111-1111-1111-111111111111'
CLASS = '22222222-2222-2222-2222-222222222222'
CHILD = '33333333-3333-3333-3333-333333333333'
GENERAL = '9cd510cd-abfc-11d4-9434-004095e12fc7'
OTHER = '44444444-4444-4444-4444-444444444444'


def parse(text):
    return m.s.Parser(text).documents()[0]


def root(row=None):
    row = row or '{%s,0}' % CLASS
    return parse('{2,{%s},2,{%s,{1,{0},1,%s}},{%s,{6,{1,{0},1,{%s,1,%s}}}},0}'
                 % (ROOT, GENERAL, row, m.MAIN_GROUP, OTHER, CHILD))


class ClassDiscovery(unittest.TestCase):
    def test_empty_collections_and_unknown_names_are_preserved(self):
        result = m.discover(root(), ROOT, {OTHER: 'TestType'})
        self.assertEqual(len(result['classes']), 3)
        self.assertEqual(result['classes'][1]['object_count'], 0)
        self.assertIsNone(result['classes'][1]['name'])
        self.assertEqual(result['classes'][2]['name'], 'TestType')
        self.assertFalse(result['complete_platform_registry'])
        identifiers = {entry['class_id'] for entry in result['classes']}
        self.assertTrue({CHILD, GENERAL, m.MAIN_GROUP}.isdisjoint(identifiers))

    def test_onescript_entry_point_matches_package_and_reports_errors(self):
        header = [m.s.atom(v) for v in (5, ROOT, m.ROOT_CLASS, m.s.ZERO, 0, 18, *([0] * 11))]
        documents = [header, [m.s.atom(0)], [m.s.atom(0)]]
        image = m.s.storage([m.s.text_bytes(documents), m.s.compress(m.s.native_body_bytes([root()]))],
                            m.s.text_bytes([[m.s.atom(0)]]))
        request = dict(object_id=ROOT, snapshot=base64.b64encode(image).decode(), repository_version=20)
        script = SOURCE.parent / 'tools' / 'crs_onescript.py'
        with tempfile.TemporaryDirectory() as tmp:
            source, result = Path(tmp) / 'request.json', Path(tmp) / 'result.json'
            for oid, expected in ((ROOT, m.catalog(request)),
                                  (CHILD, dict(ok=False, error='A Configuration root snapshot is required'))):
                with self.subTest(object_id=oid):
                    source.write_text(json.dumps(dict(request, object_id=oid)), encoding='utf-8-sig')
                    subprocess.run([sys.executable, '-E', '-s', '-B', str(script), 'metadata_classes', str(source), str(result)],
                                   cwd=tmp, check=True)
                    self.assertEqual(json.loads(result.read_text(encoding='utf-8')), expected)

    def test_wrong_root_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'UUID mismatch'):
            m.discover(root(), CHILD)

    def test_malformed_counts_are_rejected(self):
        for path in ((2,), (3, 1, 2), (3, 1, 3, 1)):
            with self.subTest(path=path):
                broken = root()
                node = broken
                for index in path:
                    node = node[index]
                node.value = '8'
                with self.assertRaisesRegex(ValueError, 'count'):
                    m.discover(broken, ROOT)

    def test_duplicate_class_is_rejected(self):
        broken = root()
        broken[4][1][1][3][0].value = CLASS
        with self.assertRaisesRegex(ValueError, 'Duplicate class'):
            m.discover(broken, ROOT)

    def test_duplicate_instance_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate object'):
            m.discover(root('{%s,1,%s}' % (CLASS, CHILD)), ROOT)

    def test_unsupported_structure_is_rejected(self):
        for path in ((0,), (3, 1, 0), (4, 1, 0)):
            broken = root()
            node = broken
            for index in path:
                node = node[index]
            node.value = '999'
            with self.assertRaisesRegex(ValueError, 'Unsupported'):
                m.discover(broken, ROOT)

    def test_unknown_feature_keeps_its_classes(self):
        broken = root()
        broken[3][0].value = '55555555-5555-5555-5555-555555555555'
        self.assertEqual(m.discover(broken, ROOT)['classes'][1]['class_id'], CLASS)


if __name__ == '__main__':
    unittest.main()
