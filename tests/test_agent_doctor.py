"""Read-only local diagnostics and network probes against isolated fake repositories."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_agent_mcp import AUTH, LATEST, ROOT, VERSION, crs_reply, repository_socket
from crs_tools.agent import cli as agent_cli
from crs_tools.onboarding import doctor


class DoctorTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.path = self.root/'crs.config.json'
        self.profile = dict(url='tcp://localhost:1542/sample',platform='8.5.1.1529',
                            username='private-user',password_env='CRS_DOCTOR_PASSWORD')
        self.doc = dict(schema=1,repositories=dict(lab=self.profile))

    def save(self):
        self.path.write_text(json.dumps(self.doc),encoding='utf-8')
        return self.path.read_bytes()

    def test_minimum_python(self):
        for version in ((3, 9, 5), (3, 10, 14), (3, 11, 0), (3, 13, 1)):
            with self.subTest(version=version), patch.object(sys, 'version_info', version):
                if version < (3, 11):
                    with self.assertRaisesRegex(SystemExit, r'Python 3\.11'):
                        doctor.tool_version.require_python()
                    result = doctor.diagnose(self.path, profiles=('lab',))
                    self.assertFalse(result['ok'])
                    self.assertFalse(result['connections_verified'])
                    check, = result['checks']
                    self.assertEqual((check['check'], check['status']), ('python', 'unsupported'))
                    self.assertIn('3.11', check['action'])
                else:
                    doctor.tool_version.require_python()

    def test_profile_platform_tool_is_checked_offline(self):
        self.doc['runtime'] = dict(designer='1cv8.exe', ibcmd_fallback='absent/ibcmd.exe')
        self.profile['platform_tool'] = 'designer'
        self.save()
        for status in ('unavailable', 'ok'):
            if status == 'ok':
                (self.root/'1cv8.exe').touch()
            report = doctor.diagnose(self.path, mode='workspace', offline=True)
            self.assertNotIn('ibcmd_fallback', {c['check'] for c in report['checks']})
            self.assertEqual([(c['profile'], c['status']) for c in report['checks']
                              if c['check']=='platform_tool'], [('lab', status)])

    def test_platform_exporter_is_diagnosed_independently_of_ibcmd_rs(self):
        self.doc['runtime'] = {'cf_exporter':'ibcmd.exe'}
        self.save()
        for expected in ('unavailable', 'ok'):
            if expected == 'ok':
                (self.root/'ibcmd.exe').touch()
            result = doctor.diagnose(self.path, mode='workspace', offline=True)
            checks = {row['check']:row for row in result['checks']}
            self.assertEqual(checks['cf_exporter']['status'], expected)
            self.assertIn('ibcmd', checks)

    def run_cli(self, *args, expected=0, **env):
        result = subprocess.run([sys.executable,'-B',str(ROOT/'tools/crs.py'),'doctor',*args],
            cwd=self.root,env=dict(os.environ,**env),capture_output=True,timeout=40)
        self.assertEqual(result.returncode,expected,result.stderr)
        self.assertFalse(result.stderr)
        return result.stdout.decode('utf-8')

    def test_task_git_requirement_is_scoped_to_workspace(self):
        from crs_tools.workspace.tasks import worktree as agent_worktree
        from crs_tools.workspace import git_repository
        self.save()
        self.assertTrue(git_repository.supports_task_creation('2.46.0'))
        with patch.object(doctor, 'git_version', return_value='2.45.3'):
            for mode, expected in [('native', 'ok'), ('workspace', 'unsupported')]:
                result = doctor.diagnose(self.path, mode=mode, offline=True)
                git = next(row for row in result['checks'] if row['check'] == 'git')
                self.assertEqual(git['status'], expected)
        with patch.object(git_repository, 'git_version', return_value='2.45.3'), self.assertRaisesRegex(agent_worktree.WorktreeError,'Git 2.46'):
            agent_worktree.create({}, dict(task='probe', paths=['src/cf/Configuration.xml']))

    def test_clean_start_without_git_compiler_or_config(self):
        raw = self.run_cli('--offline','--json',expected=1,PATH=str(self.root))
        result = json.loads(raw)
        statuses = {c['check']:c['status'] for c in result['checks']}
        self.assertEqual(statuses['config'],'not_configured')
        self.assertEqual(statuses['git'],'unavailable')
        self.assertEqual(statuses['ibcmd'],'unavailable')
        self.assertFalse(result['ok'] or result['connections_verified'])
        self.assertIn('Файл настроек отсутствует', self.run_cli('--offline',expected=1,PYTHONUTF8='1'))
        self.assertFalse(list(self.root.iterdir()))

    def test_only_selected_connection_is_checked_without_mutating_config(self):
        replies = {AUTH:(200,crs_reply('<crs:ok value="true"/>')),
                   LATEST:(200,crs_reply(f'<crs:verID value="{VERSION}"/>'))}
        for scheme in ('tcp','http'):
            with self.subTest(scheme=scheme), repository_socket(scheme,replies) as (url,seen):
                self.doc['repositories']['other'] = dict(self.profile,password_env='NOT_SET')
                self.profile['url'] = url
                before = self.save()
                raw = self.run_cli('--profile','lab','--profile','lab','--json',
                                   CRS_DOCTOR_PASSWORD='private-value',PATH=str(self.root))
                self.assertEqual(self.path.read_bytes(),before)
                self.assertEqual(list(self.root.iterdir()),[self.path])
                result = json.loads(raw)
                self.assertTrue(result['ok'] and result['connections_verified'])
                self.assertEqual([call.get('name') for _,call,_ in seen],[AUTH,LATEST])
                for value in (url,'private-user','private-value','NOT_SET'):
                    self.assertNotIn(value,raw)

    def test_offline_profile_validation_and_space_never_connect(self):
        self.save()
        with patch.object(agent_cli,'run_configured',side_effect=AssertionError('unexpected RPC')), \
                patch.dict(os.environ,CRS_DOCTOR_PASSWORD=''):
            result = doctor.diagnose(self.path,offline=True)
            self.assertTrue(result['ok'])
            self.assertFalse(result['connections_verified'])
            self.assertEqual(result['checks'][-1]['status'],'skipped')
            self.assertFalse(doctor.diagnose(self.path,offline=True,minimum_free=10**22)['ok'])
            self.assertFalse(doctor.diagnose(self.path,offline=True,mode='workspace')['ok'])

    def test_report_distinguishes_invalid_profile_secret_and_transport(self):
        with patch.object(agent_cli,'run_configured',side_effect=agent_cli.CLIError('timeout','private-error')) as run, \
                patch.dict(os.environ,CRS_DOCTOR_PASSWORD='private-value'):
            self.doc['repositories'].update(invalid=dict(self.profile,password='private-value'),
                                            missing=dict(self.profile,password_env='CRS_UNSET_DOCTOR_TEST'))
            self.save()
            result = doctor.diagnose(self.path)
            self.assertEqual(run.call_count,1)
            statuses = {c['profile']:c['status'] for c in result['checks'] if c['check']=='connection'}
            self.assertEqual(statuses,dict(invalid='invalid',missing='missing_secret',lab='timeout'))
            self.assertFalse(result['ok'])
            self.assertNotIn('private-',json.dumps(result))
            self.path.write_bytes(b'{"private-syntax-error"')
            self.assertNotIn('private-',json.dumps(doctor.diagnose(self.path)))

    def test_workspace_checks_shared_cache_and_distinct_locations_without_writing(self):
        self.doc.update(environments={}, repositories={},runtime=dict(ibcmd='tools/compiler.exe'))
        shared = self.root/'private-disk'
        shared.mkdir()
        for name in ('dev','test'):
            self.doc['repositories'][name] = dict(self.profile,sync_environment=name,
                cache_directory=name+'/cache',shared_native_directory='private-disk/native')
            self.doc['environments'][name] = dict(git_directory='xml.git',configuration=name,
                source_directory=name+'/src',extensions={})
        original = self.save()
        def usage(directory):
            return type('Usage', (), {'free': 9 if directory==shared else 20})
        with patch.dict(os.environ,CRS_DOCTOR_PASSWORD=''),patch.object(doctor,'git_version',return_value='2.55'), \
                patch('crs_tools.compiler.ibcmd_runtime.require',return_value='0.0.15-alpha'),patch.object(doctor.shutil,'disk_usage',side_effect=usage) as read:
            self.assertTrue(doctor.diagnose(self.path,offline=True,minimum_free=10)['ok'])
            report = doctor.diagnose(self.path,offline=True,mode='workspace',minimum_free=10)
        self.assertFalse(report['ok'])
        failed = [c for c in report['checks'] if c['status']=='insufficient']
        self.assertEqual([(c['environment'],c['location'],c['free_bytes']) for c in failed],
                         [(n,'shared_native_directory',9) for n in ('dev','test')])
        self.assertEqual(sum(call.args==(shared,) for call in read.call_args_list),1)
        self.assertIn('disk test shared_native_directory',' '.join(doctor.report_text(report)))
        self.assertNotIn('private-disk',json.dumps(report))
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(set(self.root.iterdir()),{self.path,shared})
        self.assertFalse(list(shared.iterdir()))

    def test_component_selection_matches_bootstrap_and_deduplicates_connections(self):
        self.doc.update(environments={}, repositories={},runtime=dict(ibcmd='compiler', designer=__file__))
        for name in ('dev','test','release'):
            self.doc['repositories'][name] = dict(self.profile,sync_environment=name,
                url='tcp://localhost:1542/'+name,cache_directory=name+'/cache')
            self.doc['environments'][name] = dict(git_directory='xml.git',configuration=name,
                source_directory=name+'/src',extensions=dict(Extra='shared'))
        self.doc['repositories']['shared'] = self.profile
        self.doc['repositories']['release']['password_env'] = 'MISSING_OTHER_CREDENTIAL'
        selection = self.root/'selection.json'
        selection.write_text(json.dumps(dict(dev=['Extra'], test=['Extra'])))
        original = self.save()
        with patch.dict(os.environ,CRS_DOCTOR_PASSWORD=''), patch.object(doctor,'git_version',return_value='2.55'), \
                patch('crs_tools.compiler.ibcmd_runtime.require',return_value='0.0.15-alpha'), patch.object(agent_cli,'run_configured') as run:
            def check(**kw):
                return doctor.diagnose(self.path,mode='workspace',components=selection,**kw)
            report = check()
            self.assertTrue(report['ok'] and report['connections_verified'], report)
            self.assertEqual([call.args[0]['profile'] for call in run.call_args_list],['dev','shared','test'])
            self.assertEqual([c['environment'] for c in report['checks'] if c['check']=='workspace'],['dev','test'])
            run.reset_mock()
            self.assertTrue(check(offline=True)['ok'])
            self.assertFalse(check(profiles=['release'])['ok'])
            self.doc['environments']['test']['source_directory']='dev/src'
            self.save()
            self.assertFalse(check()['ok'])
            self.path.write_bytes(original)
            for raw in ('{}','{"dev":["Extra"],"test":[]}', '{"dev":[],"dev":["Extra"]}', 'broken'):
                selection.write_text(raw)
                report=check()
                self.assertFalse(report['ok'] or report['connections_verified'])
                self.assertEqual(report['checks'][-1]['check'],'components')
            run.assert_not_called()
        self.assertEqual(set(self.root.iterdir()),{self.path,selection})
        self.assertEqual(self.path.read_bytes(),original)

    def test_workspace_disk_blocked_by_file_is_reported(self):
        self.profile.update(sync_environment='dev',cache_directory='private-disk/cache')
        self.doc.update(environments=dict(dev=dict(git_directory='xml.git',configuration='lab',extensions={})))
        self.save()
        (self.root/'private-disk').write_bytes(b'data')
        result = doctor.diagnose(self.path,offline=True,mode='workspace')
        self.assertFalse(result['ok'])
        self.assertIn(('cache_directory','unavailable'),[(c.get('location'),c['status']) for c in result['checks']])
        self.assertNotIn('private-disk',json.dumps(result))

    def test_workspace_uses_common_configuration_and_optional_rlm(self):
        self.profile.update(sync_environment='dev',cache_directory='dev/cache')
        self.doc.update(environments=dict(dev=dict(git_directory='xml.git',configuration='lab',extensions={})),
                        runtime=dict(ibcmd='tools/compiler.exe'))
        self.save()
        with patch.dict(os.environ,CRS_DOCTOR_PASSWORD=''),patch.object(doctor,'git_version',return_value='2.55'), \
                patch('crs_tools.compiler.ibcmd_runtime.require',return_value='0.0.15-alpha') as compiler:
            result = doctor.diagnose(self.path,offline=True,mode='workspace')
            compiler.assert_called_with(str((self.root/'tools/compiler.exe').resolve()))
            self.assertTrue(result['ok'])
            self.assertEqual(result['checks'][-1]['status'],'ok')
            self.doc['environments']['dev']['extensions']['Extra'] = 'absent'
            self.save()
            self.assertFalse(doctor.diagnose(self.path,offline=True,mode='workspace')['ok'])
            self.assertEqual(list(self.root.iterdir()),[self.path])
            self.doc['repositories']['absent'] = dict(self.profile,url='tcp://localhost:1542/extra')
            self.doc['repositories']['absent'].pop('sync_environment')
            self.save()
            self.assertFalse(doctor.diagnose(self.path,offline=True,mode='workspace')['ok'])
            self.doc['runtime']['designer'] = __file__
            self.save()
            self.assertTrue(doctor.diagnose(self.path,offline=True,mode='workspace')['ok'])
