"""Form routing is reusable only on the verified view of one preparation."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import partial_baseline as baseline
from crs_tools.changes import partial_form_files as forms
from crs_tools.changes import partial_resource_files as resources
from crs_tools.cache import repository_cache


class FormMapTests(unittest.TestCase):
    declaration = 'CommonForms/Example.xml'
    layout = 'CommonForms/Example/Ext/Form.xml'
    module = 'CommonForms/Example/Ext/Form/Module.bsl'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'baselines' / uuid.uuid4().hex
        self.xml = self.folder / 'xml'
        self.xml.mkdir(parents=True)
        owner = str(uuid.uuid4())
        self.record = owner + '.0'
        identity = dict(repository_id='repo', repository_version='1', root_id=str(uuid.uuid4()),
                        cache_generation=uuid.uuid4().hex, cf_sha256='0'*64)
        data = dict(identity,
            objects={owner: dict(definition=dict(kind='CommonForm', path=self.declaration))},
            entries={self.record: dict(owner_id=owner, status='supported', outputs=[self.layout, self.module])},
            files={path: dict(owner_ids=[owner]) for path in (self.declaration, self.layout, self.module)})
        coverage = self.folder / 'coverage.json'
        baseline.json_file(coverage, data)
        marker = dict(schema=1, baseline_id=self.folder.name,
                      coverage_sha256=repository_cache.digest(coverage.read_bytes()))
        baseline.json_file(self.xml / baseline.MARKER, marker)
        self.manifest = dict(identity, **marker)

    def test_only_verified_view_is_shared_and_submitted_paths_are_checked_each_time(self):
        with baseline.preparation_coverage(), mock.patch.object(
                forms.native_owner_paths, '_build_form_modules', wraps=forms.native_owner_paths._build_form_modules) as build:
            data = baseline.verify(self.folder, self.manifest)
            forms.modules(data).clear()
            view = resources.resolve(data, self.xml, {}, target_routes={}, allow_unknown=True)
            self.assertIsNot(view['files'], data['files'])
            self.assertEqual(forms.unmaterialized_modules(data, {self.declaration, self.layout}), [self.module])
            self.assertEqual(forms.unmaterialized_modules(data, set(data['files'])), [])
            self.assertEqual(build.call_count, 1)
            moved = resources.resolve(data, self.xml, {}, target_routes={}, allow_unknown=True,
                                      renamed_paths={self.module: 'CommonForms/New/Ext/Form/Module.bsl'})
            self.assertNotIn(self.module, moved['files'])
            self.assertEqual(build.call_count, 2)
            self.assertEqual(forms.modules(dict(data, entries={})), {})
            self.assertIn(self.module, forms.modules(data))
            self.assertEqual(build.call_count, 3)

    def test_second_owner_in_derived_view_still_reports_ambiguous_path(self):
        with baseline.preparation_coverage():
            data = baseline.verify(self.folder, self.manifest)
            self.assertIn(self.module, forms.modules(data))
            owner = str(uuid.uuid4())
            form_class = next(cls for (parent, cls), kind in forms.native_owner_paths.stored_kinds().items()
                              if parent == 'Configuration' and kind == 'CommonForm')
            opaque = dict(definition=None, parent_id=data['root_id'], class_id=form_class)
            stream = dict(owner_id=owner, status='supported', outputs=[self.layout])
            view = dict(data, objects={**data['objects'], owner: opaque},
                        entries={**data['entries'], owner+'.0': stream},
                        files={**data['files'], self.layout: dict(owner_ids=[owner])})
            with self.assertRaisesRegex(ValueError, 'Ambiguous partial form module path'):
                forms.modules(view)
            self.assertEqual(forms.modules(data)[self.module][1], self.record)

    def test_nested_and_successive_preparations_have_private_maps(self):
        with mock.patch.object(forms.native_owner_paths, '_build_form_modules', wraps=forms.native_owner_paths._build_form_modules) as build:
            with baseline.preparation_coverage():
                outer = baseline.verify(self.folder, self.manifest)
                forms.modules(outer)
                with baseline.preparation_coverage():
                    forms.modules(baseline.verify(self.folder, self.manifest))
                forms.modules(baseline.verify(self.folder, self.manifest))
                self.assertEqual(build.call_count, 2)
            forms.modules(outer)
            with baseline.preparation_coverage():
                forms.modules(baseline.verify(self.folder, self.manifest))
            self.assertEqual(build.call_count, 4)
