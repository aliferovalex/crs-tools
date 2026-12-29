"""Diagnostics operate on committed blobs, without live 1C or remote standards calls."""
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from crs_tools.agent import cli, mcp
from crs_tools.workspace import diagnostic_analysis as analyzer
from crs_tools.workspace import diagnostic_history as history
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import sync, rlm_delta, rlm_workspace


class ReviewTests(unittest.TestCase):
    def setUp(self):
        from test_environment_snapshot import EnvironmentTests
        self.case = EnvironmentTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.owner = str(uuid4())

    def make(self, version, text, extension=False):
        args = ('extra', version, 'Расширение') if extension else ('primary', version)
        meta, folder, files = self.case.make(*args)
        for path, data in [('CommonModules/Имя модуля.xml',f'<MetaDataObject><CommonModule uuid="{self.owner}"/></MetaDataObject>'),
                           ('CommonModules/Имя модуля/Ext/Module.bsl',text)]:
            raw = data.encode()
            (folder/path).write_bytes(raw)
            files[path] = dict(bytes=len(raw),sha256=analyzer.digest(raw))
        meta.update(files=len(files), index_sha256=snapshot.index_hash(files))
        return meta,folder,files

    @staticmethod
    def analyze(settings, files, timeout):
        result = {}
        for path, raw in files.items():
            items = []
            for n,line in enumerate(raw.decode().splitlines()):
                if 'issue' in line:
                    items.append(dict(code='DeprecatedMessage',message='message',severity='Error' if 'severe' in raw.decode() else 'Warning',
                                      range=dict(start=dict(line=n,character=0),end=dict(line=n,character=5))))
            result[path] = analyzer.findings(raw,items)
        return result

    @patch.object(analyzer,'profile',return_value={'version':'example'})
    def test_commits_releases_retry_cache_and_selector_isolation(self, profile):
        source = 'Процедура Проверить()\nissue\nКонецПроцедуры'
        initial = self.make(8,'')
        extra = self.make(2,'',True)
        start = self.case.publish(initial,extra,expected=None)
        changes = [self.make(n,body) for n,body in enumerate(
            [source,'\n\n'+source,'severe\n'+source,'',source],9)]
        extension = self.make(3,source,True)
        config = self.case.registry(changes[-1],extension)
        config['diagnostics'] = dict(bslls=True,v8std=True,timeout_seconds=300)
        heads = self.case.heads(changes[-1],extension)
        heads['primary']['revisions'] = [self.case.revision(x,n,'TASK-23') for n,x in enumerate(changes)]
        heads['extra']['revisions'] = [self.case.revision(extension,9)]
        versions = {s[0]['repository_version']:s for s in [*changes,extension]}
        def dispatch(request, settings):
            row = request['params'].get('target')
            return (versions[row['repository_version']],{}) if row else heads[request['profile']]
        def run():
            # dispatch supplies ready historical XML. No native CF or exporter is used here.
            with patch('crs_tools.workspace.complete_history.preflight', return_value=None):
                return sync.run(config,dict(dry_run=False),lambda *a:dict(limits={},designer=__file__),dispatch,cli.CLIError)
        with patch.object(analyzer,'analyze',side_effect=ValueError('not public')):
            initial_run = run()
            self.assertTrue(initial_run['ready'])
            self.assertEqual(initial_run['diagnostics']['status'],'incomplete')
            self.assertNotIn('not public',repr(initial_run))
        with patch.object(analyzer,'analyze',side_effect=self.analyze) as analyze:
            result = run()['diagnostics']
            self.assertEqual([x['diagnostics'] for x in result['commits']],
                             [{'new':1},{},{'worsened':1},{'fixed':1},{'returned':1},{'new':1}])
            self.assertLess(analyze.call_count,10)
            count = analyze.call_count
            self.assertEqual(run()['diagnostics']['status'],'reuse')
            review = history.run(config,dict(commit=initial_run['commits'][0]['commit']))
            self.assertTrue(review['cached'])
            self.assertEqual(review['components'][0]['tasks'],['TASK-23'])
            self.assertEqual(review['components'][0]['author'],'Автор теста')
            self.assertEqual(review['items'][0]['after']['object_uuid'],self.owner)
            self.assertEqual(review['items'][0]['after']['method'],'Проверить')
            self.assertEqual(review['items'][1]['standards'],['std418'])
            self.assertEqual([x['rule_id'] for x in review['items']], ['bslls:DeprecatedMessage'] * 2)
            with sqlite3.connect(history.database(config)) as db:
                self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(db.execute('SELECT DISTINCT analyzer,code FROM report_rules').fetchall(),
                                 [('bslls','DeprecatedMessage')])
                self.assertEqual(db.execute('SELECT DISTINCT component FROM observations '
                                            'JOIN report_rules USING(report,path) ORDER BY component').fetchall(),
                                 [('src/cf',), ('src/cfe/Расширение',)])
            self.assertEqual(review['from_commit'], start)
            comparison = history.run(config,dict(from_version=9,to_version=11,component='src/cf'))
            self.assertEqual(comparison['diagnostics'],{'worsened':1})
            self.assertEqual(analyze.call_count,count)
            self.assertEqual(history.run(config,{'commit':'a'*40})['status'],'incomplete')
            self.assertEqual(history.run(config,dict(component='src/cfe/Unknown'))['status'],'incomplete')
            for bslls,v8std in ((True,False),(False,True)):
                config['diagnostics'].update(bslls=bslls,v8std=v8std)
                selected = history.run(config,{})
                self.assertEqual(bool(selected['diagnostics']),bslls)
                self.assertEqual(bool(selected['recommendations']),v8std)
            profile.return_value = {'version':'other'}
            history.run(config,{})
            self.assertGreater(analyze.call_count,count)

    def test_scoped_cache_separates_rules_paths_and_context(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript(history.SCHEMA)
        stats = dict(analyzed=0,reused=0)
        def run(path='A', **profile):
            files = {path:b'abc'}
            return history._batch(db,{},profile,{path:'hash'},files,float('inf'),stats)
        with patch.object(analyzer,'analyze',side_effect=self.analyze) as analyze:
            self.assertEqual(run(),run())
            run('B')
            run(context='project-v2')
            run(rules='other')
            self.assertEqual(analyze.call_count,4)
        self.assertEqual(stats,dict(analyzed=4,reused=1))

    def test_unavailable_analyzer_does_not_skip_the_range(self):
        start = self.case.publish(self.case.main,expected=None)
        head = self.case.publish(self.case.make('primary',10),expected=start)
        config = self.case.registry(self.case.main)
        config['diagnostics'] = dict(bslls=True,timeout_seconds=100,jar=self.case.work/'missing.jar')
        result = history.run(config,{},sync=dict(commit=head,previous_commit=start))
        self.assertEqual(result['status'],'incomplete')
        with patch.object(analyzer,'profile',return_value={}),patch.object(analyzer,'analyze',side_effect=self.analyze):
            resumed = history.run(config,{},sync=dict(commit=head,previous_commit=head))
        self.assertEqual([x['commit'] for x in resumed['commits']],[head])
        self.assertIn('unattributed_range',resumed['commits'][0]['limitations'])

    def test_options_and_mcp(self):
        tool = mcp.tool_definitions()['crs_workspace_diagnostics']
        self.assertIn('from_version',tool['inputSchema']['properties'])
        self.assertIsNone(analyzer.settings({},Path('.')))
        for params in (dict(from_version=1,to_version=3),dict(limit=0),dict(commit='HEAD'),
                       dict(from_version=2,to_version=1,component='src/cf')):
            with self.assertRaises(cli.CLIError):
                cli.validate(dict(schema=1,action='workspace.diagnostics',profile='test',params=params))
        self.assertEqual(history.run({},{}),dict(status='disabled',complete=False))


class MixedRlmTests(unittest.TestCase):
    def test_root_change_keeps_verified_navigation_and_shallow_growth(self):
        old = {'Configuration.xml','CommonModules/A/Ext/Module.bsl'}
        new = old | {'CommonModules/B/Ext/Module.bsl','Documents/A/Forms/B/Ext/Form/Module.bsl'}
        plan = {}
        rlm_workspace._listing_plan(plan,new,old,new)
        self.assertEqual(plan['listing']['modules'],2)
        self.assertEqual(plan['previous_modules'],1)
        self.assertEqual(plan['navigation'],rlm_delta.navigation_digest(new))

    def test_synonyms_preserve_order_and_skip_only_known_unchanged_files(self):
        cat = 'Documents'
        entries = [(cat,name,name+'.xml') for name in 'ABC']
        calls = []
        def discover(path,**kwargs):
            return entries
        def collect(path,**kwargs):
            chosen = bsl._iter_metadata_xml_files(path,**kwargs)
            calls.append([row[1] for row in chosen])
            return [(name,cat,'new',p) for _,name,p in chosen]
        bsl = SimpleNamespace(_collect_object_synonyms=collect,_iter_metadata_xml_files=discover)
        plan = dict(root='cf',navigation='ok',compact=True,paths=['Documents/B.xml','B.xml'],release='1.53.0')
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.execute('CREATE TABLE object_synonyms(object_name,category,synonym,file)')
        conn.executemany('INSERT INTO object_synonyms VALUES (?,?,?,?)',[(n,cat,'old',p) for _,n,p in entries[:2]])
        with rlm_delta._synonym_context(bsl,conn,plan,{}):
            conn.execute('DELETE FROM object_synonyms')
            result = bsl._collect_object_synonyms('cf',categories=frozenset([cat]))
        self.assertEqual(calls,[['B','C']])
        self.assertEqual([r[2] for r in result],['old','new','new'])
        self.assertIs(bsl._collect_object_synonyms,collect)
        self.assertIs(bsl._iter_metadata_xml_files,discover)
