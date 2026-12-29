"""Cross-check a retained Workspace index, packed module and partial Git export."""
from hashlib import sha256
import unittest
from unittest.mock import patch
from uuid import uuid4

from crs_tools.cache import shared_native
from crs_tools.formats import native_metadata
from crs_tools.metadata import metadata_identifiers
from crs_tools.storage import workspace_index
from crs_tools.workspace import diagnostic_analysis, diagnostic_history, diagnostic_support
from crs_tools.workspace import environment_snapshot
from test_diagnostic_support import supported
from test_module_commit import native_module
import test_workspace_diagnostics


class SqliteOwnerTests(unittest.TestCase):
    def setUp(self):
        case = test_workspace_diagnostics.ReviewTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case = case
        env = case.case
        before = case.make(8,'issue')
        start = env.publish(before,expected=None)
        self.owner = case.owner
        source = supported(env.make('primary',9),(self.owner,0))
        self.commit = env.publish(source,expected=start)
        self.config = env.registry(source)
        self.profile = self.config['document']['repositories']['primary']
        self.profile.update(cache_directory='cache', shared_native_directory='shared')
        self.git = env.git
        self.row = environment_snapshot.read_snapshot(self.git,self.commit,'test')['src/cf']
        self.relative = 'CommonModules/Имя модуля/Ext/Module.bsl'
        self.path = 'src/cf/'+self.relative
        self.raw = (source[1]/self.relative).read_bytes()
        self.store = shared_native.SharedCache(env.work/'cache',env.work/'shared')
        self.generation = uuid4().hex
        self.pointer = self.store.directory/'generations'/self.generation/workspace_index.NATIVE
        self.pointer.parent.mkdir(parents=True)
        self.stream = self.owner+'.0'
        self.binding = {k:self.row[k] for k in ('repository_id','root_id','repository_version')}

    def publish_cache(self, *, text=None, owners=None, digest=None, version=None):
        body = native_module(text if text is not None else self.raw.decode())
        compressed = native_metadata.compress(body)
        packed = sha256(compressed)
        stream = self.stream
        token = str(uuid4())
        obj = dict(class_id=metadata_identifiers.class_id('CommonModule'),externals={stream:token})
        state = dict(self.binding, generation=self.generation, platform=self.row['platform'],
                     objects={self.owner:obj}, entries={stream:sha256(body).hexdigest()},
                     packed_entries={stream:dict(bytes=len(compressed),sha256=packed.hexdigest())})
        ref = workspace_index.store(self.pointer,state)
        file = dict(owner_ids=owners or [self.owner],bytes=len(self.raw),sha256=digest or sha256(self.raw).hexdigest())
        entry = dict(status='supported',outputs=[self.relative],owner_id=self.owner,version=version or token)
        self.coverage = dict(self.binding,cache_generation=self.generation,cache_index_sha256=sha256(ref).hexdigest(),
                             files={self.relative:file},entries={stream:entry})
        self.coverage_row(self.coverage)
        with shared_native.database(self.store.path,write=True) as db:
            db.execute('INSERT INTO snapshots VALUES (?,?,?,?)',(self.store.env,uuid4().hex,b'',b''))
            db.execute('INSERT INTO blobs VALUES (1,?,?)',(packed.digest(),len(compressed)))
            db.execute('INSERT INTO chunks VALUES (1,0,?)',(compressed,))
            db.execute('INSERT INTO records VALUES (?,?,1,?,?)',(self.store.env,stream,sha256(body).digest(),b''))

    def coverage_row(self, data):
        path = self.store.directory/'baselines'/uuid4().hex/workspace_index.XML
        workspace_index.store(path,data,inline=True)

    def inspect(self, row=None):
        return diagnostic_support.Selection(self.git,True,self.config).inspect(
            self.commit,row or self.row,{self.path})[self.path]

    def test_retained_snapshot_and_ambiguous_binding(self):
        self.publish_cache()
        self.coverage_row(dict(self.binding, kind='complete-types', cache_generation=self.generation,
                               cache_index_sha256=self.coverage['cache_index_sha256'], type_owners={}))
        self.coverage_row(dict(self.coverage,repository_version=str(uuid4())))
        result = diagnostic_history.run(self.config,dict(component='src/cf', view='scope',exclude_vendor_locked=True))
        self.assertEqual(result['vendor_filter']['sqlite_owners'],1)
        self.assertEqual(result['vendor_filter']['included'],0)
        self.assertEqual(result['items'][0]['owner_source'],'sqlite')
        self.assertEqual(result['items'][0]['object_uuid'],self.owner)
        self.assertEqual(self.inspect(dict(self.row,root_id=str(uuid4()))),(None,'support_unavailable'))
        for key in ('repository_id','repository_version','platform'):
            self.assertEqual(self.inspect(dict(self.row,**{key:'other'})),(None,'unknown_owner'))
        self.profile['sync_environment'] = 'another'
        self.assertEqual(self.inspect(),(None,'unknown_owner'))
        self.profile['sync_environment'] = 'test'
        self.coverage_row(self.coverage)
        self.assertEqual(self.inspect(),(None,'unknown_owner'))

    def test_cache_appears_and_disappears_between_comparisons(self):
        self.config['diagnostics'] = dict(bslls=True,timeout_seconds=100,exclude_vendor_locked=True)
        def compare():
            return diagnostic_history.run(self.config,{})
        with patch.object(diagnostic_analysis,'profile',return_value={'version':'example'}), \
                patch.object(diagnostic_analysis,'analyze',side_effect=self.case.analyze):
            self.assertEqual(compare()['unresolved'],[self.path])
            self.publish_cache()
            review = compare()
            self.assertEqual((review['total'],review['vendor_filter']['excluded']),(0,1))
            self.assertEqual(diagnostic_history.run(self.config,dict(exclude_vendor_locked=False))['unresolved'],[])
            with shared_native.database(self.store.path,write=True) as db:
                db.execute("UPDATE chunks SET data=zeroblob(length(data))")
            retry = compare()
            self.assertEqual(retry['unresolved'],[self.path])
            self.assertEqual(retry['vendor_filter']['included'],1)
            self.assertEqual(retry['reused'],2)

    def test_existing_even_malformed_declaration_prevents_lookup(self):
        selection = diagnostic_support.Selection(self.git,True,self.config)
        xml = diagnostic_support.declaration(self.path,'src/cf')[0]
        with patch.object(workspace_index,'retained_indexes') as read:
            self.assertEqual(selection.recover(self.row,[self.path],{xml:b'bad'}),{})
            self.assertEqual(selection.recover(dict(self.row,path='src/cfe/Test'),[self.path],{}),{})
            read.assert_not_called()

    def test_import_and_saved_groups_before_and_after_cache(self):
        from test_diagnostic_groups import issue
        files = {self.path:dict(sha256=sha256(self.raw).hexdigest(), findings=[issue()])}
        def add(analyzer):
            return diagnostic_history.import_report(self.config, dict(
                environment='test',commit=self.commit,component='src/cf',analyzer=analyzer,
                version='1',files=files))
        first = add('bslls')
        self.publish_cache()
        second = add('bsl-analyzer')
        params = dict(component='src/cf',view='groups',reports=[first,second])
        selected = diagnostic_history.run(self.config,dict(params,exclude_vendor_locked=True))
        self.assertEqual(selected['total'],0)
        full = diagnostic_history.run(self.config,params)
        self.assertEqual([x['object_uuid'] for x in full['items']],[self.owner,self.owner])

    def test_mismatched_module_text(self):
        self.publish_cache(text='different')
        self.assertEqual(self.inspect(),(None,'unknown_owner'))

    def test_mismatched_git_digest(self):
        self.publish_cache(digest='0'*64)
        self.assertEqual(self.inspect(),(None,'unknown_owner'))

    def test_mismatched_stream_version(self):
        self.publish_cache(version=str(uuid4()))
        self.assertEqual(self.inspect(),(None,'unknown_owner'))

    def test_ambiguous_owner(self):
        self.publish_cache(owners=[self.owner,str(uuid4())])
        self.assertEqual(self.inspect(),(None,'unknown_owner'))

    def test_mismatched_generation_checksum(self):
        self.publish_cache()
        self.pointer.write_bytes(self.pointer.read_bytes()+b' ')
        self.assertEqual(self.inspect(),(None,'unknown_owner'))
