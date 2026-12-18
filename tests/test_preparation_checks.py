"""Boundary checks shared across local preparation routes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.changes import extension_member_types
from crs_tools.changes import module_commit
from crs_tools.build import partial_records
from crs_tools.changes import partial_dependencies
from crs_tools.build import partial_artifact
from crs_tools.changes import predefined_rebinding
from crs_tools.runtime import resource_limits
from crs_tools.formats import xml_namespaces


class PreparationChecks(unittest.TestCase):
    def test_module_limit_counts_bom_before_decoding(self):
        with resource_limits.scope(dict(module_bytes=4)):
            self.assertEqual(module_commit.addressed_text(b'\xef\xbb\xbfA'),'A')
            with self.assertRaisesRegex(ValueError,'exceeds module_bytes'):
                module_commit.addressed_text(b'\xef\xbb\xbfAB')
            with self.assertRaisesRegex(ValueError,'NUL'):
                module_commit.addressed_text(b'A\0')

    def test_adopted_type_expansion_only_when_requested(self):
        extension_member_types.verify_type_expansion(None,'8.3.19.1')
        extension_member_types.verify_type_expansion([],'8.3.20.1')
        with self.assertRaisesRegex(ValueError,'8.3.20'):
            extension_member_types.verify_type_expansion([],'8.3.19.1')

    def test_declaration_policy_and_route_message(self):
        for convert in (str,str.encode):
            xml_namespaces.check_declarations(convert('<x/>'),'invalid')
            xml_namespaces.check_declarations(convert('<!ENTITY x>'),'invalid',forbid_entities=False)
            for tag in ('<!doctype x>', '<!EnTiTy x>'):
                with self.assertRaisesRegex(ValueError,'^route message$'):
                    xml_namespaces.check_declarations(convert(tag),'route message')
            with self.assertRaisesRegex(ValueError,'^doctype$'):
                xml_namespaces.check_declarations(convert('<!DOCTYPE x>'),'doctype',forbid_entities=False)

    def test_resource_donor_checks_canonical_identity(self):
        oid='aaaaaaaa-1111-4111-8111-111111111111'
        raw=('{2,'+oid+'}').encode()
        cf_records.require_resource_root(raw,oid)
        for other in (oid.upper(),oid.replace('a','b')):
            with self.assertRaisesRegex(ValueError,'another configuration root'):
                cf_records.require_resource_root(raw,other)

    def test_verified_subset_requires_each_retarget(self):
        proof=dict(streams={'a':1,'b':2},bodies={'c':['ref'],'d':[]})
        predefined_rebinding.verify_retargets(proof,{'a':1},{'c':['ref']})
        with self.assertRaisesRegex(ValueError,'resource retargeting'):
            predefined_rebinding.verify_retargets(proof,{'z':1},{})
        with self.assertRaisesRegex(ValueError,'body retargeting'):
            predefined_rebinding.verify_retargets(proof,{}, {'c':['wrong']})

    def test_destination_separates_cache_and_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            cache,working=root/'cache',root/'work'
            check=partial_records.compilation_destination
            self.assertEqual(check(root/'out',cache,working),root/'out')
            with self.assertRaisesRegex(ValueError,'must be new'):
                check(root,cache,working)
            for out in (cache,cache/'out',working,working/'out'):
                with self.assertRaisesRegex(ValueError,'overlaps'):
                    check(out,cache,working)

    def test_inventory_returns_checked_fingerprints_and_service_records(self):
        records=({'a':'digest'},{'root':b'raw'})
        with mock.patch.object(cf_records,'record_fingerprints',return_value=records) as scan:
            self.assertEqual(partial_records.source_inventory('source',{'entries':{'a':{}}}),records)
            scan.assert_called_once_with('source')
            with self.assertRaisesRegex(ValueError,'inventory differs'):
                partial_records.source_inventory('source',{'entries':{'b':{}}})

    def test_dependent_forms_check_source_version(self):
        state=dict(objects={'a':{'version':1}})
        watchers=['a.0','a.1']
        check=partial_dependencies.verified_form_owners
        self.assertEqual(check(watchers,state['objects'],state),{'a'})
        with self.assertRaisesRegex(ValueError,'differs from partial source: a'):
            check(watchers,{'a':{'version':2}},state)

    def test_review_checks_both_lists(self):
        check=partial_artifact.reviewed_resources
        self.assertEqual(check({}),([],[]))
        self.assertEqual(check(dict(supplied_resource_records=['r'],compiled_information_index_records=['i'])),
                         (['r'],['i']))
        for key,message in [('supplied_resource_records','supplied resource'),
                            ('compiled_information_index_records','compiled additional index')]:
            for invalid in ('a',[None]):
                with self.assertRaisesRegex(ValueError,message):
                    check({key:invalid})
