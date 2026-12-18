"""Dependency discovery reads managed bundles without interpreting UI properties."""
import sys,unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.changes import external_dependencies
from crs_tools.formats import native_metadata as native
from crs_tools.changes import metadata_references
from crs_tools.changes import native_references


class FormBundleTests(unittest.TestCase):
    def test_supported_bundle_revisions_do_not_require_one_inner_ui_layout(self):
        oid='11111111-1111-4111-8111-111111111111'
        code='22222222-2222-4222-8222-222222222222'
        for revision in ('3','4'):
            raw=('{'+revision+',{97,{'+oid+'}},"// '+code+'",{0}}').encode()
            self.assertEqual(external_dependencies.stream_ids('CatalogForm',b'',raw),{oid})
            with self.assertRaisesRegex(ValueError,'interface layout'):forms.interface(raw)

    def test_malformed_or_unknown_bundle_is_rejected(self):
        for raw in (b'{5,{59},""}',b'{4,59,""}',b'{4,{59},0}',b'{4,{59}}',b'{4,{59},""}{0}'):
            with self.assertRaises(ValueError):forms.bundle(raw)

    def test_native_empty_interface_slot_does_not_hide_links_or_relax_metadata(self):
        oid='11111111-1111-4111-8111-111111111111';code='22222222-2222-4222-8222-222222222222'
        raw=('{4,{59,{0,0,0,0},0,,60,{'+oid+'}},"// '+code+'",{0}}').encode()
        with self.assertRaisesRegex(ValueError,'Invalid serialization token'):native.Parser(raw.decode()).documents()
        self.assertEqual(external_dependencies.stream_ids('ReportForm',b'',raw),{oid})

    def test_empty_fields_do_not_replace_the_required_quoted_module_or_validation(self):
        for raw in (b'{4,{59},,""}',b'{4,{59,,},"truncated}',b'{4,{59,,},""}junk',b'{4,{59,,},""'):
            with self.assertRaises(ValueError):forms.bundle(raw)
        raw=('{4,'+'{'*129+',,0'+'}'*129+',""}').encode()
        with self.assertRaisesRegex(ValueError,'nesting limit'):forms.bundle(raw)

    def test_attribute_table_validation_is_independent_of_the_ui_header(self):
        for revision in ('3','4'):
            for header in ('38','49','59'):
                raw=('{'+revision+',{'+header+'},"",{4,0},{0},{0},{0},{0},{0},{0}}').encode()
                self.assertEqual(forms.attribute_entries(forms.interface(raw)),[])
            for table in ('{4,1}','{4,-1}','{4,1,{9}}','{3,0}'):
                raw=('{'+revision+',{49},"",'+table+',{0},{0},{0},{0},{0},{0}}').encode()
                with self.assertRaisesRegex(ValueError,'attribute'):forms.interface(raw)

    def test_source_relation_reconciliation_does_not_require_the_old_ui_layout(self):
        parent='11111111-1111-4111-8111-111111111111';owner='22222222-2222-4222-8222-222222222222'
        generated='33333333-3333-4333-8333-333333333333';opaque='44444444-4444-4444-8444-444444444444'
        xml='<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21"/>'
        index=mock.Mock();index.owner_for_generated.side_effect=lambda value:owner if value==generated else None
        index.object_ids_required.return_value=set();request=dict(_source_types=index)
        with mock.patch.object(native_references,'catalog',return_value=SimpleNamespace(request=request)):
            for revision in ('3','4'):
                raw=('{'+revision+',{97,{'+generated+'}},"// '+opaque+'",{0}}').encode()
                result=metadata_references.form_relations(xml,request,parent,{parent:1,owner:1,opaque:0},raw)
                self.assertEqual(native.metadata_relations(result),{parent:1,opaque:0})
        self.assertNotIn(mock.call(opaque),index.owner_for_generated.call_args_list)

    def test_compact_revision_four_requires_the_same_attribute_table(self):
        raw=b'{4,{50},"",{4,0},{0,0},{0,0},{0}}'
        self.assertEqual(forms.attribute_entries(forms.interface(raw)),[])
        with self.assertRaisesRegex(ValueError,'interface layout'):
            forms.interface(raw.replace(b'{4,',b'{3,',1))
        with self.assertRaisesRegex(ValueError,'attribute table'):
            forms.interface(raw.replace(b'{4,0}',b'{5,0}'))


if __name__=='__main__':unittest.main()
