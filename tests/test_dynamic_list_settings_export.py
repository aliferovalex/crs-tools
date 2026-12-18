"""Verify that a real exporter can read a checked dynamic list storage assignment."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from xml.etree import ElementTree as E

import test_shared_assignment_renames as shared
from test_settings_storage import Q
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.workspace import repository_baseline
from crs_tools.exports import root_prefix_projection


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class DynamicListSettingsExportTests(unittest.TestCase):
    def test_native_dynamic_storage_and_name_prefix_keep_original_export_index(self):
        helper = shared.SharedAssignmentRenameTests()
        self.addCleanup(helper.doCleanups)
        model, _ = helper.complete_rename(change_consumers=False)
        storage_name = 'RenamedSharedSettings'
        reference = f'SettingsStorage.{storage_name}'
        target_xml = model.working/f'SettingsStorages/{storage_name}.xml'
        identity = E.fromstring(target_xml.read_bytes())[0].get('uuid')
        platform, root = model.state['platform'], model.root
        prior = model.image[root]
        text = prior.decode('utf-8-sig')
        docs = native.Parser(text).documents()
        assignment = native_configuration_reader.dynamic_list_settings_storage_field(docs, root, platform)
        _, prefix, _ = root_prefix_projection.fields(prior, root, platform)
        self.assertEqual(native.val(assignment), native.ZERO)
        body = splice(prior, text,
            [(assignment.start, assignment.end, identity), (prefix.start, prefix.end, '"Scoped"')])
        image = dict(model.image, **{root: body})
        published = model.cache.publish(image, model.state)
        _, source = model.cache.load_state()
        before = sha256(source.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as name, ibcmd_backend.Compiler({'compiler': {
                'backend': 'ibcmd', 'executable': model.executable, 'base_cf': source}}) as compiler:
            target = Path(name)
            report = compiler.export_configuration(source, target, platform, indexed=True)
            root_row, = [row for row in report['export']['storage']['entries'] if row['logical_key'] == root]
            self.assertEqual(root_row['outputs'], ['Configuration.xml'])
            self.assertEqual(root_row['disposition'], 'supported')
            self.assertEqual(Path(report['input']), source.resolve())
            declaration = (target/'Configuration.xml').read_bytes()
            props = E.fromstring(declaration)[0].find(Q+'Properties')
            self.assertEqual(props.findtext(Q+'DynamicListsUserSettingsStorage'), reference)
            self.assertEqual(props.findtext(Q+'NamePrefix'), 'Scoped')
            self.assertEqual(props.findtext(Q+'FormDataSettingsStorage'), 'SettingsStorage.RenamedSharedFormSettings')
            index = (target/'.ibcmd/index.tsv').read_text(encoding='utf-8').splitlines()
            self.assertEqual(index[1], 'base\t'+before)
            self.assertIn(f'{sha256(declaration).hexdigest()}\t{root}\t0.0\tConfiguration.xml', index)
            self.assertEqual(cf_records.read_records(source,{root})[root],body)

        for allow_partial in (False, True):
            with self.subTest(allow_partial=allow_partial):
                result = repository_baseline.initialize(dict(cache_directory=str(model.cache.directory),
                    generation=published['generation'], executable=model.executable, allow_partial=allow_partial))
                config = Path(result['baseline_directory'])/'Configuration.xml'
                self.assertEqual(E.fromstring(config.read_bytes())[0].findtext(
                    Q+'Properties/'+Q+'DynamicListsUserSettingsStorage'), reference)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), before)

        with tempfile.TemporaryDirectory() as name:
            foreign = Path(name)/'foreign.cf'
            wrong = splice(prior, text, [(assignment.start, assignment.end, str(uuid4()))])
            cf_records.replace_records(source, foreign, {root: wrong}, file_backed=True)
            with self.assertRaisesRegex(ValueError, 'outside the native SettingsStorage collection'):
                root_prefix_projection.export_body(foreign, platform)
