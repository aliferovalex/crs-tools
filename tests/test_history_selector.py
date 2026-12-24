"""Check selector scope independently of repository data and network state."""
import sys
import unittest
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from test_label_write import history_response
from test_object_changes_api import objects
from test_version_labels import ROOT

sys.path.insert(0, str(ROOT / 'src'))
from crs_tools.agent import queries as agent_queries
from crs_tools.changes import commit_inspection
from crs_tools.changes.native_history import History, HistoryStateError, VERSION_LIST, VERSION_OBJECTS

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
            elif mask == '1' and not refs:
                first = int(f.find('crs:beginVerNum').get('value'))
                last = int(f.find('crs:endVerNum').get('value'))
                numbers = range(first, 101 if last == -1 else last + 1)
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
    def test_workspace_range_and_exact_revision_preserve_labels(self):
        history = Fixture('8.3.27.1936')
        complete = history.versions(include_file=False)
        tail = history.versions(include_file=False,since=80)
        self.assertEqual(tail, [v for v in complete if v['number']>=80])
        self.assertTrue(tail[0]['labels'])
        self.assertEqual(history.versions(80, include_file=False, since=80),tail[:1])
        for invalid in (False,0,-1,'80'):
            with self.assertRaises(ValueError):
                history.versions(since=invalid)

    def test_filter_numbers_only_change_for_8325_reads(self):
        from crs_tools.repository.repository_connection import _request
        from crs_tools.changes.native_history import version_filter
        from crs_tools.repository.repository_objects import Q, _value
        for platform in ('8.3.25.1445', '8.3.27.1936', '8.5.1.1529'):
            def request(method, build):
                return ET.fromstring(_request(method, 'test', platform, None, None, None, build))
            root = request(VERSION_LIST, version_filter)
            self.assertEqual(root.get('version'), platform)
            self.assertEqual(root.find('.//'+Q+'mask').get('value'), '0')
            tail = request(VERSION_LIST,lambda p:version_filter(p,since=80))
            self.assertEqual(tail.find('.//'+Q+'mask').get('value'),'1')
            for field,value in (('beginVerNum','80'),('endVerNum','-1')):
                node = tail.find('.//'+Q+field)
                self.assertEqual((node.text,node.get('value')),
                                 (value,None) if platform=='8.3.25.1445' else (None,value))
            for field in ('beginVerNum', 'endVerNum'):
                node = root.find('.//'+Q+field)
                self.assertEqual((node.text, node.get('value')),
                                 ('-1', None) if platform == '8.3.25.1445' else (None, '-1'))
            label = request('DevDepot_createVersionLabel', lambda p: _value(p, 'verNum', 7))
            self.assertEqual(label.find('.//'+Q+'verNum').get('value'), '7')

    def test_history_and_commit_inspection_share_numeric_fields(self):
        from crs_tools.changes.native_history import parse_versions
        from crs_tools.repository.repository_objects import Q
        reply = history_response([80], {80: ('release', 'test')})
        expected = parse_versions(reply)
        for node in reply.iter():
            if node.tag in (Q+'verNum', Q+'cvermajor', Q+'cverminor'):
                node.text = node.attrib.pop('value')
        self.assertEqual(parse_versions(reply), expected)
        repository = SimpleNamespace(xml_reply=lambda *a, **k: reply)
        rows = list(commit_inspection._versions(repository, 80, only_labels=True))
        self.assertEqual(rows[0][2][0]['version'], 80)
        reply.find('.//'+Q+'verNum').set('value', '81')
        with self.assertRaises(ValueError):
            parse_versions(reply)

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
