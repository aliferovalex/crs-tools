"""Exercise the ordinary partial compiler with only a sparse index and addressed responses."""
import base64
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.agent import cli as agent_cli
from crs_tools.agent import indexed as agent_indexed
from crs_tools.changes import commit_artifacts
from crs_tools.repository import external_data
from crs_tools.workspace import git_baseline
from crs_tools.formats import native_metadata as native
from crs_tools.cache import repository_cache as cache
from crs_tools.repository import repository_objects
from crs_tools.cache import shared_native
from crs_tools.build import partial_preparation
from crs_tools.storage import partial_snapshot
from crs_tools.exports import partial_baseline
from crs_tools.storage import workspace_index
import test_partial_dependencies as fixtures
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class IndexedPreparationTests(unittest.TestCase):
    def setUp(self):
        case = self.case = fixtures.NativePartialDependencyTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        form = case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        xml = form.read_text(encoding='utf-8-sig')
        self.assertIn('<AutoCommandBar', xml)
        form.write_text(xml.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar',1),encoding='utf-8')
        state, cf = case.cache.load_state()
        self.pool = case.work/'pool'
        shared_native.SharedCache(case.cache.directory,self.pool).adopt(state)
        self.cf = cf
        self.backup = cf.rename(cf.with_suffix('.saved'))
        self.root, _, self.headers = cache.inventory(case.data['context'])
        self.oid = case.ids['CommonForm']
        self.config = dict(cache_directory=str(case.cache.directory),python=sys.executable,ibcmd=case.compiler,
                           platform=state['platform'],repository='fixture',url='tcp://127.0.0.1:1/fixture')
        self.repo = Mock(spec=['check_version','repository_id','session','work','descriptions','cache_snapshots'])
        self.repo.repository_id.return_value = state['repository_id']
        self.repo.session.alias = 'fixture'
        self.repo.descriptions.side_effect = lambda ids:cache.addressed_descriptions(
            {i:[self.headers[i][0]] for i in ids},ids)
        self.repo.cache_snapshots.side_effect = self.batch

    def batch(self, descriptions, version, fetch, directory):
        self.assertEqual(set(descriptions), {row['object_id'] for row in fetch})
        self.assertLessEqual(set(descriptions), self.headers.keys())
        self.assertEqual(version, self.case.state['repository_version'])
        result = {}
        for row in fetch:
            oid = row['object_id']
            docs = copy.deepcopy(self.headers[oid])
            repository_objects._check_snapshot_descriptor(descriptions[oid],docs[0])
            docs[0][12] = [native.atom(0)]
            streams = {item['name']:self.case.image[item['name']] for item in row['streams']}
            payload = snapshot(oid,docs,self.case.image[oid],streams)
            result[oid] = external_data.VersionIndex(base64.b64decode(payload))
        return result

    def prepare(self, name):
        output = self.case.work/name
        output.mkdir()
        params = dict(directory=str(self.case.working),output_directory=str(output),
                      object_id=self.oid,expected_version=dict(cache.descriptor_fields(self.headers))[self.oid]['version'])
        return agent_indexed.prepare(self.repo,params,self.config)

    def test_cold_then_warm_without_source_cf(self):
        for name in ('cold','warm'):
            result = self.prepare(name)
            self.assertTrue(result['baseline_refresh_required'])
            self.assertFalse(result['baseline_update_planned'])
            self.assertEqual(result['baseline_id'],self.case.basis['baseline_id'])
            packet = commit_artifacts.artifact(self.case.work/name)
            self.assertNotIn('baseline_update',packet)
            self.assertEqual(packet['packet']['changed_ids'],[self.oid])
        self.repo.descriptions.assert_called_once_with({self.root,self.oid})
        self.repo.cache_snapshots.assert_called_once()

    def test_mismatched_response_stops_before_compilation(self):
        self.case.image[self.oid] += b' '
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):
            self.prepare('invalid')
        self.assertFalse((self.case.work/'invalid/compiled').exists())

    def fixed_versions(self):
        original = partial_preparation.prepare
        def fixed_versions(request):
            ids = (uuid.UUID(int=i, version=4) for i in range(1,100))
            with patch.object(uuid,'uuid4',side_effect=ids):
                return original(request)
        return patch.object(partial_preparation, 'prepare', side_effect=fixed_versions)

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_pinned_git_selection_matches_the_file_based_packet(self):
        xml = Path(self.case.basis['baseline_directory'])
        manifest = xml.parent/'manifest.json'
        old = json.loads(manifest.read_bytes())
        settings = dict(git_directory=self.case.work/'test.git', environment='test')
        with self.fixed_versions():
            self.prepare('original')
            pin = git_baseline.initial(settings, old['baseline_id'], xml, self.case.coverage['files'])
            partial_baseline.json_file(manifest, dict(old, workspace_layout='git', git_xml=pin))
            pointer = self.case.cache.directory/'baseline.json'
            partial_baseline.json_file(pointer, dict(json.loads(pointer.read_bytes()), workspace_layout='git',
                                                  manifest_sha256=cache.digest(manifest.read_bytes())))
            xml.rename(xml.with_name('offline'))
            self.prepare('pinned')
        for name in ('packet.bin', 'plan.diff'):
            self.assertEqual((self.case.work/'original'/name).read_bytes(), (self.case.work/'pinned'/name).read_bytes())

    def complete_pin(self, *, ambiguous=False, corrupt=None):
        from crs_tools.exports import complete_types
        from crs_tools.repository.cf_versions import SERVICE
        from crs_tools.workspace import environment_snapshot as snapshot
        xml = Path(self.case.basis['baseline_directory'])
        coverage = copy.deepcopy(self.case.coverage)
        files = coverage['files']
        self.assertIn('ConfigDumpInfo.xml', files)
        old = json.loads((xml.parent/'manifest.json').read_bytes())
        git = git_baseline.Git(self.case.work/'complete.git','storage/test')
        git.initialize()
        component = git_baseline.component(profile='fixture',endpoint=self.config['url'],binding=old,
                                          number=1, directory=xml,files=files,coverage='complete')
        commit = snapshot.publish(git,'test',[component],expected=None)
        row = snapshot.read_snapshot(git, commit,'test')['src/cf']
        pin = dict(directory=str(git.directory), environment='test',commit=commit,
                   tree=row['tree'],index_sha256=row['index_sha256'])
        if ambiguous:
            path = next(p for p in files if p.endswith('/Ext/Form.xml'))
            files[path]['owner_ids'] = [self.oid, self.root]
        if corrupt:
            files[corrupt]['sha256'] = 'f'*64
        inventory = dict(objects=coverage['objects'],files=files,
                         entries={k:v for k,v in coverage['entries'].items() if k not in SERVICE})
        manifest = dict(old,kind='complete',workspace_layout='git',git_xml=pin,file_count=len(files),
                        cache_index_sha256=coverage['cache_index_sha256'])
        for field in ('coverage_sha256','coverage_ref'):
            manifest.pop(field,None)
        manifest['baseline_id'] = uuid.uuid4().hex
        complete_types.save(xml.parent.parent/manifest['baseline_id'],manifest,coverage['type_owners'],inventory=inventory)
        self.publish_pin(manifest)
        xml.rename(xml.with_name('offline'))
        self.config.update(shared_native_directory=str(self.pool))
        return manifest

    def publish_pin(self, manifest):
        raw = json.dumps(manifest)
        partial_baseline.json_file(self.case.cache.directory/'baseline.json',
            dict(baseline_id=manifest['baseline_id'],manifest=raw,manifest_sha256=cache.digest(raw.encode())))

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_complete_packet_matches_partial_without_xml_copy(self):
        with self.fixed_versions():
            self.prepare('partial')
            manifest = self.complete_pin()
            self.assertTrue(agent_indexed.available(dict(object_id=self.oid),self.config))
            result = self.prepare('complete')
        self.assertEqual(result['baseline_kind'],'complete')
        self.assertEqual(result['baseline_id'],manifest['baseline_id'])
        self.assertEqual(result['plan']['baseline_id'], manifest['baseline_id'])
        self.assertEqual(result['plan']['baseline_commit'], manifest['git_xml']['commit'])
        self.assertEqual(result['plan']['baseline_tree'], manifest['git_xml']['tree'])
        self.assertEqual(agent_indexed._basis(self.config)['kind'],'complete')
        def contents(kind):
            folder = self.case.work/kind
            packet = native.inflate((folder/'packet.bin').read_bytes()[len(native.SERIALIZER):])
            _, end = native.read_record(packet, 0)
            storage, _ = native.read_record(packet, end+4)
            return storage, (folder/'plan.diff').read_bytes()
        # Only the addressed owner belongs in the complete request graph.
        self.assertEqual(contents('partial'), contents('complete'))
        packet = commit_artifacts.artifact(self.case.work/'complete')['packet']
        self.assertEqual(packet['changed_ids'], [self.oid])
        self.assertEqual([row['id'] for row in packet['requested']], [self.oid])

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_complete_rejects_bad_pin_bad_index_and_ambiguous_owner(self):
        manifest = self.complete_pin(ambiguous=True)
        for field, update in [('owner',{}),('tree',dict(git_xml=dict(manifest['git_xml'],tree='f'*40))),
                              ('index',dict(type_index_ref='{}')),('generation',dict(cache_generation='f'*32))]:
            with self.subTest(field=field):
                self.publish_pin(dict(manifest,**update))
                with self.assertRaises(ValueError) as failed:
                    self.prepare(field)
                self.assertNotIsInstance(failed.exception, agent_indexed.NotApplicable)
                if field=='owner':
                    self.assertIn('Ambiguous complete',str(failed.exception))
                self.assertFalse((self.case.work/field/'packet.bin').exists())
        self.repo.cache_snapshots.assert_not_called()

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_complete_rejects_stale_version_before_packet_publication(self):
        self.complete_pin()
        self.repo.check_version.side_effect = [None, None, ValueError('version changed')]
        with self.assertRaisesRegex(ValueError, 'version changed'):
            self.prepare('late')
        self.assertFalse((self.case.work/'late/packet.bin').exists())

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_complete_requires_bound_platform_inventory_and_sqlite(self):
        self.complete_pin(corrupt='ConfigDumpInfo.xml')
        with self.assertRaisesRegex(ValueError, 'ConfigDumpInfo'):
            self.prepare('invalid')
        self.repo.cache_snapshots.assert_not_called()
        self.config.pop('shared_native_directory')
        db = self.case.cache.directory/workspace_index.DATABASE
        db.rename(db.with_suffix('.offline'))
        with self.assertRaisesRegex(ValueError, 'Missing complete workspace index'):
            agent_indexed.available(dict(object_id=self.oid),self.config)

    def test_auto_cli_shared_records_and_warm_packet(self):
        self.check_cli('partial')

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_auto_cli_complete_shared_records_and_warm_packet(self):
        self.complete_pin()
        self.check_cli('complete')

    def check_cli(self, kind):
        self.config.update(shared_native_directory=str(self.pool),username='reader',password_env='TEST_CRS')
        with (patch('crs_tools.repository.repository_objects.RepositoryObjects',return_value=self.repo),
              patch('crs_tools.repository.repository_connection.RepositorySession.authenticate'),
              patch.dict(os.environ,TEST_CRS=''),
              self.fixed_versions()):
            for name in ('cold','warm'):
                output = self.case.work/name
                output.mkdir()
                params = dict(directory=str(self.case.working), output_directory=str(output),
                              object_id=self.oid, expected_version=dict(cache.descriptor_fields(self.headers))[self.oid]['version'])
                request = dict(schema=1,action='changes.prepare',profile='fixture',params=params)
                result = agent_cli.enrich(request,agent_cli.backend(request,self.config),self.config)
                self.assertEqual(result['baseline_kind'], kind)
                self.assertTrue(result['baseline_refresh_required'])
                self.assertTrue((output/'packet.bin').is_file())
        self.repo.cache_snapshots.assert_called_once()
        self.assertTrue(all(not row['streams'] for row in self.repo.cache_snapshots.call_args.args[2]))
        with workspace_index._database(self.case.cache.directory) as db:
            names = {name for name, in db.execute('SELECT name FROM preparation_sources')}
        self.assertEqual(names,{'metadata/'+self.oid,'metadata/'+self.root})
        for path in ('packet.bin','plan.diff'):
            self.assertEqual((self.case.work/'cold'/path).read_bytes(),(self.case.work/'warm'/path).read_bytes())

    def test_missing_stream_uses_pinned_cf_between_sqlite_and_repository(self):
        self.config.update(shared_native_directory=str(self.pool))
        self.prepare('shared')
        self.backup.rename(self.cf)
        key = next(iter(self.case.state['objects'][self.oid]['externals']))
        self.repo.cache_snapshots.reset_mock()
        original = shared_native.SharedCache.selected
        def partial(instance, state, names):
            return original(instance, state, names - {key})
        selected = cache.Cache.selected
        seen = []
        def record(instance, state, names):
            seen.append(names)
            return selected(instance, state, names)
        digest = cache.cf_digest
        def fragment_only(path):
            self.assertNotEqual(path, self.cf, 'unexpected full source hash')
            return digest(path)
        with (patch.object(shared_native.SharedCache, 'selected', partial),
              patch.object(cache.Cache, 'selected', record),
              patch.object(cache, 'cf_digest', side_effect=fragment_only)):
            self.prepare('fallback')
        self.assertEqual(seen, [{key}])
        self.repo.cache_snapshots.assert_not_called()
        self.assertEqual((self.case.work/'shared/plan.diff').read_bytes(),
                         (self.case.work/'fallback/plan.diff').read_bytes())

    def test_cf_tampering_is_not_hidden_by_addressed_request(self):
        self.backup.rename(self.cf)
        state = self.case.cache.load_index()
        state['packed_entries'][self.oid]['sha256'] = '0'*64
        with patch.object(cache.Cache, 'load_index', return_value=state):
            with self.assertRaisesRegex(ValueError, 'Indexed CF member checksum mismatch'):
                self.prepare('invalid')
        self.repo.cache_snapshots.assert_not_called()
        self.assertFalse((self.case.work/'invalid/packet.bin').exists())

    def test_only_one_missing_stream_is_requested(self):
        self.prepare('first')
        key = next(iter(self.case.state['objects'][self.oid]['externals']))
        with workspace_index._database(self.case.cache.directory,write=True) as db:
            db.execute('DELETE FROM preparation_sources WHERE name=?',(key,))
        self.repo.cache_snapshots.reset_mock()
        self.prepare('second')
        self.repo.cache_snapshots.assert_called_once()
        row, = self.repo.cache_snapshots.call_args.args[2]
        self.assertEqual(row['object_id'],self.oid)
        self.assertEqual([s['name'] for s in row['streams']],[key])

    def test_git_selection_with_one_changed_file_and_no_cf(self):
        root = self.case.cache.directory
        pointer = root/'baseline.json'
        # A Git environment may inherit a whole directory through an NTFS junction.
        xml = Path(self.case.basis['baseline_directory'])
        previous = uuid.uuid4().hex
        physical = xml.parent.parent/previous/'xml'/'CommonForms'
        physical.parent.mkdir(parents=True)
        (xml/'CommonForms').rename(physical)
        partial_snapshot._join(physical,xml/'CommonForms')
        coverage = xml.parent/workspace_index.XML
        partial_baseline.json_file(coverage,dict(self.case.coverage,shared_directories={'CommonForms':previous}))
        checksum = cache.digest(coverage.read_bytes())
        marker = xml/partial_baseline.MARKER
        partial_baseline.json_file(marker,dict(json.loads(marker.read_bytes()),coverage_sha256=checksum))
        manifest = xml.parent/'manifest.json'
        partial_baseline.json_file(manifest,dict(json.loads(manifest.read_bytes()),coverage_sha256=checksum))
        partial_baseline.json_file(pointer,dict(json.loads(pointer.read_bytes()),workspace_layout='git',
                                               manifest_sha256=cache.digest(manifest.read_bytes())))
        working = self.case.work/'selection'
        source, = self.case.working.rglob('Form.xml')
        selected = working/source.relative_to(self.case.working)
        selected.parent.mkdir(parents=True)
        selected.write_bytes(source.read_bytes())
        expected = dict(cache.descriptor_fields(self.headers))[self.oid]['version']
        self.config.update(shared_native_directory=str(self.pool))
        for version in (expected+1,expected):
            output = self.case.work/str(version)
            output.mkdir()
            params = dict(directory=str(working),output_directory=str(output),object_id=self.oid,expected_version=version)
            self.assertTrue(agent_indexed.available(params,self.config))
            if version != expected:
                with self.assertRaisesRegex(ValueError,'expected version'):
                    agent_indexed.prepare(self.repo,params,self.config)
                self.assertFalse((output/'packet.bin').exists())
            else:
                agent_indexed.prepare(self.repo,params,self.config)
                self.assertEqual(commit_artifacts.artifact(output)['packet']['changed_ids'],[self.oid])
        self.repo.cache_snapshots.assert_called_once()

    def test_two_existing_owners_in_one_projection(self):
        catalog = self.case.ids['Catalog']
        path = self.case.coverage['objects'][catalog]['definition']['path']
        original = (Path(self.case.basis['baseline_directory'])/path).read_text(encoding='utf-8-sig')
        edited = self.case.working/path
        edited.parent.mkdir(parents=True,exist_ok=True)
        self.assertIn('<Comment/>',original)
        edited.write_text(original.replace('<Comment/>','<Comment>test</Comment>',1),encoding='utf-8')
        self.prepare('two')
        packet = commit_artifacts.artifact(self.case.work/'two')['packet']
        self.assertEqual(set(packet['changed_ids']),{self.oid,catalog})
        first, extra = self.repo.cache_snapshots.call_args_list
        self.assertEqual(set(first.args[0]),{self.oid,catalog,self.root})
        self.assertEqual([r['name'] for r in extra.args[0].values()],['CRSFormOwnerExchangePlan'])
        self.assertFalse(extra.args[2][0]['streams'])

    def test_corrupted_cache_is_not_replaced_silently(self):
        self.prepare('first')
        with workspace_index._database(self.case.cache.directory,write=True) as db:
            db.execute('UPDATE preparation_sources SET payload=zeroblob(4) WHERE name=?',(self.oid,))
        self.repo.cache_snapshots.reset_mock()
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):
            self.prepare('damaged')
        self.repo.cache_snapshots.assert_not_called()
        self.assertFalse((self.case.work/'damaged/packet.bin').exists())

    def test_stale_source_reports_affected_objects(self):
        self.repo.check_version.side_effect = ValueError('head changed')
        self.repo.descriptions.side_effect = lambda ids,**options:{}
        with self.assertRaisesRegex(ValueError,'conflict.*'+self.oid):
            self.prepare('conflict')
        self.repo.cache_snapshots.assert_not_called()
        self.assertFalse((self.case.work/'conflict/packet.bin').exists())

    def test_incorrect_indexed_position_is_not_trusted(self):
        state = self.case.cache.load_index(keyed=True)
        fields = dict(cache.descriptor_fields(self.headers))
        fields[self.oid]['pos'] += 1
        workspace_index.remember_descriptions(self.case.cache.directory,state['generation'],fields.items())
        with self.assertRaisesRegex(ValueError,'descriptor differs'):
            self.prepare('position')
        self.repo.descriptions.assert_not_called()
        self.assertFalse((self.case.work/'position/packet.bin').exists())

    def test_registration_change_is_not_a_local_edit(self):
        definition = self.case.coverage['objects'][self.oid]['definition']
        path = self.case.working/definition['path']
        xml = path.read_text(encoding='utf-8-sig')
        path.write_text(xml.replace(definition['name'],'RenamedForm'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'cannot change registration'):
            self.prepare('renamed')
        self.assertFalse((self.case.work/'renamed/compiled').exists())

    def test_version_change_during_compilation_withholds_packet(self):
        self.repo.check_version.side_effect = [None,None,ValueError('version changed')]
        with self.assertRaisesRegex(ValueError,'version changed'):
            self.prepare('late')
        self.assertFalse((self.case.work/'late/packet.bin').exists())
