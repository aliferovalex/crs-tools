"""Keep the architecture map current and low-level readers independent."""
from graphlib import TopologicalSorter
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('module_map_builder', ROOT / 'tools' / 'build_module_map.py')
mapping = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mapping)


class ModuleMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = mapping.extract()

    def test_generated_map_matches_current_sources(self):
        current = self.current
        saved = json.loads((ROOT / 'docs' / 'module-map.json').read_text(encoding='utf-8'))
        self.assertEqual(saved, current)
        self.assertEqual((ROOT / 'docs' / 'module-map.md').read_text(encoding='utf-8'),
                         mapping.markdown(current))

    def test_sync_and_all_source_modules_are_in_the_map(self):
        data = self.current
        inventory = {row['path'] for row in data['modules'].values() if row['language'] == 'Python'}
        expected = {p.relative_to(ROOT).as_posix() for p in (ROOT / 'src').rglob('*.py')}
        self.assertEqual(inventory, expected | {'tools/crs.py', 'tools/crs_mcp.py', 'tools/crs_onescript.py'})
        edges = {(row['caller'], row['callee']) for row in data['calls']}
        self.assertIn(('python:crs_tools.agent.cli', 'python:crs_tools.workspace.sync'), edges)
        self.assertIn(('python:crs_tools.workspace.sync', 'python:crs_tools.workspace.environment_snapshot'), edges)
        for stage in ('crs_tools.workspace.environment_sources', 'crs_tools.cache.cf_retention', 'crs_tools.workspace.xml_retention', 'crs_tools.workspace.rlm_workspace'):
            self.assertIn(('python:crs_tools.workspace.sync', 'python:' + stage), edges)
        self.assertIn(('python:crs_tools.workspace.environment_export', 'python:crs_tools.build.extension_refresh'), edges)
        self.assertIn(('python:crs_tools.workspace.environment_export', 'python:crs_tools.workspace.repository_baseline'), edges)
        self.assertIn(('python:crs_tools.agent.commit_execution', 'python:crs_tools.cache.repository_cache'), edges)
        self.assertIn(('python:crs_tools.cache.repository_cache', 'python:crs_tools.formats.cf_records'), edges)
        imports = {(row['caller'], row['callee']) for row in data['imports']}
        proof = 'python:crs_tools.exports.row_contents'
        resolver = 'python:crs_tools.exports.historical_types'
        controls = 'python:crs_tools.exports.historical_controls'
        self.assertIn((proof, controls), imports)
        self.assertNotIn((controls, proof), imports)
        self.assertNotIn((controls, 'python:crs_tools.workspace.complete_history'), imports)
        fields = 'python:crs_tools.exports.historical_attributes'
        documents = 'python:crs_tools.exports.object_rows'
        self.assertIn((documents, fields), imports)
        self.assertNotIn((fields, documents), imports)
        self.assertNotIn((fields, 'python:crs_tools.workspace.structural_history'), imports)
        items = 'python:crs_tools.exports.historical_predefined'
        self.assertIn(('python:crs_tools.workspace.historical_rows', items), imports)
        self.assertIn((items, resolver), imports)
        self.assertNotIn((resolver, items), imports)
        self.assertNotIn((items, 'python:crs_tools.workspace.historical_rows'), imports)
        for caller in ('python:crs_tools.exports.partial_delta_export','python:crs_tools.workspace.historical_schema'):
            self.assertIn((caller,resolver), imports)
            self.assertNotIn((resolver,caller), imports)
        for provider in ('native_features','native_tabular','compiled_graph'):
            dependency = 'python:crs_tools.metadata.'+provider
            self.assertIn((resolver,dependency),imports)
            self.assertNotIn((dependency,resolver),imports)
        audit = 'python:crs_tools.build.row_audit'
        for caller in ('python:crs_tools.build.direct_xml','python:crs_tools.workspace.historical_schema'):
            self.assertIn((caller, audit), imports)
            self.assertNotIn((audit, caller), imports)
        self.assertIn(('python:crs_tools.exports.partial_rows', proof), imports)
        self.assertNotIn((proof, 'python:crs_tools.workspace.complete_history'), imports)
        self.assertIn(('python:crs_tools.workspace.repository_baseline', 'python:crs_tools.workspace.initial_export'), imports)
        for client, provider in [('sync', 'publication_recovery'), ('rlm_workspace', 'rlm_recovery'),
                                 ('layers', 'rlm_recovery')]:
            prefix = 'python:crs_tools.workspace.'
            self.assertIn((prefix + client, prefix + provider), imports)
            self.assertNotIn((prefix + provider, prefix + client), imports)
        seal = 'python:crs_tools.exports.export_seal'
        retention = 'python:crs_tools.workspace.maintenance.checkpoint_retention'
        self.assertIn(('python:crs_tools.workspace.sync', retention), imports)
        self.assertIn((retention, 'python:crs_tools.cache.shared_native'), imports)
        self.assertNotIn((retention, 'python:crs_tools.workspace.sync'), imports)
        self.assertNotIn(('python:crs_tools.workspace.environment_resume', retention), imports)
        exports = 'python:crs_tools.exports.export_checkpoint'
        self.assertIn(('python:crs_tools.workspace.initial_export', seal), imports)
        self.assertIn((exports, seal), imports)
        self.assertIn(('python:crs_tools.exports.partial_rows', exports), imports)
        self.assertNotIn((exports, 'python:crs_tools.workspace.sync'), imports)
        self.assertIn(('python:crs_tools.compiler.platform_export', 'python:crs_tools.runtime.operation_lock'), imports)
        self.assertNotIn(('python:crs_tools.workspace.initial_export', 'python:crs_tools.workspace.sync'), imports)
        self.assertNotIn(('python:crs_tools.runtime.operation_lock', 'python:crs_tools.workspace.sync_report'), imports)
        projection = 'python:crs_tools.workspace.extension_xml_delta'
        history = 'python:crs_tools.workspace.revision_delta'
        self.assertIn(('python:crs_tools.workspace.environment_export', history), imports)
        self.assertIn((history, 'python:crs_tools.build.extension_refresh'), imports)
        self.assertNotIn((history, 'python:crs_tools.workspace.sync'), imports)
        self.assertNotIn((history, 'python:crs_tools.build.historical_cf'), imports)
        native = 'python:crs_tools.workspace.native_revision'
        checkpoint = 'python:crs_tools.workspace.native_checkpoint'
        for owner in ('environment_resume','native_revision'):
            consumer = 'python:crs_tools.workspace.' + owner
            self.assertIn((consumer, checkpoint), imports)
            self.assertNotIn((checkpoint, consumer), imports)
        self.assertNotIn((checkpoint, native), imports)
        self.assertNotIn(('python:crs_tools.cache.shared_native', checkpoint), imports)
        for consumer in (history, 'python:crs_tools.workspace.complete_history'):
            self.assertIn((consumer, native), imports)
            self.assertNotIn((native, consumer), imports)
        self.assertNotIn((native, 'python:crs_tools.workspace.sync'), imports)
        self.assertIn((native, 'python:crs_tools.formats.cf_records'), imports)
        self.assertNotIn(('python:crs_tools.formats.cf_records', native), imports)
        planner = 'python:crs_tools.workspace.structural_history'
        structure = 'python:crs_tools.exports.structural_delta'
        self.assertIn(('python:crs_tools.workspace.complete_history', planner), imports)
        for consumer in (planner,'python:crs_tools.workspace.partial_delta'):
            self.assertIn((consumer,structure), imports)
            self.assertNotIn((structure,consumer), imports)
        self.assertNotIn((planner, 'python:crs_tools.workspace.sync'), imports)
        self.assertNotIn((planner, 'python:crs_tools.workspace.complete_history'), imports)
        for exporter in ('python:crs_tools.exports.partial_delta_export', 'python:crs_tools.build.ibcmd_backend',
                         'python:crs_tools.exports.rename_dependencies'):
            self.assertIn((planner, exporter), imports)
            self.assertNotIn((exporter, planner), imports)
        direct = 'python:crs_tools.workspace.extension_sqlite_delta'
        self.assertIn(('python:crs_tools.workspace.environment_export', direct), imports)
        self.assertIn((direct, projection), imports)
        declarations = 'python:crs_tools.workspace.extension_declarations'
        self.assertIn((direct, declarations), imports)
        self.assertIn((projection, declarations), imports)
        self.assertNotIn((declarations, projection), imports)
        self.assertIn((direct, 'python:crs_tools.workspace.extension_module_delta'), imports)
        self.assertNotIn((declarations, direct), imports)
        self.assertIn((direct, 'python:crs_tools.cache.shared_extension'), imports)
        self.assertNotIn((projection, direct), imports)
        self.assertIn(('python:crs_tools.workspace.environment_export', projection), imports)
        self.assertIn((projection, 'python:crs_tools.exports.export_coverage'), imports)
        self.assertNotIn((projection, 'python:crs_tools.workspace.environment_export'), imports)
        self.assertNotIn(('python:crs_tools.workspace.complete_delta', projection), imports)
        inventory = 'python:crs_tools.exports.xml_inventory'
        for consumer in ('partial_baseline', 'complete_types'):
            self.assertIn(('python:crs_tools.exports.' + consumer, inventory), imports)
        self.assertFalse(any(caller == inventory and callee.startswith('python:crs_tools.workspace.')
                             for caller, callee in imports))
        types = 'python:crs_tools.exports.complete_types'
        for consumer in ('baseline_reader', 'baseline_publication', 'partial_delta'):
            self.assertIn(('python:crs_tools.workspace.' + consumer, types), imports)
        self.assertIn((types, 'python:crs_tools.exports.partial_baseline'), imports)
        self.assertIn((types, 'python:crs_tools.storage.workspace_index'), imports)
        self.assertFalse(any(caller == types and callee.startswith('python:crs_tools.workspace.')
                             for caller, callee in imports))
        rows = 'python:crs_tools.exports.object_rows'
        stream = 'python:crs_tools.workspace.history_git'
        self.assertIn(('python:crs_tools.workspace.sync', stream), imports)
        self.assertIn((stream, 'python:crs_tools.workspace.git_baseline'), imports)
        self.assertIn((stream, 'python:crs_tools.workspace.git_repository'), imports)
        self.assertFalse(any(caller == stream and callee.endswith(('.sync', '.environment_resume',
                                                                   '.complete_history')) for caller, callee in imports))
        history = 'python:crs_tools.workspace.complete_history'
        self.assertNotIn((history, 'python:crs_tools.cache.repository_cache'), imports)
        for consumer, supplier in ((native, 'cache.repository_cache'), (history, 'exports.partial_vendor_support')):
            provider = 'python:crs_tools.' + supplier
            self.assertIn((consumer, provider), imports)
            self.assertNotIn((provider, consumer), imports)
        registrations = 'python:crs_tools.workspace.complete_registrations'
        root_reader = 'python:crs_tools.metadata.native_configuration_reader'
        self.assertIn((registrations, root_reader), imports)
        self.assertNotIn((root_reader, registrations), imports)
        self.assertIn(('python:crs_tools.workspace.complete_delta', registrations), imports)
        self.assertNotIn((registrations, 'python:crs_tools.workspace.complete_delta'), imports)
        for consumer in ('complete_history', 'complete_delta', 'complete_registrations'):
            self.assertIn(('python:crs_tools.workspace.' + consumer, rows), imports)
        self.assertIn((rows, 'python:crs_tools.exports.partial_rows'), imports)
        dependencies = 'python:crs_tools.changes.partial_delta_inventory'
        for consumer in ('complete_delta', 'partial_delta'):
            self.assertIn(('python:crs_tools.workspace.' + consumer, dependencies), imports)
        inventory = 'python:crs_tools.exports.xml_inventory'
        for provider in (dependencies, 'python:crs_tools.exports.historical_types'):
            self.assertIn((rows, provider), imports)
            self.assertNotIn((provider, rows), imports)
        self.assertIn((dependencies, inventory), imports)
        self.assertNotIn((inventory, dependencies), imports)
        for consumer in (rows, 'python:crs_tools.exports.partial_delta_export'):
            self.assertIn((consumer, 'python:crs_tools.changes.partial_cf'), imports)
        self.assertFalse(any(caller == rows and callee.startswith('python:crs_tools.workspace.')
                             for caller, callee in imports))
        catalog = 'python:crs_tools.workspace.diagnostic_catalog'
        self.assertIn(('python:crs_tools.workspace.diagnostic_history', catalog), imports)
        self.assertFalse(any(caller == catalog for caller, _ in imports))
        groups = 'python:crs_tools.workspace.diagnostic_groups'
        self.assertIn(('python:crs_tools.workspace.diagnostic_history', groups), imports)
        self.assertNotIn((groups, 'python:crs_tools.workspace.diagnostic_history'), imports)
        for caller in ('crs_tools.workspace.environment_export', 'crs_tools.agent.commit_execution', 'crs_tools.workspace.repository_baseline', 'crs_tools.cache.repository_cache'):
            self.assertNotIn(('python:' + caller, 'python:crs_tools.agent.preparation'), imports)

    def test_new_and_ambiguous_modules_cannot_disappear_silently(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / 'src' / 'nested'
            nested.mkdir(parents=True)
            (nested / 'unknown_module.py').touch()
            with self.assertRaisesRegex(ValueError, 'Describe new module: unknown_module'):
                mapping.inventory(root)
            (root / 'src' / 'unknown_module.py').touch()
            with self.assertRaisesRegex(ValueError, 'Duplicate module python:unknown_module'):
                mapping.inventory(root)

    def test_packages_resolve_qualified_and_relative_imports_without_execution(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / 'src' / 'demo'
            sources = {
                'demo': ('__init__', 'from . import one as first\nfirst.run()'),
                'demo.one': ('one/__init__', 'from . import reader\nreader.read()'),
                'demo.two': ('two/__init__', ''),
                'demo.one.reader': ('one/reader', 'raise AssertionError()'),
                'demo.two.reader': ('two/reader', 'raise AssertionError()'),
                'demo.two.caller': ('two/caller', """
import demo.one.reader
import demo.two.reader as second
from ..one import reader as first
from .reader import lookup as find
from ..one.reader import Factory
demo.one.reader.read()
first.other()
second.read()
find()
Factory.build()
"""),
            }
            for path, code in sources.values():
                file = package / (path + '.py')
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(code, encoding='utf-8')
            (root / 'lib.config').write_text('<package-def/>')
            (root / 'tools').mkdir()
            for name in ('crs', 'crs_mcp', 'crs_onescript'):
                (root / 'tools' / (name + '.py')).touch()
            with patch.dict(mapping.PURPOSES, dict.fromkeys(sources, 'example')), patch.object(mapping, 'CONTRACTS', []):
                data = mapping.extract(root)
                self.assertEqual(data['modules']['python:demo']['path'], 'src/demo/__init__.py')
                calls = {(r['caller'], r['callee']):r['functions'] for r in data['calls']}
                self.assertEqual(calls['python:demo','python:demo.one'], ['run'])
                self.assertEqual(calls['python:demo.one','python:demo.one.reader'], ['read'])
                caller = 'python:demo.two.caller'
                self.assertEqual(calls[caller,'python:demo.one.reader'], ['Factory.build', 'other', 'read'])
                self.assertEqual(calls[caller,'python:demo.two.reader'], ['lookup', 'read'])
                self.assertEqual({e['callee'] for e in data['imports'] if e['caller']==caller},
                                 {'python:demo.one.reader', 'python:demo.two.reader'})
                (package / 'one.py').touch()
                with self.assertRaisesRegex(ValueError, 'Duplicate module python:demo.one'):
                    mapping.inventory(root)

    def test_all_python_imports_are_acyclic(self):
        graph = {key: set() for key in self.current['modules'] if key.startswith('python:')}
        for row in self.current['imports']:
            caller, callee = row['caller'], row['callee']
            if caller in graph and callee in graph:
                graph[caller].add(callee)
        self.assertIn('python:crs_tools.agent.objects', graph['python:crs_tools.agent.preparation'])
        self.assertIn('python:crs_tools.agent.history_entries', graph['python:crs_tools.agent.objects'])
        self.assertIn('python:crs_tools.build.configuration_commit', graph['python:crs_onescript'])
        incoming = 'python:crs_tools.exports.rename_dependencies'
        shared = 'python:crs_tools.changes.reference_name_projection'
        self.assertIn(shared, graph[incoming])
        self.assertNotIn(incoming, graph[shared])
        self.assertTrue(graph[incoming].isdisjoint({
            'python:crs_tools.workspace.complete_delta', 'python:crs_tools.workspace.partial_delta',
            'python:crs_tools.agent.preparation'}))
        TopologicalSorter(graph).prepare()

    def test_history_and_packet_helpers_load_without_dispatch_or_flat_imports(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.agent import history_entries, history_rename, history_subtree, history_values, objects, reports
assert 'crs_tools.agent.preparation' not in sys.modules
from crs_tools.agent import preparation, history_recreate
assert objects.publish_packet is preparation.publish_packet is reports.publish_packet
for module in (objects, preparation, history_rename, history_subtree, history_values, history_recreate):
    assert module.HistoricalRestoreError is history_entries.HistoricalRestoreError
assert not {'_crs_path', 'agent_preparation', 'agent_object', 'agent_reports', 'crs_tools.agent.contract',
            'crs_tools.agent.cli', 'crs_tools.agent.mcp', 'configuration_commit', 'repository_history', 'extension_refresh'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_configuration_commit_onescript_entry_point(self):
        result = self._run_onescript_entry_point('configuration_commit', {'mode': 'plan'})
        self.assertEqual(result, dict(ok=False, error="'context'"))

    def test_all_python_sources_and_metadata_resources_are_packaged(self):
        source = ROOT / 'src'
        package = source / 'crs_tools'
        self.assertFalse((source / 'Сериализация').exists())
        self.assertEqual([p for p in source.rglob('*.py') if not p.is_relative_to(package)], [])
        metadata = package / 'metadata'
        profile = metadata / 'configuration_profile_851.json'
        self.assertIn('8.5.1.1529', json.loads(profile.read_bytes())['provenance'])
        self.assertIn('ibcmd-rs', (metadata / 'IBCMD-LICENSE.txt').read_text(encoding='utf-8-sig'))
        entries = {k for k in self.current['modules'] if k.startswith('python:') and '.' not in k}
        self.assertEqual(entries, {'python:crs', 'python:crs_mcp', 'python:crs_onescript', 'python:crs_tools'})

    def test_packaged_handlers_load_with_only_the_source_root(self):
        code = """
import importlib, sys
from pathlib import Path
src = Path(sys.argv[1])
sys.path.insert(0, str(src))
before = list(sys.path)
for name in sys.argv[2:]:
    importlib.import_module(name)
from crs_tools.agent import cli, mcp
assert cli.ROOT == mcp.ROOT == src.parent
assert (cli.ROOT / 'tools' / 'crs.py').is_file()
assert (cli.ROOT / 'skills' / '1c-repository' / 'workspace.template.md').is_file()
assert sys.path == before
assert '_crs_path' not in sys.modules
"""
        names = [name.removeprefix('python:') for name in self.current['modules']
                 if name.startswith('python:crs_tools.')]
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src'), *names], check=True)

    def test_direct_onescript_entry_points_keep_their_protocols(self):
        self.assertEqual(self._run_onescript_entry_point('direct_package', dict(mode='invalid')),
                         dict(ok=False, error='Unknown direct package operation'))
        data = dict(mode='verify', snapshot=dict(captures=[]), user_id='fixture')
        self.assertEqual(self._run_onescript_entry_point('client_preparation', data),
                         dict(done=dict(result=None, error='', snapshot=data['snapshot'])))

    def test_shared_readers_do_not_depend_on_their_callers(self):
        imports = {(r['caller'], r['callee']) for r in self.current['imports']}
        for reader, caller in [('crs_tools.agent.reports','crs_tools.agent.cli'), ('crs_tools.workspace.environment','crs_tools.agent.config'),
                               ('crs_tools.workspace.maintenance.generation_retention','crs_tools.workspace.workspace_status'),
                               ('crs_tools.repository.external_data','crs_tools.changes.serialization_context'), ('crs_tools.storage.frozen_inputs','crs_tools.storage.partial_snapshot')]:
            self.assertNotIn(('python:'+reader, 'python:'+caller), imports)
        for reader in ('crs_tools.workspace.workspace_status', 'crs_tools.workspace.maintenance.generation_retention', 'crs_tools.workspace.tasks.task_changes'):
            self.assertIn(('python:'+reader, 'python:crs_tools.workspace.layers'), imports)
        for edge in imports:
            if edge[0].startswith('python:crs_tools'):
                self.assertTrue(edge[1].startswith('python:crs_tools.'), edge)

    def test_partial_xml_readers_and_retention_are_independent(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        coverage = 'python:crs_tools.exports.partial_baseline'
        scoped = 'python:crs_tools.exports.partial_delta_export'
        retention = 'python:crs_tools.workspace.xml_retention'
        for module in (coverage, scoped, retention):
            self.assertNotIn('python:' + module.rsplit('.', 1)[1], self.current['modules'])
            self.assertFalse([b for a, b in imports if a == module and not b.startswith('python:crs_tools.')])
        for caller in (scoped, retention, 'python:crs_tools.workspace.partial_workspace'):
            self.assertIn((caller, coverage), imports)
        self.assertIn(('python:crs_tools.workspace.partial_delta', scoped), imports)
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.exports import partial_baseline, partial_delta_export
assert 'crs_tools.cache.repository_cache' not in sys.modules
from crs_tools.workspace import xml_retention
from crs_tools.cache import repository_cache
from crs_tools.repository import cf_versions
from crs_tools.storage import frozen_inputs
assert repository_cache.validate_inventory is cf_versions.validate_inventory
assert repository_cache.cf_stamp is frozen_inputs.file_stamp
assert xml_retention.partial is partial_delta_export.partial is partial_baseline
assert not {'_crs_path', 'partial_baseline', 'partial_delta_export', 'xml_retention', 'partial_workspace', 'crs_tools.workspace.partial_workspace',
            'repository_baseline', 'crs_tools.workspace.repository_baseline', 'configuration_export', 'crs_tools.exports.configuration_export', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'partial_incoming'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_native_cache_without_xml_preparation(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.cache.'
        self.assertIn(('python:crs_onescript', prefix+'repository_cache'), imports)
        self.assertIn((prefix+'shared_extension', prefix+'shared_native'), imports)
        self.assertIn((prefix+'shared_extension', prefix+'extension_dependencies'), imports)
        self.assertNotIn((prefix+'extension_dependencies', prefix+'shared_extension'), imports)
        self.assertFalse(any(caller == prefix+'extension_dependencies' and
                             target.startswith(('python:crs_tools.build.', 'python:crs_tools.exports.'))
                             for caller,target in imports))
        self.assertIn(('python:crs_tools.build.extension_refresh', prefix+'shared_extension'), imports)
        self.assertIn(('python:crs_tools.build.extension_refresh',
                       'python:crs_tools.metadata.native_object_reader'), imports)
        self.assertNotIn((prefix+'shared_extension', 'python:crs_tools.build.extension_refresh'), imports)
        for consumer in ('shared_native', 'cf_retention'):
            self.assertIn((prefix+consumer, prefix+'baseline_state'), imports)
        for caller, callee in imports:
            self.assertNotIn(callee, {'python:repository_cache', 'python:shared_native', 'python:cf_retention'})
            if caller.startswith(prefix):
                self.assertTrue(callee.startswith('python:crs_tools.'), (caller, callee))
                self.assertFalse(callee.startswith(('python:crs_tools.workspace.', 'python:crs_tools.compiler.')))
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.cache import baseline_state, cf_retention, repository_cache, shared_extension, shared_native
assert 'crs_tools.build.extension_refresh' not in sys.modules
assert sys.path == before
service = repository_cache.initial_service('a'*32, {}, '8.5.1.1529')
assert set(service) == {'root', 'version', 'versions'}
assert not {'_crs_path', 'repository_cache', 'shared_native', 'cf_retention', 'repository_baseline', 'crs_tools.workspace.repository_baseline',
            'partial_baseline', 'partial_workspace', 'crs_tools.workspace.partial_workspace', 'crs_tools.exports.partial_baseline', 'configuration_export', 'crs_tools.exports.configuration_export', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'crs_tools.agent.cli'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_completion_cannot_call_the_dispatcher_or_publish_the_environment(self):
        imports = {row['callee'] for row in self.current['imports']
                   if row['caller'] == 'python:crs_tools.workspace.baseline_completion'}
        self.assertIn('python:crs_tools.workspace.baseline_publication', imports)
        self.assertFalse(any(name.startswith('python:crs_tools.agent.') for name in imports))
        self.assertFalse(imports & {'python:crs_tools.workspace.repository_baseline',
                                    'python:crs_tools.workspace.sync'})

    def test_platform_fallback_does_not_depend_on_command_or_workspace_handlers(self):
        helpers = {'python:crs_tools.' + name for name in
                   ('compiler.platform_export', 'exports.platform_extension', 'exports.platform_fallback')}
        for row in self.current['imports']:
            if row['caller'] in helpers:
                self.assertFalse(row['callee'].startswith(('python:crs_tools.agent.', 'python:crs_tools.workspace.')), row)

    def test_scoped_exports_do_not_load_the_driver_or_preparation(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.exports.'
        for old in ('external_form_export', 'scoped_cf_export'):
            self.assertNotIn('python:' + old, self.current['modules'])
        for caller in ('python:crs_tools.build.extension_preparation', prefix+'scoped_cf_export'):
            self.assertIn((caller, prefix+'extension_export'), imports)
        self.assertIn((prefix+'extension_export', prefix+'external_form_export'), imports)
        for caller in (prefix+'external_form_export', 'python:crs_tools.changes.partial_structure', 'python:crs_tools.exports.object_xml_changes'):
            self.assertIn((caller, 'python:crs_tools.changes.native_owner_paths'), imports)
        for module in ('extension_export', 'external_form_export', 'scoped_cf_export'):
            self.assertFalse([b for a, b in imports if a == prefix+module and not b.startswith('python:crs_tools.')])
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.exports import scoped_cf_export, external_form_export, extension_export
from crs_tools.compiler.compiler_report import CompilationRejected
assert extension_export.CompilationRejected is external_form_export.CompilationRejected is CompilationRejected
assert not {'_crs_path', 'external_form_export', 'scoped_cf_export', 'partial_structure', 'crs_tools.changes.partial_structure',
            'extension_preparation', 'crs_tools.build.extension_preparation', 'extension_scoped_records', 'crs_tools.build.extension_scoped_records', 'object_xml_changes', 'crs_tools.exports.object_xml_changes',
            'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'crs_tools.agent.cli', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_bootstrap_and_resource_modules_are_independent(self):
        prefix = 'python:crs_tools.changes.'
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        self.assertIn((prefix+'object_resources', prefix+'bootstrap_context'), imports)
        self.assertIn((prefix+'root_registration_edits', prefix+'native_owner_paths'), imports)
        self.assertNotIn((prefix+'bootstrap_context', prefix+'object_resources'), imports)
        self.assertNotIn((prefix+'object_resources', prefix+'object_bootstrap'), imports)
        self.assertNotIn((prefix+'root_append', prefix+'object_bootstrap'), imports)
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import bootstrap_context, root_append, root_registration_edits
from crs_tools.changes import object_resources, opaque_templates
assert 'crs_tools.changes.object_bootstrap' not in sys.modules
from crs_tools.changes import object_bootstrap
assert issubclass(bootstrap_context.AddressedSelection, bootstrap_context.Selection)
assert not {'_crs_path', 'object_lifecycle', 'crs_tools.build.object_lifecycle', 'partial_resource_files', 'crs_tools.changes.partial_resource_files', 'partial_compilation', 'crs_tools.build.partial_compilation',
            'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'crs_tools.agent.cli'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_addressed_resources_and_lifecycle_do_not_load_dispatcher(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.build import addressed_content, addressed_modules, addressed_selection
from crs_tools.build import addressed_exchange_content, addressed_extension_resources, addressed_root_resources
assert 'crs_tools.build.object_lifecycle' not in sys.modules
from crs_tools.build import object_lifecycle
assert 'crs_tools.build.object_commit' not in sys.modules
from crs_tools.build import object_commit
assert object_commit.object_lifecycle is object_lifecycle
assert object_commit.addressed_content is object_lifecycle.addressed_content is addressed_content
assert addressed_modules.addressed_selection is addressed_root_resources.addressed_selection is addressed_selection
assert not {'_crs_path', 'object_commit', 'object_lifecycle', 'extension_preparation',
            'extension_scoped_records', 'agent_object', 'agent_preparation',
            'crs_tools.agent.objects', 'crs_tools.agent.preparation'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_partial_artifact_and_structural_binding_are_independent(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.build import partial_artifact
assert 'crs_tools.build.partial_structure_preparation' not in sys.modules
from crs_tools.build import partial_structure_preparation
assert 'crs_tools.build.partial_preparation' not in sys.modules
from crs_tools.build import partial_preparation
assert partial_preparation.partial_artifact is partial_structure_preparation.partial_artifact is partial_artifact
assert not {'partial_preparation', 'partial_structure_preparation', 'repository_baseline', 'crs_tools.workspace.repository_baseline', '_crs_path'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_compilers_share_record_operations_without_loading_baseline_handlers(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.workspace import baseline_reader
from crs_tools.build import partial_records
assert not {'crs_tools.build.ibcmd_backend', 'crs_tools.build.partial_compilation',
            'crs_tools.build.partial_structure_compilation'} & sys.modules.keys()
from crs_tools.build import ibcmd_backend, partial_structure_compilation
assert 'crs_tools.build.partial_compilation' not in sys.modules
from crs_tools.build import partial_compilation
assert partial_compilation.baseline is baseline_reader
assert partial_compilation.partial_records is partial_structure_compilation.compilation is ibcmd_backend.partial_records is partial_records
assert partial_compilation.ibcmd_backend is partial_structure_compilation.ibcmd_backend is ibcmd_backend
assert not {'repository_baseline', 'crs_tools.workspace.repository_baseline', 'partial_receipts', 'crs_tools.workspace.partial_receipts', 'partial_preparation', 'crs_tools.build.partial_preparation', '_crs_path',
            'partial_compilation', 'partial_structure_compilation', 'ibcmd_backend'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_driver_and_object_exports_do_not_depend_on_preparation(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        driver = 'python:crs_tools.ibcmd'
        view = 'python:crs_tools.exports.object_xml_changes'
        self.assertIn(('python:crs_onescript', view), imports)
        self.assertIn(('python:crs_tools.build.ibcmd_backend', driver), imports)
        self.assertIn((view, driver), imports)
        self.assertIn(('python:crs_tools.changes.object_resources', driver), imports)
        for consumer in ('crs_tools.changes.object_resources', 'crs_tools.changes.root_registration_edits',
                         'crs_tools.changes.partial_form_files', 'crs_tools.changes.opaque_templates'):
            self.assertNotIn(('python:' + consumer, 'python:crs_tools.build.ibcmd_backend'), imports)
        for caller, callee in imports:
            self.assertNotEqual(callee, 'python:object_xml_changes')
            if caller in (driver, view):
                self.assertTrue(callee.startswith('python:crs_tools.'), (caller, callee))
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.ibcmd import Driver
from crs_tools.exports import object_xml_changes
assert not {'_crs_path', 'object_xml_changes', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'partial_compilation', 'crs_tools.build.partial_compilation',
            'bootstrap_context', 'crs_tools.changes.bootstrap_context', 'crs_tools.agent.cli', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_object_xml_onescript_entry_point(self):
        result = self._run_onescript_entry_point('object_xml_changes', dict(mode='context'))
        self.assertEqual(result, dict(ok=False, error="'object_id'"))

    def test_complete_export_and_root_assets_are_independent(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        plan = 'python:crs_tools.exports.configuration_export'
        assets = 'python:crs_tools.exports.root_asset_export'
        self.assertIn(('python:crs_onescript', plan), imports)
        self.assertIn(('python:crs_tools.ibcmd', assets), imports)
        self.assertIn((assets, 'python:crs_tools.changes.bootstrap_ancestors'), imports)
        self.assertIn((plan, 'python:crs_tools.cache.baseline_state'), imports)
        self.assertNotIn('python:root_asset_export', self.current['modules'])
        for caller, callee in imports:
            self.assertNotIn(callee, {'python:root_asset_export', 'python:configuration_export'})
            if caller in (plan, assets):
                self.assertTrue(callee.startswith('python:crs_tools.'), (caller, callee))
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.exports import configuration_export, export_snapshot, root_asset_export
from crs_tools.repository import cf_versions
assert configuration_export.source_versions is cf_versions.source_versions
assert export_snapshot.expected_versions is cf_versions.expected_versions
assert not {'_crs_path', 'configuration_export', 'object_resources', 'crs_tools.changes.object_resources', 'repository_baseline', 'crs_tools.workspace.repository_baseline',
            'bootstrap_context', 'crs_tools.changes.bootstrap_context', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'root_asset_export', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def _run_onescript_entry_point(self, operation, payload):
        script = ROOT / 'tools' / 'crs_onescript.py'
        with TemporaryDirectory() as folder:
            request = Path(folder) / 'запрос клиента.json'
            response = Path(folder) / 'ответ клиента.json'
            request.write_text(json.dumps(payload), encoding='utf-8-sig')
            done = subprocess.run([sys.executable, '-I', '-B', str(script), operation,
                                   str(request), str(response)], cwd=folder, capture_output=True,
                                  check=True, timeout=30)
            if operation == 'client_preparation':
                self.assertFalse(response.exists())
                return json.loads(done.stdout)
            self.assertFalse(done.stdout)
            return json.loads(response.read_bytes())

    def test_commit_and_refresh_boundaries(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.changes.'
        for caller in ('module_commit', 'extension_commit'):
            self.assertIn((prefix + caller, prefix + 'packet_builder'), imports)
        self.assertIn((prefix + 'form_appearance_edits', prefix + 'module_commit'), imports)
        self.assertNotIn((prefix + 'partial_refresh', 'python:crs_tools.workspace.partial_structure_receipts'), imports)
        self.assertIn((prefix + 'partial_refresh', 'python:crs_tools.ibcmd'), imports)
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import module_commit, extension_commit, form_appearance_edits, partial_refresh
assert module_commit.packet_builder.final_graph is extension_commit.packet_builder.final_graph
assert not {'_crs_path', 'module_commit', 'configuration_commit', 'crs_tools.build.configuration_commit', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'partial_receipts', 'crs_tools.workspace.partial_receipts',
            'partial_structure_receipts', 'crs_tools.workspace.partial_structure_receipts', 'repository_baseline', 'crs_tools.workspace.repository_baseline', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_repository_baseline_onescript_entry_point(self):
        result = self._run_onescript_entry_point('repository_baseline', {'mode': 'invalid'})
        self.assertEqual(result, dict(ok=False, error='Unknown baseline mode'))

    def test_recovery_and_publication_do_not_load_registration_or_dispatch(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.workspace import baseline_publication, workspace_recovery, partial_delta
assert not {'crs_tools.workspace.repository_baseline', 'crs_tools.workspace.partial_receipts',
            'crs_tools.workspace.partial_structure_receipts'} & sys.modules.keys()
from crs_tools.workspace import partial_structure_receipts
assert 'crs_tools.workspace.partial_receipts' not in sys.modules
from crs_tools.workspace import partial_receipts, repository_baseline
assert partial_receipts.workspace_recovery is workspace_recovery
assert repository_baseline.baseline_publication is partial_delta.baseline_publication is baseline_publication
assert partial_receipts.baseline_publication is workspace_recovery.baseline_publication is baseline_publication
assert not {'repository_baseline', 'partial_delta', 'partial_workspace', 'workspace_recovery',
            'partial_receipts', 'partial_structure_receipts', '_crs_path'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)

    def test_module_commit_onescript_entry_point(self):
        result = self._run_onescript_entry_point('module_commit', {})
        self.assertEqual(result, dict(ok=False, error="'module_text'"))

    def test_native_cache_onescript_entry_point(self):
        result = self._run_onescript_entry_point('repository_cache', dict(cache_directory='.', mode='invalid'))
        self.assertEqual(result, dict(ok=False, error='Unknown repository cache mode'))

    def test_complete_export_onescript_entry_point(self):
        result = self._run_onescript_entry_point('configuration_export', {})
        self.assertEqual(result, dict(ok=False, error="'baseline_directory'"))

    def test_xml_git_uses_shared_driver_and_keeps_onescript_entry_point(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        xml_git = 'python:crs_tools.workspace.xml_git'
        self.assertIn(('python:crs_onescript', xml_git), imports)
        self.assertIn((xml_git, 'python:crs_tools.ibcmd'), imports)
        self.assertIn((xml_git, 'python:crs_tools.changes.partial_incoming'), imports)
        for caller, callee in imports:
            self.assertNotEqual(callee, 'python:xml_git')
            if caller == xml_git:
                self.assertTrue(callee.startswith('python:crs_tools.'), (caller, callee))
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.workspace import xml_git
from crs_tools.changes import partial_incoming, partial_structure, partial_resource_files
assert not {'_crs_path', 'xml_git', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_baseline', 'crs_tools.workspace.repository_baseline', 'partial_compilation', 'crs_tools.build.partial_compilation',
            'partial_preparation', 'crs_tools.build.partial_preparation', 'crs_tools.agent.cli', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
assert sys.path == before
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], check=True)
        result = self._run_onescript_entry_point('xml_git', {})
        self.assertEqual(result, dict(ok=False, error="'cache_directory'"))

    def test_historical_xml_does_not_depend_on_sync_or_platform_execution(self):
        module = 'python:crs_tools.workspace.historical_xml'
        self.assertIn(module, self.current['modules'])
        for edge in self.current['imports']:
            if edge['caller'] == module:
                self.assertFalse(edge['callee'].startswith(('python:crs_tools.agent.', 'python:crs_tools.workspace.',
                                                            'python:crs_tools.compiler.', 'python:crs_tools.repository.')), edge)

    def test_root_companion_does_not_invoke_compiler_or_load_workspace(self):
        helper = 'python:crs_tools.changes.root_companion'
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        for caller in ('workspace.workspace_export','build.ibcmd_backend'):
            self.assertIn(('python:crs_tools.'+caller,helper),imports)
        for caller,callee in imports:
            if caller == helper:
                self.assertFalse(callee.startswith(('python:crs_tools.build.', 'python:crs_tools.workspace.',
                                                    'python:crs_tools.agent.', 'python:crs_tools.compiler.')),callee)

    def test_workspace_git_layers_load_without_legacy_preparation(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.workspace.'
        for old in ('environment_snapshot', 'environment_resume', 'git_baseline'):
            self.assertNotIn('python:' + old, self.current['modules'])
            self.assertIn(prefix + old, self.current['modules'])
        self.assertIn((prefix+'environment_resume', prefix+'git_baseline'), imports)
        self.assertIn((prefix+'git_baseline', prefix+'environment_snapshot'), imports)
        self.assertIn((prefix+'git_baseline', prefix+'git_repository'), imports)
        for reader in ('environment_resume', 'environment_snapshot', 'git_baseline', 'git_repository'):
            self.assertFalse([b for a, b in imports if a == prefix+reader and not b.startswith('python:crs_tools.')])
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.workspace import environment_resume, environment_snapshot, git_baseline, git_repository
assert sys.path == before
assert git_repository.supports_task_creation('2.46.0')
assert not {'environment_resume', 'environment_snapshot', 'git_baseline', 'xml_git', 'crs_tools.workspace.xml_git',
            'crs_tools.workspace.environment_export', 'crs_tools.workspace.sync', '_crs_path', 'repository_cache', 'crs_tools.cache.repository_cache', 'repository_baseline', 'crs_tools.workspace.repository_baseline',
            'partial_baseline', 'partial_workspace', 'crs_tools.workspace.partial_workspace', 'crs_tools.exports.partial_baseline', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'crs_tools.agent.cli'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_workspace_utilities_have_one_owner_and_no_internal_dependencies(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.workspace.'
        owners = {
            'maintenance.usage': ('crs_tools.workspace.maintenance.storage',),
            'tasks.module_merge': ('crs_tools.workspace.tasks.task_merge',),
            'rlm_delta': ('crs_tools.workspace.rlm_workspace',),
            'timing': ('crs_tools.agent.cli', 'crs_tools.workspace.sync', 'crs_tools.workspace.repository_baseline'),
        }
        for module, consumers in owners.items():
            key = prefix + module
            self.assertIn(key, self.current['modules'])
            self.assertFalse(any(caller == key for caller, _ in imports), key)
            for consumer in consumers:
                self.assertIn(('python:' + consumer, key), imports)
        for name in ('agent_module_merge', 'workspace_usage', 'rlm_delta'):
            self.assertNotIn('python:' + name, self.current['modules'])
        calls = {(row['caller'], row['callee']):row['functions'] for row in self.current['calls']}
        self.assertIn('merge_lines', calls['python:crs_tools.workspace.tasks.task_merge', prefix + 'tasks.module_merge'])
        self.assertIn('measure', calls['python:crs_tools.workspace.maintenance.storage', prefix + 'maintenance.usage'])
        self.assertIn('profile', calls['python:crs_tools.agent.cli', prefix + 'timing'])

    def test_formats_and_runtime_have_only_lower_level_dependencies(self):
        packages = {
            'runtime': ('resource_limits', 'platform_profiles', 'tool_version', 'serializer_cli'),
            'formats': ('module_stream', 'cf_container', 'cf_records', 'native_metadata', 'native_storage_file',
                        'xml_namespaces', 'xml_qnames', 'xml_type_text', 'schema_content', 'commit_json'),
        }
        for package, names in packages.items():
            prefix = 'python:crs_tools.' + package
            for name in names:
                self.assertIn(prefix + '.' + name, self.current['modules'])
                self.assertNotIn('python:' + name, self.current['modules'])
            for edge in self.current['imports']:
                if edge['caller'] == prefix or edge['caller'].startswith(prefix + '.'):
                    self.assertEqual(package, 'formats', edge)
                    self.assertTrue(edge['callee'].startswith(('python:crs_tools.formats.',
                                                               'python:crs_tools.runtime.')), edge)

    def test_metadata_readers_only_use_low_level_dependencies(self):
        prefix = 'python:crs_tools.metadata.'
        for name in ('metadata_structure', 'metadata_identifiers', 'native_tabular',
                     'native_inline', 'native_identity', 'native_configuration_reader',
                     'metadata_type_sets', 'native_object_profiles', 'forms.native_form_profiles'):
            self.assertIn(prefix + name, self.current['modules'])
            self.assertNotIn('python:' + name.split('.')[-1], self.current['modules'])
        for edge in self.current['imports']:
            if edge['caller'].startswith(prefix):
                if (edge['caller'] in {prefix + 'native_configuration_reader', prefix + 'native_object_profiles'}
                        and edge['callee'] == 'python:crs_tools.runtime.platform_profiles'):
                    continue
                self.assertTrue(edge['callee'].startswith((prefix, 'python:crs_tools.formats.')), edge)

    def test_native_readers_have_no_path_back_to_legacy_handlers(self):
        imports = {}
        for edge in self.current['imports']:
            imports.setdefault(edge['caller'], set()).add(edge['callee'])
        prefix = 'python:crs_tools.metadata.'
        version = 'python:crs_tools.changes.configuration_version'
        self.assertIn(version, imports['python:crs_onescript'])
        self.assertIn(prefix + 'native_identity', imports[prefix + 'native_configuration_reader'])
        self.assertIn(prefix + 'forms.native_form_profiles', imports[prefix + 'native_object_profiles'])
        self.assertNotIn(prefix + 'forms.native_form_roles', imports[prefix + 'native_object_reader'])
        readers = {
            'metadata': ('metadata_type_sets', 'native_object_profiles', 'native_object_reader',
                         'native_resource_references', 'native_identity', 'native_constant',
                         'compiled_graph', 'native_collections', 'native_external_functions',
                         'native_streams', 'native_asset_owners', 'native_predefined_reader',
                         'native_commands', 'native_features', 'native_values', 'index_selectors'),
            'metadata.forms': ('native_form_bindings', 'native_form_reader', 'native_form_roles',
                               'form_register_records'),
            'changes': ('native_references', 'metadata_targets', 'metadata_type_references', 'role_rights_native',
                        'form_attribute_types', 'form_reference_paths', 'common_form_attributes',
                        'xml_compare', 'xml_metadata_references', 'role_rights_members',
                        'native_type_set_export', 'native_content', 'native_owner_paths',
                        'native_picture', 'common_attribute_context', 'calculation_register_search',
                        'bootstrap_ancestors', 'compiled_image', 'opaque_root_removals', 'partial_cf',
                        'bootstrap_context', 'object_bootstrap', 'root_append',
                        'root_registration_edits', 'object_resources', 'opaque_templates',
                        'opaque_help', 'partial_form_files', 'external_form_creation',
                        'external_native_donor', 'complete_creation',
                        'partial_structure', 'partial_resource_files', 'partial_incoming',
                        'form_appearance_edits', 'partial_refresh', 'extension_commit',
                        'partial_role_rights', 'partial_subsystem_content', 'declaration_name_projection',
                        'graphical_picture_references', 'partial_exchange_content', 'calculation_base_plans',
                        'exchange_content_name_projection', 'form_layout_properties', 'extension_adopted_type',
                        'extension_member_types', 'external_form_types', 'compiler_type_context',
                        'graphical_template_compile', 'retained_form_attributes', 'root_dynamic_settings_compilation',
                        'external_function_types', 'partial_delta_inventory', 'calculation_link_retention',
                        'repository_locks', 'extension_image', 'extension_repository_base',
                        'opaque_indexes', 'named_resource_projection', 'role_name_projection',
                        'subprocess_name_projection', 'command_name_projection', 'native_input_context',
                        'partial_command_interfaces', 'partial_home_page', 'external_function_compile',
                        'extension_external_functions', 'owner_presentation_changes', 'zero_subkonto_predefined',
                        'extension_form_properties', 'form_conditional_appearance', 'external_dependencies',
                        'compiled_dependencies', 'projected_index_compile', 'compiled_metadata',
                        'compiled_creation', 'predefined_rebinding', 'chart_tabular_compile',
                        'native_history', 'commit_inspection', 'commit_journal', 'direct_packet_import',
                        'type_name_projection', 'value_name_projection', 'reference_name_projection',
                        'standalone_exchange', 'partial_dependencies', 'extension_data',
                        'extension_registration', 'external_owner_headers', 'extension_task_addressing',
                        'extension_grouped_properties', 'extension_inherited_fields',
                        'extension_properties', 'extension_property_states', 'extension_assignments',
                        'extension_body_relations', 'extension_form_relations',
                        'complete_resource_removals', 'resource_retargets', 'extension_ownership',
                        'extension_identity_projection', 'extension_resource_relations',
                        'extension_lifecycle', 'extension_predefined'),
            'repository': ('cf_versions', 'repository_objects', 'repository_admin', 'repository_commit_rpc'),
            'exports': ('configuration_inventory', 'export_files', 'partial_vendor_support', 'export_coverage', 'export_snapshot',
                        'module_asset_export', 'owner_declaration_export', 'root_prefix_projection',
                        'calculation_form_export', 'calculation_predefined_export', 'characteristic_type_fill_export',
                        'graphical_template_export', 'spreadsheet_template_export', 'filter_criterion_export',
                        'legacy_exchange_plan_export', 'processor_fill_export', 'form_picture_export',
                        'legacy_form_visual_export', 'projected_index_export',
                        'managed_form_export', 'cf_projection', 'chart_flag_export', 'legacy_constant_export', 'native_export_recovery',
                        'object_view_context', 'task_template_export'),
            'workspace': ('baseline_reader', 'baseline_publication', 'partial_receipt_store',
                          'partial_workspace', 'partial_delta', 'partial_structure_receipts',
                          'partial_receipts', 'workspace_recovery'),
            'compiler': ('form_visual_settings', 'form_standard_pictures', 'compiler_report'),
            'build': ('ibcmd_backend', 'partial_records', 'partial_compilation', 'partial_structure_compilation',
                      'partial_artifact', 'partial_preparation', 'partial_structure_preparation',
                      'addressed_content', 'addressed_selection', 'addressed_modules', 'addressed_root_resources',
                      'addressed_exchange_content', 'addressed_extension_resources', 'metadata_overlay',
                      'object_commit', 'object_lifecycle', 'extension_scoped_records'),
        }
        comparison = 'python:crs_tools.changes.object_changes'
        self.assertIn(comparison, imports['python:crs_onescript'])
        self.assertIn(comparison, self.current['modules'])
        references = 'python:crs_tools.changes.metadata_references'
        self.assertIn(references, imports['python:crs_tools.agent.objects'])
        pending = [version, comparison, references, 'python:crs_tools.workspace.repository_baseline']
        extension = 'python:crs_tools.build.extension_preparation'
        self.assertIn(extension, imports['python:crs_tools.agent.preparation'])
        pending.append(extension)
        for name in ('preparation_journal', 'commit_artifacts', 'module_commit'):
            handler = 'python:crs_tools.changes.' + name
            self.assertIn(handler, imports['python:crs_onescript'])
            pending.append(handler)
        for package, names in readers.items():
            for name in names:
                key = 'python:crs_tools.' + package + '.' + name
                self.assertIn(key, self.current['modules'])
                self.assertNotIn('python:' + name, self.current['modules'])
                pending.append(key)
        reachable = {}
        while pending:
            key = pending.pop()
            if key not in reachable:
                self.assertTrue(key.startswith('python:crs_tools.'), key)
                reachable[key] = imports.get(key, ())
                pending.extend(reachable[key])
        self.assertIn('python:crs_tools.workspace.repository_baseline', imports['python:crs_onescript'])
        # Include function-local imports, even when a particular test never calls them.
        TopologicalSorter(reachable).prepare()
        splice_users = {edge['caller'] for edge in self.current['calls']
                        if edge['callee'] == 'python:crs_tools.formats.native_metadata'
                        and 'splice' in edge['functions']}
        self.assertTrue({'python:crs_tools.changes.role_rights_native',
                         'python:crs_tools.metadata.forms.native_form_roles',
                         'python:crs_tools.compiler.form_visual_settings'} <= splice_users)

    def test_export_readers_do_not_load_cache_or_preparation(self):
        code = """
import sys
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.repository import cf_versions
from crs_tools.compiler.export_xml import metadata_xml
from crs_tools.compiler.compiler_report import CompilationRejected, require_export_disk_space
from crs_tools.exports import cf_projection, export_files
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_values
from crs_tools.formats.xml_qnames import MD
for module in sys.argv[3:]:
    if module.startswith('crs_tools.exports.'):
        import_module(module)
assert 'crs_tools.changes.bootstrap_context' not in sys.modules
for module in sys.argv[3:]:
    if module.startswith('crs_tools.changes.'):
        import_module(module)
assert sys.path == before
assert not {'_crs_path', 'repository_cache', 'crs_tools.cache.repository_cache', 'configuration_export', 'native_export_recovery',
            'partial_baseline', 'partial_workspace', 'crs_tools.workspace.partial_workspace', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'module_asset_export', 'metadata_references',
            'bootstrap_context', 'scoped_cf_export', 'form_appearance_edits'} & sys.modules.keys()

def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(fn.__name__)

oid = '00000000-0000-0000-0000-000000000001'
item = '00000000-0000-0000-0000-000000000002'
docs = native_metadata.Parser(f'{{{{0,{oid},{item}}},{{0,"{oid}",{item}}}}}').documents()
assert list(native_values.native_value_pairs(docs)) == [(oid, item)]
assert native_values.reference_name('Enum.A.EnumValue.B') == ('Enum', 'A', 'enum', 'B')
rejected(native_values.reference_name, 'Enum.A.EnumValue')
stamps = {'': item, 'versions': oid, 'root': item, 'omitted': oid}
subset = cf_projection.scoped_members({'root': b'x'}, '8.3.27', versions=stamps)
assert cf_versions.versions(subset['versions']) == {'': item, 'versions': oid, 'root': item}
report = dict(command='export', errors=[dict(code='opaque_export_refused', message='failed')],
              export=dict(storage=dict(entries=[dict(disposition='opaque', message='detail')])))
failure = CompilationRejected.from_report(report)
assert str(failure).splitlines() == ['ibcmd failed: failed', 'detail'] and failure.report is report
require_export_disk_space(report)
versions = {'':oid, 'root':oid}
assert cf_versions.versions(cf_versions.version_bytes(versions)) == versions
rejected(cf_versions.versions, cf_versions.version_bytes({'root':oid}))
raw = f'<MetaDataObject xmlns="{MD[1:-1]}"><Form uuid="{oid}"/></MetaDataObject>'.encode()
assert metadata_xml(raw, oid).tag == MD + 'Form'
rejected(metadata_xml, raw, 'other')
rejected(metadata_xml, b'<!DOCTYPE test>' + raw, oid)
root = Path(sys.argv[2]).resolve()
(root / 'Form.xml').write_bytes(raw)
assert export_files.output_bytes(root, 'Form.xml') == raw
rejected(export_files.export_path, root, '../Form.xml')
rejected(export_files.export_path, root, 'Ext/../Form.xml')
with patch.object(export_files.limits, 'get', return_value=len(raw) - 1):
    rejected(export_files.output_bytes, root, 'Form.xml')
"""
        modules = sorted(key.removeprefix('python:') for key in self.current['modules']
                         if key.startswith(('python:crs_tools.exports.', 'python:crs_tools.changes.')))
        with TemporaryDirectory() as area:
            subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src'), area, *modules],
                           cwd=area, check=True)

    def test_compiler_context_and_command_projections_are_independent(self):
        code = """
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import bootstrap_ancestors, native_input_context, partial_command_interfaces
from crs_tools.changes import partial_home_page, extension_external_functions, extension_form_properties
from crs_tools.changes import owner_presentation_changes, zero_subkonto_predefined, native_owner_paths
from crs_tools.exports import managed_form_export
from crs_tools.metadata import native_asset_owners, native_configuration_reader
from crs_tools.repository import cf_versions
assert sys.path == before
assert not {'_crs_path', 'bootstrap_context', 'crs_tools.changes.bootstrap_context', 'partial_resource_files', 'crs_tools.changes.partial_resource_files', 'object_resources', 'crs_tools.changes.object_resources', 'object_xml_changes', 'crs_tools.exports.object_xml_changes',
            'legacy_form_visual_export', 'extension_lifecycle', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()

def rejected(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(fn.__name__)

root = '00000000-0000-0000-0000-000000000001'
other = '00000000-0000-0000-0000-000000000002'
source = cf_versions.version_bytes({'':root, 'one':root, 'two':other})
compiled = cf_versions.version_bytes({'':other, 'alias':other})
updated = cf_versions.updated_record_versions(source, compiled, ['one'], compiled_names={'one':'alias'})
assert cf_versions.versions(updated) == {'':root, 'one':other, 'two':other}
rejected(cf_versions.updated_record_versions, source, compiled, ['one'])
data = dict(root_id=root, objects={root:{}})
args = (data, b'{1}', '8.3.27.1936')
with patch.object(native_configuration_reader, 'contained_objects', return_value={root:other}):
    _, files = bootstrap_ancestors.root_context_inputs(*args, {}, with_dependencies=False)
    assert other.encode() in files['Configuration.xml'] and data['objects'][root] == {}
    rejected(bootstrap_ancestors.root_context_inputs, *args, files, with_dependencies=False)
route = dict(codec='Module', path='Ext/First.bsl')
assert native_asset_owners.matches(route, 'Ext/First.bin')
assert not native_asset_owners.matches(route, 'Ext/Other.bin')
cycle = {other: dict(parent_id=other, definition=dict(kind='Subsystem', name='A'))}
rejected(native_owner_paths.stored_qualified_name, cycle, root, other)
row = dict(part_count=1, disposition='supported', outputs=['A/Ext/Form.xml'])
assert managed_form_export.managed_layout_paths({'A.0':row}, None) == {'A.0':'A/Ext/Form.xml'}
row['outputs'].append('B/Ext/Form.xml')
rejected(managed_form_export.managed_layout_paths, {'A.0':row}, None)
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], cwd=ROOT.parent, check=True)

    def test_native_dependency_and_appearance_readers_are_independent(self):
        code = """
import sys
from xml.etree import ElementTree as ET
sys.path.insert(0, sys.argv[1])
from crs_tools.changes import compiled_dependencies, external_dependencies, metadata_type_references
from crs_tools.changes import form_conditional_appearance, projected_index_compile
from crs_tools.exports import legacy_form_visual_export, projected_index_export
from crs_tools.formats.xml_qnames import XR
from crs_tools.metadata import compiled_graph

oid = '00000000-0000-0000-0000-000000000001'
type_id = '00000000-0000-0000-0000-000000000002'
node = ET.Element('Document', uuid=oid)
ET.SubElement(ET.SubElement(node, XR+'GeneratedType'), XR+'TypeId').text = type_id
record = dict(id=oid, node=node, path='Document.xml')
assert compiled_graph.generated_owners(record) == {oid: {type_id}}
assert external_dependencies.retired_identities({oid:record}, {}, [oid]) == {oid, type_id}
body = ('{"Pattern",{"#",'+type_id+'}}').encode()
metadata_type_references.validate_final_types([(oid, body)], {oid})
try:
    metadata_type_references.validate_final_types([(oid, body)], {type_id})
except ValueError as exc:
    assert oid in str(exc) and type_id in str(exc)
else:
    raise AssertionError('Reference to a deleted type was accepted')
assert len(legacy_form_visual_export.implicit_records()) == 7
assert sorted(map(len, form_conditional_appearance.appearance_colors().values())) == [10, 140]
assert not {'_crs_path', 'object_resources', 'crs_tools.changes.object_resources', 'compiled_metadata', 'configuration_export', 'crs_tools.exports.configuration_export',
            'form_appearance_edits', 'crs_tools.changes.form_appearance_edits', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_reference_plan_reports_objects_and_invalid_xml(self):
        from xml.etree.ElementTree import ParseError
        from crs_tools.changes.metadata_references import plan
        self.assertEqual(plan({'xml': '<Form/>'}), {'objects': []})
        with self.assertRaises(ParseError):
            plan({'xml': '<bad>'})

    def test_compiled_form_proof_works_without_partial_preparation(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from crs_tools.changes import compiled_creation, compiled_metadata, predefined_rebinding
from crs_tools.changes import metadata_references, native_content, chart_tabular_compile
from crs_tools.compiler import export_xml

assert compiled_metadata.metadata_references is metadata_references
assert not {'_crs_path', 'partial_form_files', 'crs_tools.changes.partial_form_files', 'object_resources', 'crs_tools.changes.object_resources', 'configuration_export', 'crs_tools.exports.configuration_export',
            'bootstrap_context', 'crs_tools.changes.bootstrap_context', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'metadata_references'} & sys.modules.keys()
record = {'path': 'Forms/F.xml'}
name = 'Forms/F/Ext/Form.xml'
assert export_xml.form_xml(record, {name: '<Form/>'.encode('utf-8-sig')}) == '<Form/>'
try:
    export_xml.form_xml(record, {})
except ValueError as exc:
    assert name in str(exc)
else:
    raise AssertionError('Missing form accepted')

def verify(body):
    native_content.verify_module_only(b'{3,{0},"old",0}', body, 'Form/Module.bsl', b'new')

verify(b'{3,{0},"new",0}')
for body in (b'{3,{1},"new",0}', b'{3,{0},"new",1}', b'{3,{0},"other",0}'):
    try:
        verify(body)
    except ValueError as exc:
        assert 'Form/Module.bsl' in str(exc)
    else:
        raise AssertionError(body)
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_reference_projections_and_partial_checks_work_without_legacy_modules(self):
        code = """
import sys
from xml.etree import ElementTree as ET
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import partial_dependencies, reference_name_projection, standalone_exchange
from crs_tools.changes import native_owner_paths, type_name_projection, value_name_projection
from crs_tools.compiler import export_xml

assert sys.path == before
assert native_owner_paths.form_layouts(dict(objects={}, entries={})) == {}
node = ET.fromstring('<Document xmlns="' + export_xml.Q[1:-1] + '" uuid="d">'
                     '<Properties><Numerator>DocumentNumerator.N</Numerator></Properties>'
                     '<ChildObjects><Attribute uuid="a"/></ChildObjects></Document>')
assert export_xml.declared_assignment(dict(kind='Document', node=node)) == 'DocumentNumerator.N'
changed = ET.fromstring(ET.tostring(node))
child = changed.find('.//' + export_xml.Q + 'ChildObjects')
field = child[0]
child.remove(field)
ET.SubElement(child, export_xml.Q + 'TabularSection', uuid='t').append(field)
try:
    partial_dependencies.compiled_metadata.inline_changes(node, changed)
except ValueError as exc:
    assert 'class or parent' in str(exc)
else:
    raise AssertionError('Changed owner accepted')
assert not {'_crs_path', 'partial_form_files', 'crs_tools.changes.partial_form_files', 'partial_baseline', 'partial_workspace', 'crs_tools.workspace.partial_workspace', 'crs_tools.exports.partial_baseline', 'partial_compilation', 'crs_tools.build.partial_compilation',
            'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'object_resources', 'crs_tools.changes.object_resources', 'extension_assignments', 'partial_incoming', 'crs_tools.changes.partial_incoming',
            'opaque_templates', 'crs_tools.changes.opaque_templates', 'opaque_help', 'crs_tools.changes.opaque_help', 'repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_extension_lifecycle_and_predefined_data_load_without_compiler(self):
        code = """
import sys
from xml.etree import ElementTree as ET

sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import extension_lifecycle, extension_predefined
from crs_tools.changes.external_owner_headers import default_form_names, default_form_rebindings
from crs_tools.changes.extension_registration import replace_root_registrations
from crs_tools.formats import module_stream
from crs_tools.formats.xml_qnames import MD as q
from crs_tools.metadata.native_streams import module_route

uri = q[1:-1]
root = (f'<d:MetaDataObject xmlns:d="{uri}"><d:Configuration><d:ChildObjects/>'
        '</d:Configuration></d:MetaDataObject>').encode()
changed = replace_root_registrations(root, [(q+'Catalog', 'B'), (q+'Catalog', 'A')])
assert b'<d:Catalog>B</d:Catalog>' in changed
assert [n.text for n in ET.fromstring(changed)[0][0]] == ['B', 'A']
path = 'ExternalDataSources/S/Cubes/C/DimensionTables/T.xml'
xml = (f'<MetaDataObject xmlns="{uri}"><DimensionTable><Properties><Name>T</Name>'
       '<DefaultListForm>ExternalDataSource.S.Cube.C.DimensionTable.T.Form.List</DefaultListForm>'
       '</Properties></DimensionTable></MetaDataObject>')
assert default_form_names(path, xml) == {'DefaultListForm':'List'}
assert not default_form_names(path.replace('/C/', '/Other/'), xml)
owner = dict(definition=dict(kind='DimensionTable', path=path))
form = dict(parent_id='table', definition=dict(kind='Form', name='List', path=path[:-4]+'/Forms/List.xml'))
source = {'table':owner, 'old':form}
target = {'table':owner, 'new':form}
assert default_form_rebindings(source, target, {path:xml}, {'new'}, {'old'}) == {
    'table':{'DefaultListForm':('old','new')}}
target['new'] = dict(form, parent_id='other')
assert not default_form_rebindings(source, target, {path:xml}, {'new'}, {'old'})
assert module_stream.default_module_companions({'info':b'{3,1,0,"",0}'})
assert not module_stream.default_module_companions({'info':b'custom'})
try:
    module_route('Catalog', '../Ext/ObjectModule.bsl')
except ValueError:
    pass
else:
    raise AssertionError('Expected invalid module route to be rejected')

assert sys.path == before
assert not {'configuration_export', 'crs_tools.exports.configuration_export', 'object_resources', 'crs_tools.changes.object_resources', 'extension_preparation', 'crs_tools.build.extension_preparation', 'module_commit', 'crs_tools.changes.module_commit',
            'external_form_creation', 'crs_tools.changes.external_form_creation', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache', '_crs_path'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_resource_checks_and_extension_ownership_load_without_preparation(self):
        code = """
import sys
import hashlib
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import complete_resource_removals as removals
from crs_tools.changes import extension_ownership as owners, extension_identity_projection
from crs_tools.changes import extension_resource_relations, resource_retargets
from crs_tools.changes import external_dependencies
from crs_tools.exports import configuration_inventory as inventory

def rejects(operation, *args):
    try:
        operation(*args)
    except ValueError:
        return
    raise AssertionError('Expected invalid resource evidence to be rejected')

raw = b'{"schema":1,"remove":{"Ext/Module.bsl":"1234567890abcdef1234567890abcdef00000000"}}'
assert removals.parse_resource_removal_requests(raw) == {
    'Ext/Module.bsl':'78563412-ab90-efcd-1234-567890abcdef'}
rejects(removals.parse_resource_removal_requests, raw.replace(b'00000000', b'bad'))
rejects(removals.root_resource_plan, raw, {'Ext/Unknown.xml':'unknown'})

cube = dict(kind='Cube', parent_id='source', node=ET.Element('Cube'))
assert owners.is_own_child_owner({'cube':cube}, 'cube', 'root', 'DimensionTable')
assert not owners.is_own_child_owner({'cube':cube}, 'cube', 'root', 'Table')
props = ET.SubElement(cube['node'], inventory.Q+'Properties')
ET.SubElement(props, inventory.Q+'ObjectBelonging').text = 'Adopted'
assert not owners.is_own_child_owner({'cube':cube}, 'cube', 'root', 'DimensionTable')

module = 'Reports/A/Ext/ObjectModule.bsl'
paths = inventory.relocated_files(dict(path='Reports/A.xml', files=[module]), dict(path='Reports/B.xml'))
assert paths == {'Reports/B/Ext/ObjectModule.bsl':module}
assert inventory.projection_proofs({module:raw}) == {
    module:dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())}
proofs = {'stream':dict(role='rights', references={'old':'new'})}
source = {'stream':{'old','retained'}}
with patch.object(external_dependencies, 'direct_resource_references', lambda role, ids: ids):
    check = resource_retargets.verify_reference_retargets
    check(proofs, source, {'stream':{'new','retained'}})
    rejects(check, proofs, source, source)
    rejects(check, proofs, source, {'stream':{'new'}})

assert sys.path == before
assert not {'configuration_export', 'crs_tools.exports.configuration_export', 'object_resources', 'crs_tools.changes.object_resources', 'extension_lifecycle', 'external_native_donor', 'crs_tools.changes.external_native_donor',
            'partial_resource_files', 'crs_tools.changes.partial_resource_files', 'partial_compilation', 'crs_tools.build.partial_compilation', 'extension_preparation', 'crs_tools.build.extension_preparation',
            'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache', '_crs_path'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_extension_relationships_and_inventory_load_without_planner(self):
        code = """
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import extension_data, extension_body_relations, extension_form_relations
from crs_tools.changes import extension_property_states, extension_properties, extension_assignments
from crs_tools.exports import configuration_inventory as export

oid = '47eb2fcc-586a-4472-b83c-fbb34356f759'
base = '3b15b2cc-439f-4d15-99e9-e225d79932d2'
node = ET.Element(export.Q+'Catalog', uuid=oid)
props = ET.SubElement(node, export.Q+'Properties')
ET.SubElement(props, export.Q+'ObjectBelonging').text = 'Adopted'
record = dict(id=oid, node=node)
for count in range(3):
    if count:
        ET.SubElement(props, export.Q+'ExtendedConfigurationObject').text = base
    if count == 1:
        assert extension_data.adoption_bindings(record) == {oid:base}
    else:
        try:
            extension_data.adoption_bindings(record)
        except ValueError as exc:
            assert oid in str(exc)
        else:
            raise AssertionError('Expected exactly one adoption binding')

owner = dict(path='Catalogs/A.xml', files=[])
form = dict(path='Catalogs/A/Forms/B.xml', files=[])
name = 'Catalogs/A/Forms/B/Ext/Form.xml'
export.bind_companions({'a':owner, 'b':form}, [name])
assert owner['files'] == [] and form['files'] == [name]
with TemporaryDirectory() as tmp:
    path = Path(tmp) / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b'<A/>')
    files = export.index_files(tmp)
    assert files[name] == b'<A/>'
    path.write_bytes(b'<B/>')
    try:
        files[name]
    except ValueError as exc:
        assert name in str(exc)
    else:
        raise AssertionError('Expected modified file to be rejected')

assert sys.path == before
assert not {'configuration_export', 'crs_tools.exports.configuration_export', 'extension_preparation', 'crs_tools.build.extension_preparation', 'extension_lifecycle',
            'extension_predefined', 'extension_resource_relations', 'partial_resource_files', 'crs_tools.changes.partial_resource_files',
            'repository_cache', 'crs_tools.cache.repository_cache', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', '_crs_path'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_extension_registration_is_independent_and_preserves_order(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import extension_registration as flags, extension_task_addressing as task
from crs_tools.changes import extension_grouped_properties, extension_inherited_fields
from crs_tools.formats import native_metadata as native
binding = '00000000-0000-0000-0000-000000000001'
row = [native.atom(v) for v in (0,0,0,0,0,1,1,flags.BASE_OBJECT_STATE,2,binding,0)]
flags.update_states(row, {task.STATE_ID:3})
assert list(flags.registration_flags(row).items()) == [(task.STATE_ID,'3'),(flags.BASE_OBJECT_STATE,'2')]
assert native.val(row[-2]) == binding and native.val(row[6]) == '2'
flags.update_states(row, {task.STATE_ID:None})
assert flags.registration_flags(row) == {flags.BASE_OBJECT_STATE:'2'}
assert sys.path == before
assert not {'_crs_path','configuration_export', 'crs_tools.exports.configuration_export','extension_property_states','extension_preparation', 'crs_tools.build.extension_preparation',
            'extension_properties','external_form_creation', 'crs_tools.changes.external_form_creation','repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_native_history_and_commit_checks_load_without_workspace(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import commit_artifacts, commit_inspection, commit_journal
from crs_tools.changes import native_history, preparation_journal, direct_packet_import
from crs_tools.repository import repository_metadata

assert sys.path == before
assert commit_inspection.History is native_history.History
assert commit_journal.journal is preparation_journal
assert direct_packet_import.check_packet_envelope is commit_artifacts.check_packet_envelope
assert commit_artifacts.digest is preparation_journal.digest
oid = '00000000-0000-0000-0000-000000000001'
assert repository_metadata.identity({'repository_id':oid}) == oid
assert native_history.version_identities([{'number':1,'id':oid}], last=1) == {1:oid}
assert not {'_crs_path', 'preparation_journal', 'commit_artifacts', 'repository_cache', 'crs_tools.cache.repository_cache',
            'repository_history', 'crs_tools.build.repository_history', 'object_xml_changes', 'crs_tools.exports.object_xml_changes', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_journal_and_artifact_entry_points_accept_file_requests(self):
        invoke = self._run_onescript_entry_point
        with TemporaryDirectory() as area:
            oid = '00000000-0000-0000-0000-000000000001'
            xml = ('<call_return xmlns="http://v8.1c.ru/8.2/crs"><info><info>'
                   f'<depotID value="{oid}"/></info></info></call_return>')
            self.assertEqual(invoke('commit_artifacts', dict(mode='identity', repository_info=xml)),
                             dict(ok=True, repository_id=oid))
            reply = invoke('preparation_journal', dict(mode='save', directory=area + '/invalid'))
            self.assertEqual(reply, dict(ok=False, error='Invalid preparation directory'))

    def test_comparison_and_commands_load_without_export_or_partial_preparation(self):
        code = """
import sys
from xml.etree import ElementTree as ET
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import native_owner_paths, object_changes, xml_compare, xml_metadata_references
from crs_tools.compiler import form_standard_pictures
from crs_tools.metadata import native_commands
assert xml_metadata_references.schema()['xml_format'] == '2.21'
assert object_changes.xml_compare is xml_compare
assert native_owner_paths.stored_path('Catalog', 'Catalogs/A.xml', 'Form', 'B') == 'Catalogs/A/Forms/B.xml'
oid = '12345678-0000-0000-0000-000000000001'
node = ET.fromstring(f'<Catalog xmlns="{xml_compare.Q[1:-1]}"><ChildObjects><Command uuid="{oid}">'
                     '<Properties><Name>Run</Name></Properties></Command></ChildObjects></Catalog>')
assert native_commands.declared_inline_commands(dict(node=node)) == {oid:'Run'}
assert form_standard_pictures.compiler_source(b'<Text>StdPicture.StartVideoconference</Text>') == b'<Text>StdPicture.StartVideoconference</Text>'
assert sys.path == before
assert not {'_crs_path', 'object_changes', 'configuration_export', 'crs_tools.exports.configuration_export', 'partial_structure', 'crs_tools.changes.partial_structure',
            'partial_command_interfaces', 'form_picture_export', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_compiled_readers_find_routes_without_export_or_legacy_path(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.metadata import compiled_graph, native_collections, native_identity, native_constant
from crs_tools.metadata import native_streams, native_asset_owners, native_external_functions, native_predefined_reader
from crs_tools.changes import form_attribute_types, form_reference_paths, common_form_attributes
assert compiled_graph.common_identity is native_identity.common_identity
assert compiled_graph.native_constant is native_constant
assert native_collections.native_identity is native_identity
assert native_external_functions.native_collections is native_collections
assert native_streams.module_source_path('Catalogs/A/Ext/ObjectModule.bsl') == ('Catalogs/A.xml', 'Ext/ObjectModule.bsl', None)
assert any(row['codec'] == 'Module' for row in native_streams.routes('Catalog').values())
assert native_asset_owners.metadata_structure.folder('ChartOfAccounts') == 'ChartsOfAccounts'
assert sys.path == before
assert not {'configuration_export', 'crs_tools.exports.configuration_export', 'legacy_constant_export', 'export_coverage',
            'compiled_graph', 'native_collections', 'native_streams', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_native_readers_load_without_the_reference_catalog(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader, native_object_profiles, native_resource_references
from crs_tools.metadata.forms import native_form_bindings, native_form_reader, native_form_roles
assert native_form_bindings.owners()
assert native_form_roles.omitted_form_properties is native_object_reader.omitted_form_properties
for marker, slots, expected in ((19, 18, ['AuxiliaryVariantForm']), (20, 19, ()), (19, 17, ()), (20, 18, ())):
    header = [native.atom(marker)] + [native.atom(0)] * (slots - 1)
    body = [native.atom(1), header] + [native.atom(0)] * 6
    assert native_object_profiles.omitted_form_properties('Report', body) == expected
assert native_object_reader.generated_layout is native_object_profiles.generated_layout
assert native_form_bindings.generated_layout is native_object_profiles.generated_layout
assert not {'crs_tools.changes', 'crs_tools.repository', 'crs_tools.compiler'} & sys.modules.keys()
from crs_tools.changes import metadata_targets, native_references, metadata_type_references, role_rights_native
from crs_tools.compiler import form_visual_settings
assert native_references.metadata_targets is metadata_targets
assert form_visual_settings.splice is native.splice
assert sys.path == before
assert not {'native_object_reader', 'native_references', 'native_form_roles', 'configuration_export', 'crs_tools.exports.configuration_export',
            'native_collections', 'compiled_graph', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_native_profiles_can_load_without_object_or_form_handlers(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import configuration_version
from crs_tools.metadata import native_configuration_reader, metadata_type_sets, native_object_profiles
from crs_tools.metadata.forms import native_form_profiles

assert configuration_version.reader is native_configuration_reader
assert metadata_type_sets.profile()
roles = native_form_profiles.role_profiles()['Report']['properties']
name = next(iter(roles))
layout = native_object_profiles.layout('Report')
assert layout['reference_values'][name]['path'] == roles[name]
layout['reference_values'].clear()
assert name in native_object_profiles.layout('Report')['reference_values']
assert sys.path == before
assert not {'_crs_path', 'native_configuration_reader', 'native_object_profiles', 'native_object_reader',
            'native_form_roles', 'metadata_type_sets', 'configuration_version', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_repository_protocol_and_onescript_entry_points(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        prefix = 'python:crs_tools.repository.'
        launchers = {'external_data', 'file_exchange'}
        for name in ('repository_metadata', 'metadata_context', 'repository_reply_tree',
                     'external_data', 'file_exchange', 'repository_connection', 'repository_user_rpc'):
            self.assertIn(prefix + name, self.current['modules'])
            if name in launchers:
                self.assertIn(('python:crs_onescript', prefix + name), imports)
            self.assertNotIn('python:' + name, self.current['modules'])
        for caller, callee in imports:
            if caller.startswith(prefix) or caller == prefix.rstrip('.'):
                self.assertTrue(callee.startswith((prefix, 'python:crs_tools.formats.',
                                                   'python:crs_tools.runtime.')), (caller, callee))
            self.assertNotIn(callee, {'python:external_data', 'python:file_exchange'}, caller)

    def test_protocol_reads_load_without_cache_or_change_planning(self):
        code = """
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.repository import repository_admin, repository_commit_rpc, repository_metadata, repository_objects
assert sys.path == before
assert not {'_crs_path', 'repository_cache', 'crs_tools.cache.repository_cache', 'repository_history', 'crs_tools.build.repository_history', 'crs_tools.changes',
            'repository_objects', 'repository_admin', 'repository_commit_rpc'} & sys.modules.keys()
assert repository_admin.TEMPLATE == Path(sys.argv[1]) / 'Макеты' / 'createDepot.txt'
assert repository_admin.TEMPLATE.read_text(encoding='ascii')
oid = '00000000-0000-0000-0000-000000000001'
info = f'<info><info><depotID value="{oid}"/></info></info>'
xml = f'<call_return xmlns="{repository_objects.NS}">{info}</call_return>'
assert repository_metadata.depot_identifiers(xml) == (oid, None)
assert repository_admin.checked_root(ET.fromstring(xml)).tag == repository_objects.Q + 'call_return'
for check, data in [
    (repository_metadata.depot_identifiers, xml.replace(info, info + info)),
    (repository_metadata.depot_identifiers, '<!DOCTYPE call_return>' + xml),
    (repository_admin.checked_root, ET.fromstring(xml.replace(info, '<call_exception value="ZmFpbA=="/>'))),
]:
    try:
        check(data)
    except ValueError:
        continue
    raise AssertionError(check.__name__)
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], cwd=ROOT.parent, check=True)

    def test_storage_is_independent_of_workspace_and_compilation(self):
        prefix = 'python:crs_tools.storage.'
        for name in ('cf_integrity', 'frozen_inputs', 'partial_snapshot', 'workspace_index', 'history_xml_cache'):
            self.assertIn(prefix + name, self.current['modules'])
            self.assertNotIn('python:' + name, self.current['modules'])
        for edge in self.current['imports']:
            if edge['caller'] == prefix.rstrip('.') or edge['caller'].startswith(prefix):
                self.assertTrue(edge['callee'].startswith((prefix, 'python:crs_tools.runtime.')), edge)

    def test_change_graph_uses_only_readers_formats_and_runtime(self):
        prefix = 'python:crs_tools.changes.'
        graph = ('packet_builder', 'direct_packet_graph', 'commit_graph_check')
        for name in graph:
            self.assertIn(prefix + name, self.current['modules'])
            self.assertNotIn('python:' + name, self.current['modules'])
        for edge in self.current['imports']:
            if edge['caller'] in {prefix + name for name in graph}:
                self.assertTrue(edge['callee'].startswith(('python:crs_tools.runtime.',
                                                          'python:crs_tools.metadata.',
                                                          'python:crs_tools.formats.'))
                                or edge['callee'] in {prefix + 'packet_builder',
                                                     'python:crs_tools.repository.metadata_context',
                                                     'python:crs_tools.repository.repository_metadata'}, edge)

    def test_change_graph_can_load_without_legacy_code(self):
        code = """
import sys
sys.path.insert(0,sys.argv[1])
before = list(sys.path)
from crs_tools.changes import commit_graph_check, direct_packet_graph, packet_builder
from crs_tools.metadata import metadata_structure
assert commit_graph_check.packet_builder.ObjectRecord is packet_builder.ObjectRecord
assert direct_packet_graph.object_profiles() is metadata_structure.object_profiles()
assert direct_packet_graph.policy('Создание', 'Catalog')['ВидОбъекта'] == 'Catalog'
assert sys.path == before
assert not {'packet_builder', 'direct_packet_graph', 'commit_graph_check', 'crs_tools.agent.cli',
            'compiled_graph', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache', 'native_object_profiles',
            'crs_tools.metadata.native_object_profiles',
            'crs_tools.repository.file_exchange', 'crs_tools.repository.repository_connection'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_compiler_helpers_depend_only_on_low_level_readers_and_runtime(self):
        prefix = 'python:crs_tools.compiler.'
        for name in ('common_attribute_references', 'export_xml', 'ibcmd_runtime', 'owner_type_links', 'form_visual_settings'):
            self.assertIn(prefix + name, self.current['modules'])
            self.assertNotIn('python:' + name, self.current['modules'])
        for edge in self.current['imports']:
            if edge['caller'].startswith(prefix):
                dependency = edge['callee']
                if (edge['caller'] in {prefix + 'form_visual_settings', prefix + 'form_standard_pictures'}
                        and dependency == 'python:crs_tools.metadata.forms.native_form_reader'):
                    continue
                self.assertTrue(dependency.startswith(('python:crs_tools.formats.', 'python:crs_tools.runtime.')), edge)

    def test_compiler_helpers_can_load_without_legacy_code(self):
        code = """
import sys
from xml.etree import ElementTree as ET
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.compiler import common_attribute_references as refs, export_xml, ibcmd_runtime, owner_type_links as links
from crs_tools.formats import native_metadata, xml_namespaces

oid = '00000001-1111-4111-8111-111111111111'
doc = (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><Catalog uuid="{oid}">'
       '<Properties><Name>Items</Name></Properties></Catalog></MetaDataObject>')
assert export_xml.metadata(doc) == ('Catalog', oid, 'Items')
assert refs.guid is export_xml.guid is native_metadata.guid
xml = ET.fromstring(f'<LinkByType xmlns:xr="{xml_namespaces.READABLE}">'
                    '<xr:DataPath>Object.Field</xr:DataPath><xr:LinkItem>+007</xr:LinkItem></LinkByType>')
target = (('Catalog', '00000002-1111-4111-8111-111111111111'), ('Attribute', oid))
link = links.local_link(links.xml_value(xml), {'Object.Field': target})
slot = native_metadata.Parser('{3,1,{0,' + oid + '},7}').documents()[0]
assert link.native_value() == links.native_value(slot) == ((oid,), 7)
assert sys.path == before
assert not {'common_attribute_references', 'export_xml', 'ibcmd_runtime', 'owner_type_links',
            'crs_tools.agent.cli', 'compiled_graph', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend', 'repository_cache', 'crs_tools.cache.repository_cache',
            'crs_tools.repository.file_exchange', 'crs_tools.repository.repository_connection'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_snapshot_and_catalog_readers_are_independent_of_launchers(self):
        imports = {(row['caller'], row['callee']) for row in self.current['imports']}
        catalog = 'python:crs_tools.metadata.metadata_classes'
        self.assertIn(('python:crs_tools.direct.read', catalog), imports)
        self.assertIn(('python:crs_onescript', catalog), imports)
        self.assertIn(('python:crs_onescript', 'python:crs_tools.runtime.serializer_cli'), imports)
        self.assertFalse(any(callee == 'python:metadata_classes' for _, callee in imports))
        self.assertNotIn('python:serialization_context', self.current['modules'])
        self.assertIn(('python:crs_tools.build.configuration_commit', 'python:crs_tools.changes.serialization_context'), imports)
        code = """
import sys
sys.path.insert(0, sys.argv[1])
before = list(sys.path)
from crs_tools.changes import serialization_context
from crs_tools.formats import commit_json
from crs_tools.metadata import metadata_classes
from crs_tools.runtime import serializer_cli
from crs_tools.workspace import rlm_delta
assert metadata_classes.s is serialization_context.s
assert sys.path == before
assert not {'_crs_path', 'metadata_classes', 'serialization_context', 'commit_json', 'serializer_cli',
            'rlm_delta', 'rlm_tools_bsl', 'crs_tools.workspace.rlm_workspace', 'crs_tools.agent.cli', 'ibcmd_backend', 'crs_tools.build.ibcmd_backend',
            'repository_cache', 'crs_tools.cache.repository_cache', 'configuration_commit', 'crs_tools.build.configuration_commit'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_package_utilities_are_importable_without_flat_modules(self):
        code = """
import sys
sys.path.insert(0,sys.argv[1])
before = list(sys.path)
from crs_tools.storage import cf_integrity, frozen_inputs, partial_snapshot, workspace_index, history_xml_cache
assert partial_snapshot.frozen_file is frozen_inputs.frozen_file
assert not {'cf_integrity', 'frozen_inputs', 'partial_snapshot', 'workspace_index', 'history_xml_cache',
            'repository_cache', 'crs_tools.cache.repository_cache', 'crs_tools.agent.workspace', 'partial_baseline', 'partial_workspace', 'crs_tools.workspace.partial_workspace', 'crs_tools.exports.partial_baseline', 'crs_tools.repository'} & sys.modules.keys()
from crs_tools.repository import external_data, file_exchange, metadata_context, repository_metadata
from crs_tools.repository import repository_connection, repository_reply_tree, repository_user_rpc
assert repository_user_rpc.RepositorySession is repository_connection.RepositorySession
assert repository_connection.RepositoryHTTPError is repository_user_rpc.RepositoryHTTPError is file_exchange.RepositoryHTTPError
assert external_data.repository_metadata is metadata_context.repository_metadata is repository_metadata
assert not {'_crs_path', 'serializer_cli', 'crs_tools.runtime.serializer_cli', 'external_data', 'file_exchange', 'metadata_context',
            'repository_connection', 'repository_reply_tree', 'repository_metadata',
            'repository_user_rpc', 'repository_objects', 'configuration_commit', 'crs_tools.build.configuration_commit'} & sys.modules.keys()
from crs_tools.workspace import timing
from crs_tools.workspace.tasks import module_merge
from crs_tools.workspace.maintenance import usage
from crs_tools.formats import cf_records, native_storage_file, schema_content
from crs_tools.formats import xml_namespaces, xml_qnames, xml_type_text
from crs_tools.runtime import platform_profiles, tool_version
from crs_tools.metadata import metadata_structure, metadata_identifiers, native_tabular, native_inline
from crs_tools.metadata.forms import native_form_profiles
assert metadata_identifiers.class_id('Configuration')
assert 'Catalog' in metadata_structure.deletion_parents('CatalogForm')
assert native_form_profiles.owner_kind('CatalogForm') == 'Catalog'
assert native_tabular.layout('Document')['attribute_collection_id']
assert not {'metadata_structure', 'metadata_identifiers', 'native_form_profiles',
            'native_inline', 'native_tabular'} & sys.modules.keys()
assert sys.path == before
assert not {'crs_tools.agent.cli','workspace_timing','agent_module_merge','workspace_usage',
            'repository_baseline', 'crs_tools.workspace.repository_baseline','ibcmd_backend', 'crs_tools.build.ibcmd_backend','crs_tools.workspace.sync'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')],
                       cwd=ROOT.parent, check=True)

    def test_monitoring_does_not_load_sync_or_cli(self):
        code = """
import sys
sys.path.insert(0,sys.argv[1])
from crs_tools.workspace import sync_progress
assert not {'crs_tools.agent.cli', 'crs_tools.workspace.sync', 'crs_tools.workspace.repository_baseline',
            'crs_tools.workspace.rlm_workspace'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], cwd=ROOT.parent, check=True)

    def test_adapter_and_cli_share_the_package_timer(self):
        code = """
import sys
sys.path.insert(0,sys.argv[1])
from crs_tools.workspace import repository_baseline
from crs_tools.formats import cf_records, native_metadata
from crs_tools.runtime import resource_limits
from crs_tools.workspace import timing
from crs_tools.workspace import sync as agent_sync
assert repository_baseline.timed is agent_sync.timed is timing.stage
assert repository_baseline.limits is cf_records.limits is native_metadata.limits is resource_limits
assert repository_baseline.s is cf_records.s is native_metadata
assert not {'workspace_timing', 'resource_limits', 'cf_records', 'native_metadata'} & sys.modules.keys()
assert sys.path.count(sys.argv[1]) == 1
def run():
    with agent_sync.timed('workspace'):
        with repository_baseline.timed('baseline'):
            return {}
assert set(timing.profile(run)['timings']['stages_seconds']) == {'workspace','baseline','other'}
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ROOT / 'src')], cwd=ROOT.parent, check=True)

    def test_history_digest_only_covers_package_sources_and_profiles(self):
        from crs_tools.storage import history_xml_cache
        with TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / 'crs_tools' / 'export'
            package.mkdir(parents=True)
            with patch.object(history_xml_cache, '__file__', str(root / 'crs_tools' / 'storage' / 'history_xml_cache.py')):
                digest = history_xml_cache.exporter_digest
                values = [digest()]
                for path in (package / 'new.py', package / 'profile.json'):
                    path.write_bytes(b'one')
                    values.append(digest())
                    path.write_bytes(b'two')
                    values.append(digest())
                self.assertEqual(len(values), len(set(values)))
                (root / 'unrelated.json').write_bytes(b'other')
                (package / 'ignored.pyc').write_bytes(b'bytecode')
                self.assertEqual(digest(), values[-1])

    def test_readers_do_not_import_packet_builders_or_xml_converters(self):
        dependencies = self.current['imports']
        for name, allowed in [('crs_tools.runtime.resource_limits', set()),
                              ('crs_tools.formats.cf_records', {'python:crs_tools.formats.cf_container', 'python:crs_tools.formats.native_metadata', 'python:crs_tools.runtime.resource_limits'}),
                              ('crs_tools.formats.native_metadata', {'python:crs_tools.runtime.resource_limits'}),
                              ('crs_tools.metadata.native_resource_references', {'python:crs_tools.formats.native_metadata', 'python:crs_tools.metadata.metadata_identifiers', 'python:crs_tools.metadata.forms.native_form_reader'}),
                              ('crs_tools.metadata.forms.native_form_reader', {'python:crs_tools.formats.native_metadata', 'python:crs_tools.metadata.forms.native_form_profiles',
                                                      'python:crs_tools.metadata.forms.native_form_bindings', 'python:crs_tools.metadata.native_tabular',
                                                      'python:crs_tools.metadata.metadata_type_sets'}),
                              ('crs_tools.repository.metadata_context', {'python:crs_tools.formats.native_metadata', 'python:crs_tools.runtime.resource_limits',
                                                    'python:crs_tools.repository.repository_metadata'}),
                              ('crs_tools.formats.xml_namespaces', set())]:
            actual = {edge['callee'] for edge in dependencies if edge['caller'] == 'python:' + name}
            self.assertLessEqual(actual, allowed)
        forbidden = {'python:object_creation_serializer', 'python:configuration_serializer',
                     'python:crs_tools.changes.packet_builder'}
        for name in ['crs_tools.metadata.native_configuration_reader', 'crs_tools.changes.xml_compare', 'inline_attribute_xml', 'crs_tools.metadata.native_object_reader']:
            actual = {edge['callee'] for edge in dependencies if edge['caller'] == 'python:' + name}
            self.assertFalse(actual & forbidden, (name, actual & forbidden))

    def test_onescript_to_python_bridge_is_included(self):
        edges = self.current['calls']
        targets = {edge['callee'] for edge in edges
                   if edge['caller'] == 'onescript:CRSToolsСериализаторОбъектаХранилища'
                   and 'JSON CLI' in edge['functions']}
        self.assertEqual(targets, {'python:crs_onescript'})
        imports = {edge['callee'] for edge in self.current['imports']
                   if edge['caller'] == 'python:crs_onescript'}
        self.assertIn('python:crs_tools.direct.client_preparation', imports)
        self.assertIn('python:crs_tools.direct.package', imports)
        self.assertTrue(all(key.startswith('python:crs_tools.') for key in imports))

    def test_onescript_operation_names_match_the_fixed_handlers(self):
        bridge = ROOT / 'src' / 'Модули' / 'CRSToolsСериализаторОбъектаХранилища.os'
        code = bridge.read_text(encoding='utf-8-sig')
        self.assertNotIn('"Сериализация"', code)
        operations = set(re.findall(r'(?:ВыполнитьPython|КомандаPython)\(.*?ПутьPython, "([a-z_]+)"', code))
        script = ROOT / 'tools' / 'crs_onescript.py'
        spec = importlib.util.spec_from_file_location('onescript_dispatch', script)
        dispatch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dispatch)
        self.assertEqual(len(operations), 16)
        self.assertIn('client_preparation', operations)
        for name in operations - {'client_preparation'}:
            with self.subTest(operation=name):
                self.assertTrue(callable(dispatch.handler(name)))
        with self.assertRaisesRegex(ValueError, 'Unknown OneScript operation'):
            dispatch.handler('../agent/cli.py')
        self.assertIn('tools/crs_onescript.py', (ROOT / 'packagedef').read_text(encoding='utf-8-sig'))

    def test_onescript_bridge_rejects_old_script_names(self):
        script = ROOT / 'tools' / 'crs_onescript.py'
        with TemporaryDirectory() as folder:
            response = Path(folder) / 'result.json'
            done = subprocess.run([sys.executable, '-I', '-B', str(script), 'metadata_classes.py',
                                   'request.json', str(response)], cwd=folder, capture_output=True, timeout=30)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn(b'Unknown OneScript operation', done.stderr)
            self.assertFalse(response.exists())


if __name__ == '__main__':
    unittest.main()
