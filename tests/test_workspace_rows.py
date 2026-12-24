"""An empty candidate set is not proof of a complete workspace selection."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from crs_tools.exports import partial_rows as rows
from crs_tools.formats.xml_qnames import MD
from crs_tools.changes import partial_cf


class SingleConversionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.target = Path(temp.name)
        self.oid = '19ca61c0-198c-466f-a972-3056b7a99830'
        self.path = 'CommonModules/Example.xml'
        self.declarations = {self.oid: dict(kind='CommonModule', name='Example', path=self.path)}
        definition = self.target / self.path
        definition.parent.mkdir()
        definition.write_bytes((
            f'<MetaDataObject xmlns="{MD[1:-1]}"><CommonModule uuid="{self.oid}">'
            '<Properties><Name>Example</Name></Properties></CommonModule></MetaDataObject>').encode())
        self.inventory = dict(scope='scoped', candidate_set_complete=True, expected=1,
                              emitted=1, missing=0, entries=[dict(uuid=self.oid, expected_path=self.path,
                                                                emitted_path=self.path, reason=None)])
        self.assets = dict(schema_version=2, scope='scoped', status='complete', candidate_set_complete=True,
                           expected=0, emitted=0, missing=0, opaque=0, opaque_property_count=0,
                           affected_assets=[], reasons={})
        self.table = dict(table='Config', metadata_root_inventory=self.inventory, source_assets=self.assets,
                          module_text_rows=0, metadata_xml_rows=1, source_asset_rows=0)

    def verify(self, paths):
        return rows._verify(dict(tables=[self.table]), self.target, self.declarations,
                            paths, {}, {}, {}, {self.oid})

    def test_complete_zero_does_not_cover_missing_module(self):
        self.assertIsNone(self.verify({'CommonModules/Example/Ext/Module.bsl': self.oid + '.0'}))

    def test_form_help_diagnostic_requires_exact_retained_stream_and_zero_missing(self):
        key = self.oid+'.1'
        code = 'source_asset.discovery.form_help_decoder_failed'
        issue = dict(code=code, classification='source_asset_candidate_missing', table='Config',
                     source_row_id=key)
        self.assets.update(status='unknown', candidate_set_complete=False, expected=1, emitted=1,
                           affected_assets=[issue], reasons={code:1})
        self.table.update(source_asset_rows=1)
        args = (self.table, {self.oid:self.path}, {key:key}, set(), set())
        self.assertFalse(rows._coverage(*args))
        self.assertFalse(rows._coverage(*args, retained_help=self.oid+'.0'))
        self.assertTrue(rows._coverage(*args, retained_help=key))
        self.assets.update(expected=2, missing=1)
        self.assertFalse(rows._coverage(*args, retained_help=key))

    def test_identity_diagnostics_and_extra_files(self):
        paths = {self.path: self.oid}
        self.assertEqual(self.verify(paths)[self.path], (self.target/self.path).read_bytes())
        with patch.dict(self.inventory['entries'][0], uuid='another'):
            self.assertIsNone(self.verify(paths))
        with patch.dict(self.assets, opaque_property_count=1):
            self.assertIsNone(self.verify(paths))
        with patch.dict(self.assets, candidate_set_complete=False):
            self.assertIsNone(self.verify(paths))
        (self.target / 'extra.xml').write_bytes(b'<Extra/>')
        self.assertIsNone(self.verify(paths))

    def test_proven_predefined_exception_is_bound_to_stream_and_counts(self):
        key = self.oid + '.7'
        code = 'source_asset.discovery.predefined_data_decoder_failed'
        item = dict(classification='source_asset_candidate_missing', code=code, table='Config', source_row_id=key)
        self.assets.update(status='unknown', candidate_set_complete=False, expected=1, emitted=1,
                           reasons={code: 1}, affected_assets=[item])
        self.table['source_asset_rows'] = 1

        def approved():
            return rows._coverage(self.table, {self.oid: self.path},
                                  {'Ext/Predefined.xml': key}, {key}, set())
        self.assertTrue(approved())
        with patch.dict(item, source_row_id=self.oid):
            self.assertFalse(approved())
        with patch.dict(self.assets, missing=1):
            self.assertFalse(approved())
        with patch.dict(self.assets, affected_assets=[item, item]):
            self.assertFalse(approved())

    def test_only_missing_xml_providers_use_native_registration(self):
        objects = {self.oid: dict(parent_id='root', definition=None)}
        data = dict(root_id='root', objects=objects)
        paths = {(('Catalog', 'Missing'),)}
        with patch.object(partial_cf, 'provider_paths', return_value=paths), \
                patch.object(rows.native_owner_paths, 'registered_names',
                             return_value={'Catalog.Missing': dict(owner_id=self.oid)}) as lookup:
            self.assertEqual(partial_cf.xml_providers(data, [b'xml']), set())
            lookup.assert_not_called()
            self.assertEqual(partial_cf.xml_providers(data, [b'xml'], read=object(), platform='8.3.27'),
                             {self.oid})
            self.assertEqual(lookup.call_args.args[3], {'Catalog.Missing'})
