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

    def test_profile_overrides_runtime_for_all_platform_operations(self):
        from crs_tools.agent import cli
        path = self.root/'config.json'
        designer = self.root/'1cv8.exe'
        designer.touch()
        doc = dict(runtime=dict(platform_tool='ibcmd', designer=designer.name, ibcmd_fallback=self.tool.name,
                                ibcmd='ibcmd-rs.exe', cf_exporter=designer.name),
                   repositories=dict(main={}, extension=dict(platform_tool='designer')))
        main = config.platform_settings(doc, path, 'main')
        extension = config.platform_settings(doc, path, 'extension')
        for settings, expected in ((main, self.tool), (extension, designer)):
            self.assertEqual(Path(settings['cf_exporter']), expected)
            self.assertEqual(Path(platform_export.extension_tool(settings)), expected)
            self.assertEqual(Path(settings['ibcmd']).name, 'ibcmd-rs.exe')

        def run(request, settings):
            self.assertEqual(Path(platform_export.fallback_tool()), self.tool)
            with platform_export.component_scope(extension):
                self.assertEqual(Path(platform_export.fallback_tool()), designer)
                platform_export.converted('cf.import', 'unsupported_xml_property')
            self.assertEqual(Path(platform_export.fallback_tool()), self.tool)
            return {}

        with mock.patch.object(cli, '_configured_operation', run):
            self.assertEqual(cli.run_configured({}, main)['platform_conversions'][0]['tool'], 'designer')
        self.assertIsNone(platform_export.fallback_tool())

    def test_explicit_choice_never_takes_the_other_program_or_ibcmd_rs(self):
        for choice in ('unknown', None, 'ibcmd', 'designer'):
            doc = dict(runtime=dict(ibcmd='ibcmd-rs.exe', cf_exporter='ibcmd-rs.exe'),
                       repositories=dict(example=dict(platform_tool=choice)))
            with self.subTest(choice=choice), self.assertRaisesRegex(config.CLIError, 'platform_tool'):
                config.platform_settings(doc, self.root/'config.json', 'example')

    def test_workspace_sync_dispatch_uses_component_settings_in_cli_and_mcp_core(self):
        from crs_tools.agent import cli
        from crs_tools.workspace import sync

        def dispatch(request, settings):
            self.assertEqual(platform_export.fallback_tool(), settings['platform_executable'])
            platform_export.converted('cfe.export', 'opaque_export_refused')

        def simulate(env, params, resolve, invoke, error):
            for name in ('1cv8.exe', 'ibcmd.exe'):
                invoke({}, dict(platform_executable=self.root/name))
                self.assertIsNone(platform_export.fallback_tool())
            return {}

        with mock.patch.object(sync, 'run', side_effect=simulate), \
                mock.patch.object(cli, 'python_repository_backend', side_effect=dispatch):
            result = cli.run_configured(dict(action='workspace.sync',params={}), dict(limits={}))
        self.assertEqual([e['tool'] for e in result['platform_conversions']], ['designer','ibcmd'])

    def test_extension_commands_share_the_selected_tool_and_database(self):
        designer = self.root/'1cv8.exe'
        designer.touch()
        for tool in (self.tool, designer):
            with self.subTest(tool=tool), mock.patch.object(platform_export, '_run') as command:
                with platform_export.loaded(self.cf, self.root, tool, 30, extension='Sample') as session:
                    session.dump(self.xml, update=True)
                    session.objects(self.xml, ['Catalog.Sample'])
                    session.import_file(self.xml, self.xml/'Catalogs'/'Sample.xml')
                    session.save(self.root/'new.cfe')
                calls = [c.args for c in command.call_args_list]
                self.assertEqual([c[3] for c in calls], ['create', 'load', 'delta', 'selection', 'import', 'save'])
                self.assertEqual({c[1] for c in calls}, {tool})
                self.assertEqual(len({c[0] for c in calls}), 1)
                self.assertIn('--sync' if tool == self.tool else '-update', calls[2])
                for args in calls[1:]:
                    self.assertIn('--extension=Sample' if tool == self.tool else '-Extension', args)

    def test_ibcmd_applies_all_extensions_before_verification_in_disposable_database(self):
        with mock.patch.object(platform_export, '_run') as command:
            with platform_export.loaded(self.cf, self.root, self.tool, 30) as session:
                session.check_extensions([(self.cf,None,'A'), (self.cf,None,'B')])
            calls = [c.args for c in command.call_args_list]
            self.assertEqual([c[3] for c in calls], ['create','update-main','load','load','apply','apply'])
            for name, args in zip(('A','B'), calls[-2:]):
                self.assertIn('--extension='+name, args)
                self.assertIn('apply', args)
                self.assertNotIn('--force', args)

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
