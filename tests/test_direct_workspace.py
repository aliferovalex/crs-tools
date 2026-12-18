import base64
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock
from xml.etree import ElementTree as ET

from crs_tools.direct import workspace as direct_workspace
from crs_tools.runtime import resource_limits
from test_version_labels import OSCRIPT, ROOT as PROJECT
import test_repository_cache as cache_fixtures
from test_repository_cache import OLD, REPO, context
import test_agent_mcp as protocol


class DirectWorkspaceTests(unittest.TestCase):
    def setUp(self):
        cache_case = cache_fixtures.CacheTests()
        cache_case.setUp()
        self.addCleanup(cache_case.doCleanups)
        self.case = cache_case
        self.settings = dict(backend='ibcmd', executable='ibcmd-test.exe',
                             cache_directory=str(cache_case.cache.directory), seed_cf=cache_case.request['seed_cf'])

    def test_existing_basis_uses_live_binding_without_refresh(self):
        repository = mock.Mock()
        repository.session.platform = '8.5.1.1529'
        repository.session.version.return_value = OLD
        repository.repository_id.return_value = REPO
        params = dict(directory=str(self.case.work / 'workspace'), allow_partial=True)
        existing = dict(baseline_id='previous', reused=True)
        with mock.patch.object(direct_workspace.repository_baseline, 'reuse_current', return_value=existing) as reuse,              mock.patch.object(direct_workspace.repository_cache, 'refresh') as refresh:
            with self.assertRaisesRegex(ValueError, 'use_git'):
                direct_workspace.initialize(repository, params, self.settings)
            current = direct_workspace.initialize(repository, params, dict(self.settings, use_git=True))
        refresh.assert_not_called()
        repository.check_version.assert_called_once_with(OLD)
        self.assertEqual(reuse.call_args.kwargs, dict(allow_partial=True, repository_version=OLD,
                                                     repository_id=REPO, platform='8.5.1.1529'))
        self.assertEqual(current['baseline_id'], 'previous')

    def test_git_reconciliation_keeps_branch_and_result_shape(self):
        state = self.case.initial
        settings = dict(self.settings, xml_repository='separate.git', source_branch='repo/1c')
        params = dict(directory='working', baseline_directory='source')
        with mock.patch('crs_tools.workspace.xml_git.reconcile', return_value=dict(merged=True)) as reconcile:
            result = direct_workspace.reconcile_state(params, settings, state, '8.5.1.1529')
        self.assertEqual(reconcile.call_args.args[0]['xml_repository'], 'separate.git')
        self.assertEqual(reconcile.call_args.args[0]['source_branch'], 'repo/1c')
        self.assertEqual(result['compiler']['base_cf'], state['base_cf'])
        self.assertTrue(result['merged'])

    def test_advance_uses_existing_receipt_and_does_not_send_a_commit(self):
        repository = mock.Mock()
        state = self.case.initial
        receipt = dict(cache_directory=self.settings['cache_directory'], receipt_id='receipt',
                       receipt_sha256='proof', executable='ibcmd-test.exe', workspace_policy='preserve')
        with mock.patch.object(direct_workspace.repository_cache, 'refresh',
                               return_value=(self.case.cache, state, {})) as refresh, \
             mock.patch.object(direct_workspace.repository_baseline, 'advance',
                               return_value=dict(updated=True)) as advance:
            result = direct_workspace.advance(repository, dict(context=receipt, packet='approved-packet'))
        refresh.assert_called_once_with(repository, receipt['cache_directory'])
        advance.assert_called_once_with(dict(receipt, packet='approved-packet', generation=state['generation']),
                                        require_dump_info=True)
        self.assertEqual(result, dict(updated=True))
        self.assertFalse(repository.mock_calls)

    def test_advance_checks_the_packet_file_hash_against_the_existing_receipt(self):
        repository = mock.Mock()
        state = self.case.initial
        path = self.case.work / 'packet.bin'
        path.write_bytes(b'prepared configuration')
        receipt = dict(cache_directory=self.settings['cache_directory'], receipt_id='receipt',
                       receipt_sha256='proof', executable='ibcmd-test.exe')
        refresh = mock.patch.object(direct_workspace.repository_cache, 'refresh',
                                    return_value=(self.case.cache, state, {}))
        advance = mock.patch.object(direct_workspace.repository_baseline, 'advance',
                                    return_value=dict(updated=True))
        with refresh, advance as update:
            result = direct_workspace.advance(repository, dict(context=receipt, packet_file=str(path)))
        self.assertEqual(result, dict(updated=True))
        update.assert_called_once_with(dict(receipt, generation=state['generation']),
                                       packet_sha256=resource_limits.file_digest(path), require_dump_info=True)
        self.assertFalse(repository.mock_calls)

    def test_explicit_export_without_git_keeps_capture_checks_and_ignores_old_folder(self):
        repository = mock.Mock()
        params = dict(directory='working', baseline_directory='original', require_cached_basis=True)
        binding = dict(repository_version=OLD)
        with mock.patch('crs_tools.direct.workspace.refresh_settings',return_value=(None,{},binding)) as refresh, \
                mock.patch('crs_tools.direct.workspace.configuration_export.plan',return_value=dict(xml_paths=[])), \
                mock.patch('crs_tools.direct.workspace.read_basis',side_effect=AssertionError('legacy folder')):
            result = direct_workspace.prepare_configuration(repository,params,self.settings)
            self.assertFalse(result['has_changes'])
            repository.check_version.assert_called_once_with(OLD)
            with self.assertRaisesRegex(ValueError,'Без Git'):
                direct_workspace.prepare_configuration(repository,dict(params,baseline_directory=None),self.settings)
            refresh.assert_called_once()

    def test_full_noop_validates_live_version_without_compiling(self):
        repository = mock.Mock()
        repository.session.platform = '8.5.1.1529'
        repository.session.version.return_value = OLD
        repository.repository_id.return_value = REPO
        params = dict(directory='working', baseline_directory='source', require_cached_basis=False)
        settings = dict(backend='ibcmd', executable='test', base_cf='unused.cf')
        with mock.patch('crs_tools.direct.workspace.configuration_export.plan', return_value=dict(xml_paths=[])), \
             mock.patch('crs_tools.direct.workspace.configuration_commit.serialize') as compile:
            result = direct_workspace.prepare_configuration(repository, params, settings)
            self.assertFalse(result['has_changes'])
            repository.check_version.side_effect = ValueError('Repository changed')
            with self.assertRaisesRegex(ValueError, 'Repository changed'):
                direct_workspace.prepare_configuration(repository, params, settings)
        compile.assert_not_called()

    @unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript is not installed')
    def test_onescript_seeds_and_reuses_cf_without_downloading_complete_storage(self):
        q = '{' + protocol.CRS_NS + '}'
        folder = self.case.work / 'other-cache'
        encoded = context(self.case.objects)

        def reply(call):
            root = ET.Element(q + 'call_return')
            method = call.get('name')
            if method == 'DevDepot_depotInfo':
                ET.SubElement(ET.SubElement(ET.SubElement(root, q + 'info'), q + 'info'),
                              q + 'depotID', value=REPO)
            elif method == 'DevDepot_updateInfo':
                ET.SubElement(root, q + 'info')
                ET.SubElement(root, q + 'file').text = encoded
            else:
                ET.SubElement(root, q + 'verID', value=OLD)
            return 200, ET.tostring(root, encoding='utf-8')

        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_updateInfo')
        with protocol.repository_socket('http', dict.fromkeys(methods, reply)) as (url, calls):
            result = subprocess.run(
                [OSCRIPT, str(PROJECT/'tests/check-direct-cache.os'), url, str(folder), self.settings['seed_cf']],
                cwd=PROJECT, env=dict(os.environ, CRS_IO_PYTHON=sys.executable), capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0,
                         (result.stdout + result.stderr).decode('utf-8', errors='replace'))
        self.assertTrue((folder / 'current.json').is_file())
        self.assertEqual(sum(call.get('name') == 'DevDepot_updateInfo' for _, call, _ in calls), 3)
        self.assertEqual((folder / 'test-context.bin').read_bytes(), base64.b64decode(encoded))
