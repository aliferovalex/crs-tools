"""Check selector scope independently of repository data and network state."""
import sys
import unittest
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from test_label_write import history_response
from test_object_changes_api import objects
from test_version_labels import ROOT

sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'src' / 'Сериализация')]
import agent_queries
import commit_inspection
from repository_history import History, HistoryStateError, VERSION_LIST, VERSION_OBJECTS

OID = '11111111-1111-4111-8111-111111111111'


class Fixture(History):
    def __init__(self, platform='8.5.1.1529'):
        super().__init__(SimpleNamespace(platform=platform), '.')
        self.filters = []
        self.reads = []

    def response(self, method, params, *, bind=True):
        root = ET.Element('params')
        params(root)
        if method == VERSION_LIST and not bind:
            self.filters.append(ET.tostring(root))
            f = root.find('crs:filter')
            mask = f.find('crs:mask').get('value')
            refs = [row.get('value') for row in f.find('crs:objRefs')]
            if mask == '4' and refs == [OID] and f.find('crs:recursive').get('value') == 'false':
                numbers = [3, 80]
            elif mask == '0' and not refs:
                numbers = range(1, 101)
            else:
                raise AssertionError('Unexpected selector')
            only = f.find('crs:onlyLabels').get('value') == 'true'
            return history_response(numbers, {80: ('release', 'test')}, only)
        if method == VERSION_OBJECTS and bind:
            number = int(root.find('crs:verNum').get('value'))
            self.reads.append(number)
            rows = [(OID, 'Object', number, number == 80)] if number in (3, 80) else []
            return ET.fromstring(objects(rows))
        raise AssertionError(method)

    def xml_reply(self, method, build, *, authenticated):
        return self.response(method, build, bind=authenticated)


class HistorySelectorTests(unittest.TestCase):
    def test_commit_inspection_always_uses_unrestricted_history(self):
        for number in (-1, 80):
            for only in (False, True):
                history = Fixture()
                rows = list(commit_inspection._versions(history, number, only_labels=only))
                expected = history.versions(None if number == -1 else number, only_labels=only)
                self.assertEqual([r[0] for r in rows], [r['number'] for r in expected])
                self.assertEqual(history.filters[0], history.filters[1])
                self.assertIn(b'<crs:mask value="0"', history.filters[0])

    def test_versions_check_candidates_and_count_before_pagination(self):
        for platform, count in [('8.5.1.1529', 2), ('8.3.27.1936', 100)]:
            history = Fixture(platform)
            result = agent_queries.versions(history, None, dict(object_id=OID, offset=1, limit=1))
            self.assertEqual(result['total'], 2)
            self.assertEqual(result['versions'][0]['number'], 3)
            self.assertEqual(len(history.reads), count)
            self.assertEqual(history.filters[0], history.filters[1])

    def test_deleted_object_and_label(self):
        history = Fixture()
        result = agent_queries.versions(history, None, dict(object_id=OID, label='release', offset=0, limit=1))
        self.assertEqual(result['total'], 1)
        self.assertEqual(history.reads, [80])
        history = Fixture()
        result = agent_queries.object_history(history, dict(object_id=OID, from_version=80, offset=0, limit=1))
        self.assertTrue(result['changes'][0]['object']['deleted'])
        self.assertEqual(history.reads, [80])
        self.assertEqual(history.filters[0], history.filters[1])

    def test_changed_object_selection_fails_closed(self):
        class Changed(Fixture):
            def response(self, method, params, *, bind=True):
                response = super().response(method, params, bind=bind)
                if method == VERSION_LIST and self.reads:
                    return history_response([3], {})
                return response

        with self.assertRaises(HistoryStateError):
            agent_queries.object_history(Changed(), dict(object_id=OID, offset=0, limit=1))
