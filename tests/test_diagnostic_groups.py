"""Cross-analyzer matches are opt-in, versioned and confined to a Git snapshot."""
from contextlib import closing
from copy import deepcopy
import sqlite3
import unittest

from crs_tools.agent import cli, mcp
from crs_tools.workspace import diagnostic_analysis, diagnostic_groups, diagnostic_history as history


def issue(rule='EmptyStatement', column=1, **fields):
    return dict(rule=rule, start=1, column=column, end=1, end_column=column + 1,
                severity='Hint', message='message', **fields)


class GroupTests(unittest.TestCase):
    def setUp(self):
        from test_workspace_diagnostics import ReviewTests
        self.case = ReviewTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        env = self.case.case
        self.source = self.case.make(8, ';;')
        self.extension = self.case.make(2, ';;', True)
        self.head = env.publish(self.source, self.extension, expected=None)
        self.config = env.registry(self.source, self.extension)
        self.component = 'src/cf'

    def document(self, other=False, component='src/cf'):
        path = component + '/CommonModules/Имя модуля/Ext/Module.bsl'
        findings = [issue(original={'tags': ['test']}), issue('LineLength', 2)]
        if other:
            findings[0].update(severity='Major', message='other text')
        return dict(environment='test', commit=self.head, component=component,
                    analyzer='bsl-analyzer' if other else 'bslls',
                    version='0.4.10' if other else '1.1.0-rc.10',
                    files={path: dict(sha256=diagnostic_analysis.digest(b';;'), findings=findings)})

    def test_import_repeat_group_filter_and_pagination(self):
        docs = [self.document(), self.document(True)]
        keys = [history.import_report(self.config, d) for d in docs]
        self.assertEqual(keys[0], history.import_report(self.config, docs[0]))
        listed = history.run(self.config, dict(view='reports', component=self.component))
        self.assertEqual({r['report'] for r in listed['items']}, set(keys))
        params = dict(component=self.component, view='groups', reports=keys)
        all_rows = history.run(self.config, params)
        self.assertEqual((all_rows['original'], all_rows['total'], all_rows['grouped']), (4,3,1))
        self.assertFalse(all_rows['complete'])
        first = history.run(self.config, dict(params, only_grouped=True, limit=1))
        self.assertEqual(first['total'],1)
        self.assertEqual(first['items'],all_rows['items'][:1])
        self.assertEqual(first['items'][0]['object_uuid'], self.case.owner)
        members = first['items'][0]['members']
        self.assertEqual({m['report']:m['finding'] for m in members},
                         {k:next(iter(d['files'].values()))['findings'][0] for k,d in zip(keys,docs)})
        second = history.run(self.config, dict(params, reports=keys[::-1], offset=1))
        self.assertEqual(second['items'],all_rows['items'][1:])
        with closing(sqlite3.connect(history.database(self.config))) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reports').fetchone(), (2,))
            for table in ('cursor','reviews','events'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone(), (0,))
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_snapshot_and_report_guards(self):
        doc = self.document()
        for bad in (dict(doc, commit='a'*40), dict(doc, environment='other'), dict(doc, component='src/cfe/Расширение')):
            with self.assertRaises(ValueError):
                history.import_report(self.config, bad)
        bad = deepcopy(doc)
        next(iter(bad['files'].values()))['sha256'] = '0'*64
        with self.assertRaises(ValueError):
            history.import_report(self.config, bad)
        self.assertEqual(history.run(self.config, dict(view='reports',component=self.component))['total'],0)
        first = history.import_report(self.config, doc)
        second = history.import_report(self.config, self.document(True, 'src/cfe/Расширение'))
        third = history.import_report(self.config, dict(doc, version='next'))
        for key in (second, third, '0'*64):
            invalid = history.run(self.config, dict(view='groups', component=self.component, reports=[first,key]))
            self.assertEqual(invalid['status'], 'incomplete')
        fourth = history.import_report(self.config, self.document(False, 'src/cfe/Расширение'))
        self.assertEqual(history.run(self.config, dict(view='groups', component='src/cfe/Расширение',
                                                      reports=[second,fourth]))['grouped'],1)

    def test_contract_guards(self):
        keys = ['1'*64, '2'*64]
        params = dict(view='groups', component='src/cf', reports=keys)
        def request(p):
            return cli.validate(dict(schema=1,profile='test',action='workspace.diagnostics',params=p))
        request(params)
        self.assertIn('reports',mcp.tool_definitions()['crs_workspace_diagnostics']['inputSchema']['properties'])
        for bad in (dict(params, reports=[keys[0]]*2),dict(params, from_commit='b'*40),
                    dict(params, only_grouped=1),dict(params, view='reports'),dict(view='groups'),
                    dict(params, reports=['1','2']),dict(view='unknown'),dict(only_grouped=True)):
            with self.assertRaises(cli.CLIError):
                request(bad)


class MatchTests(unittest.TestCase):
    def test_different_codes_and_ambiguity(self):
        mapping = {('a','1','X'):'checked',('b','2','Y'):'checked'}
        def groups(left, right, version='2'):
            return list(diagnostic_groups.group_file('m', [('1','a','1',left),('2','b',version,right)],mapping))
        self.assertEqual(len(groups([issue('X')],[issue('Y')])), 1)
        self.assertEqual(len(groups([issue('X')],[issue('Y')],'3')), 2)
        self.assertEqual(len(groups([issue('X')],[issue('X')])), 2)
        self.assertEqual(len(groups([issue('X')],[issue('Y',2)])), 2)
        self.assertEqual(len(groups([issue('X')]*2,[issue('Y')])), 3)
