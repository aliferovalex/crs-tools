"""Repository reads for per-revision Git publication, without a live repository."""
import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.changes import extension_image
from crs_tools.changes.native_history import History, HistoryStateError
from crs_tools.workspace import environment_export, sync


class RevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.repo = Mock(work=self.work)
        self.repo.session.platform = '8.5.1.1529'
        self.repository, self.version, self.user = [str(uuid4()) for _ in range(3)]
        self.repo.repository_id.return_value = self.repository
        self.repo.session.version.return_value = self.version

    def test_preview_serves_native_delta_only_for_checked_repository_platform_and_tip(self):
        from crs_tools.changes.native_history import version_scope, preview_numbers
        from crs_tools.cache.repository_cache import read_delta
        old = str(uuid4())
        prior = dict(repository_id=self.repository, repository_version=old, number=6)
        binding = dict(repository_id=self.repository,repository_version=self.version,
                       platform=self.repo.session.platform)
        rows = [dict(number=6,id=old),dict(number=7,id=self.version)]
        self.repo.context_delta.return_value = ({},[],0)
        with version_scope(), patch.object(History,'versions',return_value=rows) as calls, \
                patch('crs_tools.changes.native_history.RepositoryObjects',return_value=self.repo):
            sync.read_head(self.repo.session,self.work,prior)
            info = read_delta(self.repo,prior,binding)[2]
            self.assertEqual((info['base_number'],info['target_number']),(6,7))
            calls.assert_called_once_with(include_file=False,since=6)
            for field in binding:
                self.assertFalse(preview_numbers(dict(binding,**{field:str(uuid4())})))
            with version_scope():
                self.assertFalse(preview_numbers(binding))
            with self.assertRaisesRegex(ValueError,'earlier version'):
                read_delta(self.repo,dict(prior,repository_number=5),binding)
            self.repo.context_delta.assert_called_once_with(old,self.version,7)
        self.assertFalse(preview_numbers(binding))

    def test_initial_recheck_requires_continuity_and_exact_observed_version(self):
        old, middle = str(uuid4()), str(uuid4())
        prior = dict(repository_id=self.repository, repository_version=old, number=804, verify_ancestor=True)
        rows = [dict(number=804,id=old),dict(number=806,id=self.version)]
        with patch.object(History,'versions',return_value=rows), \
                patch('crs_tools.changes.native_history.RepositoryObjects',return_value=self.repo):
            with self.assertRaisesRegex(HistoryStateError, 'Incomplete history'):
                sync.read_head(self.repo.session, self.work, prior)
            rows.append(dict(number=805, id=middle))
            result = sync.read_head(self.repo.session, self.work, prior)
            self.assertEqual(result['verified_ancestor'], old)
            prior.update(observed_head=(805, str(uuid4())))
            with self.assertRaisesRegex(HistoryStateError, 'Observed revision'):
                sync.read_head(self.repo.session, self.work, prior)

    def test_revision_headers_read_names_labels_and_validate_every_number(self):
        old = str(uuid4())
        prior = dict(repository_id=self.repository, repository_version=old, number=6)
        row = dict(number=8, id=self.version, user=self.user, comment='Полный\nкомментарий',
                   date='2026-03-12T10:01:05', labels=[dict(number=8, name='test')])
        versions = [row, dict(number=6, id=old)]
        def probe():
            return sync.read_head(self.repo.session, self.work, prior, include_revisions=True)
        with patch.object(History, 'versions', return_value=versions), \
                patch('crs_tools.changes.native_history.RepositoryObjects', return_value=self.repo), \
                patch('crs_tools.repository.repository_user_rpc._statistics',
                      return_value={self.user: (dict(name='Иван'), 'never copied')}) as users:
            with self.assertRaisesRegex(HistoryStateError, 'Missing'):
                probe()
            users.assert_not_called()
            versions.append(dict(row, number=7, id=str(uuid4()), labels=[]))
            result = probe()
            self.assertEqual([r['number'] for r in result['revisions']], [7, 8])
            self.assertEqual(result['revisions'][1]['labels'], row['labels'])
            self.assertEqual(result['revisions'][1]['author'], 'Иван')
            self.assertNotIn('never copied', repr(result))
            versions[2]['id'] = old
            with self.assertRaises(HistoryStateError):
                probe()
            self.assertNotIn('revisions', sync.read_head(self.repo.session, self.work, prior))

    def test_scoped_authors_keep_git_metadata_and_preview_registration_checks(self):
        from crs_tools.workspace import revision_history
        from crs_tools.repository.repository_user_rpc import STATISTICS
        from xml.etree import ElementTree as ET
        from test_agent_mcp import crs_reply
        old = str(uuid4())
        prior = dict(repository_id=self.repository, repository_version=old, number=6, coverage='complete')
        row = dict(number=8, id=self.version, user=self.user, comment='Full\ncomment',
                   date='2026-03-12T10:01:05', labels=[dict(number=8, name='test')])
        versions = [dict(number=6, id=old), dict(row, number=7, id=str(uuid4()), labels=[]), row]
        requests = []

        def receive(method, write, params):
            self.assertEqual(method, STATISTICS)
            node = ET.Element('params')
            params(node)
            self.assertEqual(node[1].attrib, dict(value='true'))
            requests.append([ref.attrib['value'] for ref in node[0]])
            write(crs_reply(f'<crs:users><crs:value><crs:first value="{self.user}"/><crs:second>'
                            f'<crs:info><crs:id value="{self.user}"/><crs:name value="Old"/>'
                            '<crs:rights value="1"/></crs:info><crs:removed value="true"/>'
                            '</crs:second></crs:value></crs:users>'))

        self.repo.session.receive.side_effect = receive
        def probe(authors=True):
            return sync.read_head(self.repo.session, self.work, prior, include_revisions=True,
                                  include_authors=authors)
        with patch.object(History, 'versions', return_value=versions), \
                patch.object(History, 'objects', return_value=[]) as objects, \
                patch('crs_tools.changes.native_history.RepositoryObjects', return_value=self.repo):
            for kind in ('cf', 'cfe'):
                prior['kind'] = kind
                root = str(uuid4())
                self.repo.depot_identifiers.return_value = (self.repository, root)
                self.repo.session.platform = '8.3.27.1936'
                self.assertEqual(len(probe(False)['revisions']), 2)
                self.assertEqual(requests, [])
                if kind == 'cf':
                    self.assertEqual(objects.call_count, 2)
                    objects.return_value = [dict(id=root, deleted=True)]
                    self.assertIn('history_block', probe(False))
                    objects.side_effect = [[dict(id=root, deleted=True)], []]
                    self.assertTrue(probe(False)['revisions'][0]['cf_membership'])
                    item = dict(id=root, class_id='doc', parent_id='owner', deleted=False, own_version=2)
                    for change in (dict(name='B'), dict(parent_id='other'), dict(class_id='other')):
                        objects.side_effect = [[dict(item, name='A')], [dict(item, **change)]]
                        self.assertEqual('history_block' in probe(False), 'name' not in change)
                    objects.side_effect = None
                    objects.return_value = []
                with patch.object(History, 'versions', return_value=versions[1:]):
                    with self.assertRaises(HistoryStateError):
                        probe(False)
                selected = probe()['revisions']
                self.assertEqual(requests, [[root]])
                self.repo.session.platform = '8.3.25.1'
                legacy = probe()['revisions']
                self.assertEqual(requests.pop(), [])
                self.assertEqual(selected, legacy)
                for actual, expected in zip(selected, legacy):
                    meta = dict(actual, path=kind, profile='lab', repository_id=self.repository)
                    self.assertEqual(revision_history.commit_metadata(meta, actual),
                                     revision_history.commit_metadata(meta, expected))
                    self.assertEqual(actual['author'], 'Old')
                requests.clear()
                self.repo.session.platform = '8.3.27.1936'
                self.repo.session.version.return_value = old
                self.assertNotIn('revisions', probe())
                self.assertEqual(requests, [])
                self.repo.session.version.return_value = self.version

    def test_unknown_author_keeps_uuid_after_one_full_fallback(self):
        from crs_tools.agent.queries import versions
        from crs_tools.workspace import revision_history
        old, root = str(uuid4()), str(uuid4())
        self.repo.session.platform = '8.3.27.1936'
        self.repo.session.depot_info_ids = dict(depotID=self.repository, rootID=root)
        item = dict(number=7, id=self.version, user=self.user, comment='test',
                    date='2026-03-12T10:01:05', labels=[])
        params = dict(offset=0, limit=1, include_user_names=True)
        self.repo.versions.return_value = [item]
        with patch('crs_tools.repository.repository_user_rpc._statistics', return_value={}) as stats:
            page = versions(self.repo, self.repo.session, params)
            self.assertEqual(page['versions'], [dict(item, user_name=None)])
            rows = revision_history.read(self.repo.session, [item], {6:old, 7:self.version}, 6, 7)
            self.assertEqual(rows[0]['author'], self.user)
            self.assertEqual([x.kwargs['author_root'] for x in stats.call_args_list], [root, None, root, None])

    def historical(self, kind, root):
        path = 'src/cf' if kind == 'cf' else 'src/cfe/Example'
        config = dict(platform=self.repo.session.platform, url='tcp://localhost/example',
                      shared_native_directory=self.work, compiler_timeout_seconds=120)
        old = dict(root_id=root, coverage='partial' if kind == 'cf' else 'complete', platform=config['platform'],
                   repository_id=self.repository, repository_version=str(uuid4()), number=6, path=path,
                   profile='source', kind=kind, endpoint=environment_export.snapshot.snapshot_endpoint(config['url']))
        return dict(old, number=7, historical=True, repository_version=str(uuid4()), prior=old, preceding=old,
                    head_number=8, head_version=self.version, series=dict(work=self.work)), config

    def export(self, kind, root, archive, *, designer='unused'):
        from crs_tools.cache.shared_extension import ExtensionCache
        row, config = self.historical(kind, root)
        config['designer'] = designer
        from crs_tools.changes.extension_repository_base import inspect_archive
        ExtensionCache(config, row).publish(inspect_archive(archive), number=7)

        version = dict(number=7, id=row['repository_version'])
        with patch.object(History, 'versions', return_value=[version]), \
                patch.object(ExtensionCache, 'restore', side_effect=AssertionError('unexpected archive')):
            result = environment_export.export_component(self.repo, row, config, self.work)
        self.repo.session.receive.assert_not_called()
        self.repo.check_version.assert_called_with(self.version)
        self.assertEqual(result[0][0]['repository_version'], row['repository_version'])
        return result[0]

    def test_batch_path_comparisons_reject_missing_extra_or_truncated_output(self):
        from crs_tools.workspace.environment_snapshot import _membership_changes
        before, after = '1'*40, '2'*40
        header = f'{before} {after}\n'.encode()
        for response in (b'', header*2, header+b'A\0path', header+b'X\0file\0', header+b'D\0x\0D\0x\0'):
            with self.subTest(response=response), self.assertRaises(ValueError):
                git = Mock()
                git.execute.return_value.stdout = response
                _membership_changes(git, [(before, after)])

    def test_unavailable_baseline_never_downloads_a_version(self):
        for kind in ('cf','cfe'):
            row, config = self.historical(kind, str(uuid4()))
            config['cache_directory'] = self.work
            with patch.object(History, 'versions', return_value=[dict(number=7, id=row['repository_version'])]), \
                    self.assertRaises(ValueError):
                environment_export.export_component(self.repo, row, config, self.work)
        self.repo.session.receive.assert_not_called()
        self.repo.download_version.assert_not_called()

    def test_historical_gap_and_swapped_identity_fail_before_export(self):
        row, config = self.historical('cf', str(uuid4()))
        with patch.object(History, 'versions', return_value=[dict(number=7, id=self.version)]), \
                self.assertRaises(HistoryStateError):
            environment_export.export_component(self.repo, row, config, self.work)
        row['preceding'] = dict(row['prior'], number=5)
        with self.assertRaisesRegex(ValueError, 'verified plan'):
            environment_export.export_component(self.repo, row, config, self.work)
        self.repo.session.receive.assert_not_called()

    def test_planned_versions_bind_predecessor_step_and_head_before_rpc(self):
        from crs_tools.workspace import revision_delta
        for kind in ('cf','cfe'):
            for replaced in (7,8,9):
                row,config = self.historical(kind,str(uuid4()))
                row.update(number=8,head_number=9,preceding=dict(row['prior'],number=7,
                           repository_version=str(uuid4())))
                plan = {7:row['preceding']['repository_version'],8:row['repository_version'],
                        9:row['head_version']}
                plan[replaced] = str(uuid4())
                row['series']['identities'] = plan
                with self.subTest(kind=kind,number=replaced), self.assertRaisesRegex(ValueError,'verified plan'):
                    revision_delta.check(self.repo,row,config)
                self.repo.check_version.assert_not_called()
        self.repo.session.receive.assert_not_called()

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_explicit_cf_archive_is_compiled_in_isolation(self):
        from crs_tools.build import historical_cf
        from crs_tools.cache import repository_cache
        from crs_tools.workspace import repository_baseline
        from test_partial_structure_preparation import PartialStoredPreparationTests
        from test_repository_cache import joined_snapshots
        fixture = PartialStoredPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case = fixture.case
        active = (case.cache.directory/'current.json').read_bytes()
        archive = self.work/'version.bin'
        archive.write_bytes(base64.b64decode(joined_snapshots(list(case.data['snapshots'].values()))))
        root, platform = case.ids['Configuration'], case.data['platform']
        records, headers, image, streams = historical_cf.decode(archive, root, platform)
        cache = repository_cache.Cache(self.work/'history')
        state = dict(repository_id=self.repository, repository_version=self.version, root_id=root,
                     platform=platform, objects=records)
        receipt = cache.publish(image, state, file_backed=True, packed_streams=streams, headers=headers)
        basis = repository_baseline.initialize(dict(cache_directory=str(cache.directory), workspace_layout='git',
            generation=receipt['generation'], executable=os.environ['CRS_IBCMD_TEST_EXE'], allow_partial=True))
        self.assertEqual(basis['repository_version'], self.version)
        self.assertTrue((cache.directory/'baselines'/basis['baseline_id']/'xml'/'Configuration.xml').is_file())
        self.assertGreater(basis['file_count'], 1)
        self.assertEqual(active, (case.cache.directory/'current.json').read_bytes())

    def test_cf_repeated_module_returns_to_original_tree_and_rejects_bad_body(self):
        from hashlib import sha256
        from crs_tools.formats import native_metadata as native
        from crs_tools.metadata import metadata_identifiers as mi
        from crs_tools.workspace import revision_delta as delta, git_baseline as gb
        from test_repository_cache import docs, CHILD
        from test_module_commit import native_module
        root = str(uuid4())
        git = gb.Git(self.work/'git')
        git.initialize()
        name, key = 'CommonModules/Example/Ext/Module.bsl', CHILD+'.0'
        original, edited = '// start\r\n', '// revised\r\n'
        values = {name:original.encode('utf-8-sig'),
                  'Configuration.xml':f'<MD><Configuration uuid="{root}"/></MD>'.encode()}
        tree = git.tree(values)
        source = gb.Tree(git, tree)
        files = source.inventory()
        files[name]['owner_ids'] = [CHILD]
        coverage = dict(files=files, objects={CHILD:dict(class_id=mi.class_id('CommonModule'))},
                        entries={CHILD:dict(owner_id=CHILD, outputs=[]),
                                 key:dict(owner_id=CHILD, status='supported', outputs=[name])})
        token = str(uuid4())
        desc = dict(class_id=mi.class_id('CommonModule'), parent_id=root, externals={key:token})
        state = dict(objects={CHILD:desc}, entries={CHILD:sha256(b'body').hexdigest()})
        store, history = Mock(), Mock()
        store.selected.return_value = {key:native.compress(native_module(original))}
        row, config = self.historical('cf', root)
        from crs_tools.workspace.history_git import HistoryGit
        stream = self.enterContext(HistoryGit(git))
        row['series'].update(basis=(source, coverage, state, store), git_history=stream)
        row['preceding'].update(tree=tree, files=len(files), index_sha256=delta.snapshot.index_hash(files))

        def step(number, stamp, body=b'body'):
            row.update(number=number, repository_version=str(uuid4()))
            history.objects.return_value = [dict(id=CHILD, version=number, own_version=number,
                                                  deleted=False, **desc)]
            hdr = docs(CHILD,root,streams={key:stamp})
            hdr[0][2] = native.atom(desc["class_id"])
            def read(repo, rows, head, folder, streams=None):
                if rows:
                    yield CHILD,hdr,native.compress(body),({key:native.compress(native_module(edited))} if streams else {})
            with patch.object(delta,'records',read):
                (meta, result, _), _ = delta.configuration(self.repo, history, row, config, self.work,
                    dict(number=number, endpoint=config['url'], profile='source'))
            stream.checkpoint('refs/crs-sync/'+'a'*64+'/'+str(number)*64, dict(tree=result.oid))
            row['preceding'] = dict(meta, tree=result.oid)
            return result.oid
        first = step(7, str(uuid4()))
        self.assertEqual(git.files(first)[name], edited.encode('utf-8-sig'))
        self.assertEqual(step(8, token), tree)
        with self.assertRaisesRegex(ValueError, 'historical CF body'):
            step(9, token, b'other')
        self.repo.version_storage.assert_not_called()

    def test_existing_paths_round_trip_without_whole_index(self):
        from crs_tools.workspace.history_git import HistoryGit
        from crs_tools.workspace.git_repository import Git
        git = Git(self.work/'local.git')
        git.initialize()
        original = {'CommonModules/Пример/Ext/Module.bsl': b'first',
                    'CommonModules/Пример.xml': b'xml', 'Configuration.xml': b'root'}
        tree = git.tree(original)
        name = next(iter(original))
        stream = self.enterContext(HistoryGit(git))
        edited = stream.project(tree, {name:b'second', 'Configuration.xml':b'new'}).tree
        ref = 'refs/crs-sync/'+'a'*64+'/'
        stream.checkpoint(ref+'1'*64, dict(tree=edited))
        self.assertEqual(git.files(edited), {**original, name:b'second', 'Configuration.xml':b'new'})
        self.assertEqual(stream.project(edited, original).tree, tree)
        stream.checkpoint(ref+'2'*64, dict(tree=tree))
        from crs_tools.workspace.environment_snapshot import _membership_changes
        moved = git.tree({'New.xml':original[name]}, base=tree, removed=[name])
        self.assertEqual(_membership_changes(git, [(tree, x) for x in (edited, moved, tree, edited)]),
                         {(tree,edited):{}, (tree,moved):{name:b'D', 'New.xml':b'A'}, (tree,tree):{}})
        with self.assertRaises(ValueError):
            stream.project(tree, {}, removed=['CommonModules/Other.xml'])
        self.assertIsNone(git.head())

    def test_incomplete_or_repeated_history_is_not_a_delta(self):
        from crs_tools.workspace import revision_delta
        history = Mock()
        item = dict(id=str(uuid4()), version=7, deleted=False, own_version=2)
        history.objects.return_value = [item, item]
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            revision_delta.changes(history, 7, 7)
        history.objects.return_value = [item]
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            revision_delta.changes(history, 8, 8)
        self.repo.cache_snapshots.return_value = {}
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            list(revision_delta.records(self.repo, {item['id']:item}, self.version, self.work))
        self.repo.version_storage.assert_not_called()

    def test_extension_delta_can_reverse_a_newer_cache_without_requesting_new_objects(self):
        from crs_tools.workspace import revision_delta
        history = Mock()
        history.objects.return_value = [
            dict(id='added', version=9, own_version=1, deleted=False),
            dict(id='changed', version=9, own_version=3, deleted=False),
            dict(id='removed', version=9, own_version=2, deleted=True),
        ]
        before = {oid: dict(id=oid, version=8, deleted=False) for oid in ('changed', 'removed')}
        history.descriptions_at.return_value = before
        base = dict(repository_number=9, repository_version=self.version)
        row = dict(number=8, head_version=self.version)
        snapshots = [(oid, [revision_delta.native.atom(0)], b'', {}) for oid in before]
        with patch.object(revision_delta, 'records', return_value=snapshots) as records:
            docs, removed, details = revision_delta.extension_delta(self.repo, history, base, row, self.work)
        self.assertEqual(docs.keys(), before.keys())
        history.descriptions_at.assert_called_once_with(set(before), 8, range(8, 0, -1), include_deleted=True)
        records.assert_called_once_with(self.repo, before, self.version, self.work)
        self.assertEqual(removed, {'added'})
        self.assertEqual((details['base_number'], details['target_number']), (9, 8))
        history.descriptions_at.return_value = {'changed': before['changed']}
        with self.assertRaisesRegex(ValueError, 'Missing prior extension descriptors'):
            revision_delta.extension_delta(self.repo, history, base, row, self.work)
        self.repo.download_version.assert_not_called()
        self.repo.version_storage.assert_not_called()

    def test_missing_extension_seeds_only_selected_scope_and_replays_from_head(self):
        from crs_tools.workspace import revision_delta
        from crs_tools.cache.shared_extension import ExtensionCache
        from crs_tools.cache import shared_native
        original, archive = self.cfe_fixture()
        row, config = self.historical('cfe', original.manifest.root_id)
        config['extension_scope'] = ('release', 'example')
        other = ExtensionCache(dict(config, extension_scope=('dev','example')), row)
        from crs_tools.changes.extension_repository_base import inspect_archive
        other.publish(inspect_archive(archive), number=7)
        with shared_native.database(other.path) as db:
            prior = shared_native._head(db, other.env)
        history = Mock()
        history.objects.return_value = []
        history.descriptions_at.return_value = {}
        self.repo.cache_snapshots.return_value = {}
        self.repo.version_storage.return_value = archive
        cache = ExtensionCache(config, row)
        self.assertTrue(cache.missing())
        for _ in range(2):
            row['series'] = dict(work=self.work)
            with revision_delta.extension(self.repo, history, row, config, self.work, row) as (old, new, info):
                self.assertEqual(old.entries, new.entries)
                self.assertEqual((info['base_number'], info['target_number']), (8,7))
        self.repo.version_storage.assert_called_once_with(self.version)
        self.assertFalse(cache.missing())
        with shared_native.database(cache.path, write=True) as db:
            self.assertEqual(shared_native._head(db, other.env), prior)
            db.execute("UPDATE snapshots SET proof=X'' WHERE env=?", (cache.env,))
        row['series'] = dict(work=self.work)
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            with revision_delta.extension(self.repo, history, row, config, self.work, row):
                self.fail('accepted corrupt extension')
        self.repo.version_storage.assert_called_once_with(self.version)

    def test_missing_extension_rejects_bad_head_identity_or_root(self):
        from crs_tools.workspace import revision_delta
        from crs_tools.cache.shared_extension import ExtensionCache
        original, archive = self.cfe_fixture()
        row, config = self.historical('cfe', original.manifest.root_id)
        self.repo.version_storage.return_value = archive
        for reason in ('repository_id','platform','head_version','number','advanced','root'):
            current = dict(row)
            history = Mock()
            if reason == 'number':
                history.check_version_identities.side_effect = ValueError('bad number')
            elif reason == 'root':
                current['prior'] = dict(row['prior'], root_id=str(uuid4()))
            elif reason == 'advanced':
                self.repo.check_version.side_effect = [None, ValueError('advanced')]
            else:
                current[reason] = str(uuid4())
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                with revision_delta.extension(self.repo, history, current, config, self.work, current):
                    self.fail('accepted mismatched extension')
            self.repo.check_version.side_effect = None
            self.assertTrue(ExtensionCache(config, row).missing())
        self.assertEqual(self.repo.version_storage.call_count, 2)

    def test_extension_step_rejects_modified_private_data(self):
        from crs_tools.workspace import revision_delta
        from crs_tools.cache.shared_extension import ExtensionCache
        from crs_tools.changes.extension_repository_base import inspect_archive
        original, archive = self.cfe_fixture()
        row, config = self.historical('cfe', original.manifest.root_id)
        cache = ExtensionCache(config, row)
        cache.publish(inspect_archive(archive), number=7)
        with revision_delta.extension(self.repo, Mock(), row, config, self.work, row) as (_, index, _):
            self.assertIn(original.manifest.root_id, index.entries)
        row['preceding'] = dict(row['preceding'], repository_version=row['repository_version'])
        row['series']['step']['path'].write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'snapshot changed'):
            with revision_delta.extension(self.repo, Mock(), row, config, self.work, row):
                self.fail('accepted altered private data')
        self.repo.version_storage.assert_not_called()

    def cfe_fixture(self):
        from test_extension_repository_base import archive_for_cfe
        source = Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe'
        original = extension_image.read(source)
        archive = self.work/'source.bin'
        archive_for_cfe(source, archive)
        return original, archive

    def test_historical_index_binds_revision_without_touching_shared_head(self):
        from crs_tools.build import extension_refresh
        from crs_tools.cache.shared_extension import ExtensionCache
        original, payload = self.cfe_fixture()
        root = original.manifest.root_id
        row, config = self.historical('cfe',root)
        config['shared_native_directory'] = self.work/'active'
        config['extension_scope'] = ('test','sample')
        from crs_tools.changes.extension_repository_base import inspect_archive
        from crs_tools.workspace import revision_delta
        cache = ExtensionCache(config, row['prior'])
        cache.publish(inspect_archive(payload), number=6)
        before = cache.path.read_bytes()
        history = Mock()
        history.objects.return_value = []
        self.repo.cache_snapshots.return_value = {}
        with patch.object(extension_refresh, 'write_storage', side_effect=AssertionError('archive')), \
                patch.object(ExtensionCache, 'restore', side_effect=AssertionError('restore')):
            for number in (7, 8):
                with revision_delta.extension(self.repo, history, row, config, self.work, row) as (old, new, info):
                    self.assertEqual(old.entries, new.entries)
                    self.assertEqual((info['base_number'], info['target_number']), (number-1, number))
                    rows, read = extension_refresh.projection_records(new, root, row['platform'])
                    self.assertEqual(rows.keys(), original.manifest.entries.keys())
                    self.assertTrue(read(root))
                row = dict(row, preceding=dict(row), number=number+1, repository_version=str(uuid4()))
        self.assertEqual(before, cache.path.read_bytes())
        self.assertFalse((self.work/'cached-version.bin').exists())
        self.assertFalse((self.work/'prior-version.bin').exists())
        with self.assertRaisesRegex(ValueError, 'snapshot changed'):
            with cache.historical(row['series'], root, str(uuid4())):
                self.fail('accepted a different revision')

    def test_cfe_archive_has_the_original_records_before_designer(self):
        original, payload = self.cfe_fixture()
        root = original.manifest.root_id

        def designer(file, xml, *args):
            actual = extension_image.read(file)
            self.assertEqual(actual.manifest.root_id, root)
            self.assertEqual(actual.manifest.entries, original.manifest.entries)
            xml.mkdir()
            (xml/'Configuration.xml').write_text(f'<MD><Configuration uuid="{root}"/></MD>', encoding='utf-8')
            return {}, None

        tool = self.work/'1cv8.exe'
        tool.touch()
        with patch.object(environment_export, 'export_extension', designer):
            meta, _, _ = self.export('cfe', root, payload, designer=str(tool))
        self.assertEqual(meta['path'], 'src/cfe/Example')
        self.assertEqual(meta['number'], 7)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Local Designer not selected')
    def test_cfe_archive_round_trips_in_an_isolated_designer(self):
        original, payload = self.cfe_fixture()
        root = original.manifest.root_id
        meta, xml, files = self.export('cfe', root, payload, designer=os.environ['CRS_TEST_DESIGNER_851'])
        self.assertEqual(meta['root_id'], root)
        self.assertNotEqual(meta['repository_version'], self.version)
        self.assertTrue((xml/'Configuration.xml').is_file())
        self.assertGreater(len(files), 1)
