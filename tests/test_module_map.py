"""Keep the architecture map current and low-level readers independent."""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory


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
        self.assertEqual(inventory, expected | {'tools/crs.py', 'tools/crs_mcp.py'})
        edges = {(row['caller'], row['callee']) for row in data['calls']}
        self.assertIn(('python:agent_cli', 'python:agent_sync'), edges)
        self.assertIn(('python:agent_sync', 'python:environment_snapshot'), edges)
        for stage in ('environment_sources', 'cf_retention', 'xml_retention', 'rlm_workspace'):
            self.assertIn(('python:agent_sync', 'python:' + stage), edges)
        self.assertIn(('python:environment_export', 'python:extension_refresh'), edges)
        self.assertIn(('python:environment_export', 'python:repository_baseline'), edges)
        self.assertIn(('python:commit_execution', 'python:repository_cache'), edges)
        self.assertIn(('python:repository_cache', 'python:cf_records'), edges)
        imports = {(row['caller'], row['callee']) for row in data['imports']}
        for caller in ('environment_export', 'commit_execution', 'repository_baseline', 'repository_cache'):
            self.assertNotIn(('python:' + caller, 'python:agent_preparation'), imports)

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

    def test_readers_do_not_import_packet_builders_or_xml_converters(self):
        dependencies = self.current['imports']
        for name, allowed in [('resource_limits', set()),
                              ('cf_records', {'python:cf_container', 'python:native_metadata', 'python:resource_limits'}),
                              ('native_metadata', {'python:resource_limits'}),
                              ('native_resource_references', {'python:native_metadata', 'python:metadata_identifiers', 'python:native_form_reader'}),
                              ('native_form_reader', {'python:native_metadata', 'python:native_form_profiles',
                                                      'python:native_form_bindings', 'python:native_tabular',
                                                      'python:metadata_context', 'python:metadata_type_sets'}),
                              ('metadata_context', {'python:native_metadata', 'python:resource_limits',
                                                    'python:repository_metadata'}),
                              ('xml_namespaces', set())]:
            actual = {edge['callee'] for edge in dependencies if edge['caller'] == 'python:' + name}
            self.assertLessEqual(actual, allowed)
        forbidden = {'python:object_creation_serializer', 'python:configuration_serializer',
                     'python:packet_builder'}
        for name in ['native_configuration_reader', 'xml_compare', 'inline_attribute_xml', 'native_object_reader']:
            actual = {edge['callee'] for edge in dependencies if edge['caller'] == 'python:' + name}
            self.assertFalse(actual & forbidden, (name, actual & forbidden))

    def test_onescript_to_python_bridge_is_included(self):
        edges = self.current['calls']
        targets = {edge['callee'] for edge in edges
                   if edge['caller'] == 'onescript:CRSToolsСериализаторОбъектаХранилища'
                   and 'JSON CLI' in edge['functions']}
        self.assertTrue({'python:configuration_export', 'python:configuration_commit', 'python:external_data', 'python:metadata_classes'}.issubset(targets))
        self.assertNotIn('python:native_metadata', targets)


if __name__ == '__main__':
    unittest.main()
