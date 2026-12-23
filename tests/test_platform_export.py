"""Platform export has no repository parameters and uses a disposable file infobase."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from crs_tools.agent import config
from crs_tools.compiler import platform_export
from crs_tools.workspace import repository_baseline


class PlatformExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cf = self.root / 'test file.cf'
        self.cf.write_bytes(b'cf')
        self.xml = self.root / 'новые файлы'
        self.tool = self.root / 'ibcmd.exe'
        self.tool.touch()

    def export(self, tool):
        platform_export.export(self.cf, self.xml, tool, 123)

    def complete(self, args, **kwargs):
        if 'export' in args or '/DumpConfigToFiles' in args:
            for name in ('Configuration.xml', 'ConfigDumpInfo.xml'):
                (self.xml / name).touch()
        return subprocess.CompletedProcess(args, 0)

    def test_platform_ibcmd_is_separate_from_compiler_and_uses_the_same_private_database(self):
        runtime = config.runtime_paths({'runtime':dict(ibcmd='ibcmd-rs.exe', cf_exporter='ibcmd.exe')},
                                       self.root/'config.json')
        self.assertNotEqual(runtime['ibcmd'], runtime['cf_exporter'])
        with mock.patch.object(subprocess, 'run', side_effect=self.complete) as run:
            self.export(runtime['cf_exporter'])
        create, dump = run.call_args_list
        tmp = create.kwargs['cwd']
        self.assertEqual(tmp.parent, self.root)
        self.assertFalse(tmp.exists())
        options = ['--data='+str(tmp/'data'), '--db-path='+str(tmp/'db')]
        self.assertEqual(create.args[0], [self.tool,'infobase','create',*options,'--load='+str(self.cf)])
        self.assertEqual(dump.args[0], [self.tool,'infobase','config','export',*options,str(self.xml)])
        self.assertEqual(dump.kwargs['timeout'],123)
        self.assertEqual(dump.kwargs['cwd'],tmp)
        self.assertEqual(self.cf.read_bytes(),b'cf')

    def test_designer_fallback_uses_new_database_only(self):
        designer = self.root / '1cv8.exe'
        designer.touch()
        with mock.patch.object(subprocess,'run',side_effect=self.complete) as run:
            self.export(designer)
        create, load, dump = run.call_args_list
        self.assertEqual(create.args[0][1],'CREATEINFOBASE')
        self.assertIn('/LoadCfg',load.args[0])
        self.assertEqual(load.args[0][1:4],dump.args[0][1:4])
        self.assertIn('/DumpConfigToFiles',dump.args[0])
        self.assertNotIn('-Extension',dump.args[0])
        self.assertFalse(create.kwargs['cwd'].exists())

    def test_failure_removes_database_and_never_uses_an_existing_export(self):
        with mock.patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],1)) as run:
            with self.assertRaisesRegex(platform_export.PlatformExportError,'create'):
                self.export(self.tool)
            self.assertFalse(run.call_args.kwargs['cwd'].exists())
            with self.assertRaises(FileExistsError):
                self.export(self.tool)
            self.assertEqual(run.call_count,1)

    def test_success_without_dump_info_is_not_a_complete_export(self):
        with mock.patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],0)):
            with self.assertRaisesRegex(platform_export.PlatformExportError,'missing'):
                self.export(self.tool)

    def test_timeout_removes_temporary_database_and_redacts_process_arguments(self):
        with mock.patch.object(subprocess,'run',side_effect=subprocess.TimeoutExpired('private',1)) as run:
            with self.assertRaisesRegex(platform_export.PlatformExportError,'timeout at create') as error:
                self.export(self.tool)
            self.assertNotIn('private',str(error.exception))
            self.assertFalse(run.call_args.kwargs['cwd'].exists())

    def test_invalid_exporter_rejected_before_refresh(self):
        repo = mock.Mock()
        repo.session.platform = '8.3.25.1445'
        settings = dict(cache_directory=str(self.root/'cache'), environment_sync={'environment':'test'},
                        cf_exporter=str(self.root/'ibcmd-rs.exe'))
        with mock.patch.object(repository_baseline.shared_native,'refresh_workspace') as refresh:
            with self.assertRaisesRegex(repository_baseline.WorkspaceCompilerError,'cf_exporter'):
                repository_baseline.initialize_workspace(repo,{},settings)
            refresh.assert_not_called()
