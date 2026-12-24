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
                patch('crs_tools.repository.repository_user_rpc.read_users',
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

    def export(self, kind, root, archive, *, designer='unused'):
        from test_agent_mcp import crs_reply
        from crs_tools.repository.repository_objects import GET_VERSION
        item = f'<crs:verNum value="7"/><crs:versionID value="{self.version}"/>'
        reply = crs_reply(f'<crs:info><crs:verNum value="7"/><crs:rootID value="{root}"/>'
                          f'<crs:version>{item}</crs:version><crs:info>{item}</crs:info>'
                          f'<crs:file>{archive}</crs:file></crs:info>')

        def receive(method, write, params, **options):
            self.assertEqual(method, GET_VERSION)
            write(reply)

        self.repo.session.receive.side_effect = receive
        row = dict(profile='source', number=7, historical=True, kind=kind, repository_id=self.repository,
                   repository_version=self.version, path='src/cf' if kind == 'cf' else 'src/cfe/Example',
                   prior=dict(root_id=root, coverage='partial' if kind == 'cf' else 'complete'))
        config = dict(platform=self.repo.session.platform, url='tcp://localhost/example',
                      ibcmd=os.environ.get('CRS_IBCMD_TEST_EXE'), designer=designer, compiler_timeout_seconds=120)
        with patch.object(History, 'versions', return_value=[dict(number=7, id=self.version)]) as versions:
            result = environment_export.export_component(self.repo, row, config, self.work)
            versions.assert_called_once_with(7, include_file=False, candidate_object=None, since=7)
        self.repo.check_version.assert_not_called()
        self.repo.session.version.assert_not_called()
        return result[0]

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_cf_archive_is_compiled_in_isolation(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests
        from test_repository_cache import joined_snapshots
        fixture = PartialStoredPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case = fixture.case
        self.repo.session.platform = case.data['platform']
        active = (case.cache.directory/'current.json').read_bytes()
        archive = joined_snapshots(list(case.data['snapshots'].values()))
        meta, folder, files = self.export('cf', case.ids['Configuration'], archive)
        self.assertEqual(meta['repository_version'], self.version)
        self.assertTrue((folder/'Configuration.xml').is_file())
        self.assertGreater(len(files), 1)
        self.assertEqual(active, (case.cache.directory/'current.json').read_bytes())

    def cfe_fixture(self):
        from test_extension_repository_base import archive_for_cfe
        source = Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe'
        original = extension_image.read(source)
        archive = self.work/'source.bin'
        archive_for_cfe(source, archive)
        return original, base64.b64encode(archive.read_bytes()).decode()

    def test_cfe_archive_has_the_original_records_before_designer(self):
        original, payload = self.cfe_fixture()
        root = original.manifest.root_id

        def designer(file, xml, *args):
            actual = extension_image.read(file)
            self.assertEqual(actual.manifest.root_id, root)
            self.assertEqual(actual.manifest.entries, original.manifest.entries)
            xml.mkdir()
            (xml/'Configuration.xml').write_text(f'<MD><Configuration uuid="{root}"/></MD>', encoding='utf-8')
            return {}

        with patch.object(environment_export, 'designer_export', designer):
            meta, _, _ = self.export('cfe', root, payload)
        self.assertEqual(meta['path'], 'src/cfe/Example')
        self.assertEqual(meta['number'], 7)

    @unittest.skipUnless(os.environ.get('CRS_TEST_DESIGNER_851'), 'Local Designer not selected')
    def test_cfe_archive_round_trips_in_an_isolated_designer(self):
        original, payload = self.cfe_fixture()
        root = original.manifest.root_id
        meta, xml, files = self.export('cfe', root, payload, designer=os.environ['CRS_TEST_DESIGNER_851'])
        self.assertEqual(meta['root_id'], root)
        self.assertEqual(meta['repository_version'], self.version)
        self.assertTrue((xml/'Configuration.xml').is_file())
        self.assertGreater(len(files), 1)
