"""Exercise the local rule catalog with archived reports, without running Java."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from crs_tools.workspace import diagnostic_catalog as catalog
from crs_tools.workspace import diagnostic_history as history


SPEC = importlib.util.spec_from_file_location(
    'catalog_builder', Path(__file__).resolve().parents[1] / 'tools' / 'build_diagnostic_catalog.py')
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(history.SCHEMA)

    def reports(self):
        for key, profile in [('before', {'version': '1'}), ('after', {'version': '2'}),
                             ('other', {'analyzer': 'another', 'version': '1'})]:
            rows = {'one.bsl': [{'rule': 'CommentedCode'}] * 2, 'two.bsl': [{'rule': 'Unmapped'}]}
            self.db.execute('INSERT INTO reports VALUES(?,?,?)', (key, json.dumps(profile), json.dumps(rows)))
        self.db.commit()

    def test_existing_reports_unknown_rule_and_two_analyzers(self):
        self.reports()
        original = self.db.execute('SELECT * FROM reports').fetchall()
        links = catalog.initialize(self.db, 'bslls')
        self.assertEqual(links['CommentedCode'], ['std456'])
        self.assertNotIn('Unmapped', links)
        self.assertEqual(catalog.initialize(self.db, 'another'), {})
        self.assertEqual(self.db.execute('SELECT * FROM reports').fetchall(), original)
        versions = self.db.execute('SELECT analyzer, version FROM analyzer_versions')
        self.assertEqual(set(versions), {('bslls', '1'), ('bslls', '2'), ('another', '1')})
        self.assertEqual(self.db.execute('SELECT count(*),sum(occurrences) FROM report_rules').fetchone(), (6,9))
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO report_rules VALUES ('before','x','another','Unmapped',1)")

    def test_bundled_catalog_and_repeat(self):
        links = catalog.initialize(self.db, 'bslls')
        self.assertEqual(len(links), 94)
        self.assertEqual(links['AssignAliasFieldsInQuery'], ['std437'])
        self.assertEqual(len(links['DataExchangeLoading']), 4)
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM rule_standards WHERE analyzer='bslls' AND code='AssignAliasFieldsInQuery'"
        ).fetchone(), (3,))
        writes = self.db.total_changes
        self.assertIn('1244', catalog.initialize(self.db, 'acc'))
        self.assertIn('begin-transaction', catalog.initialize(self.db, 'v8cs'))
        self.assertEqual(self.db.total_changes, writes)

    def test_replacement_is_atomic_and_does_not_reindex_reports(self):
        self.reports()
        catalog.initialize(self.db, 'bslls')
        source = dict(schema=1, source='v8std_explain_diagnostics',
                      rules={'bslls:CommentedCode': ['https://v8std.ru/std/456/#3']})
        with patch.object(catalog, 'SNAPSHOT') as file, patch.object(catalog, 'index_report') as index:
            file.read_bytes.return_value = json.dumps(source).encode()
            self.assertEqual(catalog.initialize(self.db, 'bslls'), {'CommentedCode': ['std456']})
            source['rules']['another:Same'] = ['https://example.org/std/1/']
            file.read_bytes.return_value = json.dumps(source).encode()
            with self.assertRaises(ValueError):
                catalog.initialize(self.db, 'bslls')
            self.assertEqual(self.db.execute('SELECT code,standard FROM rule_standards').fetchall(),
                             [('CommentedCode','std456')])
            self.assertEqual(self.db.execute('SELECT count(*) FROM report_rules').fetchone(), (6,))
            index.assert_not_called()

    def test_import_only_explicit_links_and_all_requested_codes(self):
        link = dict(id='std456', url='https://v8std.ru/std/456/#3', type='standard', relation='standard')
        requested = ['bslls:Known', 'acc:123', 'bslls:Unknown']
        data = dict(diagnostics=[dict(id='bslls:Known', standards=[link, link, dict(relation='related')]),
                                 dict(id='acc:123', standards=[])],
                    unknown_codes=[dict(code='bslls:unknown')])
        rules = builder.build(requested, [data])['rules']
        self.assertEqual(rules, {'bslls:Known': [link['url']], 'acc:123': [], 'bslls:Unknown': None})
        for codes, batches in [(requested + ['acc:111'], [data]), (requested, [data, data])]:
            with self.assertRaises(ValueError):
                builder.build(codes, batches)
        link['id'] = 'std999'
        with self.assertRaises(ValueError):
            builder.build(requested, [data])
