"""Whole-CF differences identify bodies, arbitrary streams and dependencies."""
import sys,unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes.compiled_image import Delta
from crs_tools.formats import native_metadata as s
from unittest import mock

A='11111111-1111-4111-8111-111111111111'
B='22222222-2222-4222-8222-222222222222'


class CompiledImageTests(unittest.TestCase):
    def test_new_changed_deleted_streams_are_discovered_without_a_module_table(self):
        before={A:b'body',A+'.unknown':b'old',A+'.obsolete':b'removed',B:b'dependent',B+'.0':b'unchanged'}
        after={A:b'body',A+'.unknown':b'new',A+'.added':b'added',B:b'rebuilt dependent',B+'.0':b'unchanged'}
        delta=Delta(before,after,{A,B},{A,B},{})
        self.assertEqual(set(delta.objects),{A,B})
        self.assertFalse(delta.objects[A].body_changed)
        self.assertEqual(delta.objects[A].added_streams,(A+'.added',))
        self.assertEqual(delta.objects[A].removed_streams,(A+'.obsolete',))
        self.assertEqual(delta.objects[A].changed_streams,(A+'.unknown',))
        self.assertTrue(delta.objects[B].body_changed)

    def test_creation_and_complete_deletion_include_all_streams(self):
        delta=Delta({A:b'old',A+'.1':b'old stream'},{B:b'new',B+'.arbitrary':b'new stream'},{A},{B},{})
        self.assertEqual(delta.objects[A].operation,'delete');self.assertEqual(delta.objects[B].operation,'create')
        with self.assertRaisesRegex(ValueError,'retains records'):
            Delta({A:b'old'},{A+'.1':b'orphan'},{A},set(),{})

    def test_structural_guards_cover_feature_owned_and_explicit_records(self):
        feature_stream = B+'.3'
        explicit_stream = 'external-payload'
        metadata = [s.atom(0) for _ in range(17)]
        metadata[1] = s.atom(A)
        metadata[11] = [s.atom(1), s.atom(explicit_stream, True), s.atom(s.ZERO)]
        metadata[13] = [s.atom(1), s.atom(B)]
        for name in (feature_stream, explicit_stream):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, 'Deleted native object retains records'):
                    Delta({A:b'old', name:b'data'}, {name:b'data'}, {A}, set(), {A:[metadata]})
                with self.assertRaisesRegex(ValueError, 'New native object already has source records'):
                    Delta({name:b'data'}, {A:b'new', name:b'data'}, set(), {A}, {A:[metadata]})

    def test_batch_replacement_does_not_iterate_each_full_catalog_for_every_changed_owner(self):
        from uuid import UUID

        class CountedImage(dict):
            iterations = 0

            def __iter__(self):
                self.iterations += 1
                return super().__iter__()

        retained = {str(UUID(int=i)):b'kept' for i in range(1, 401)}
        deleted = {str(UUID(int=i)):b'old' for i in range(401, 421)}
        created = {str(UUID(int=i)):b'new' for i in range(421, 441)}
        before = CountedImage({**retained, **deleted, **{oid+'.0':b'old module' for oid in deleted}})
        after = CountedImage({**retained, **created, **{oid+'.0':b'new module' for oid in created}})

        delta = Delta(before, after, retained.keys() | deleted.keys(), retained.keys() | created.keys(), {})

        self.assertLessEqual(before.iterations, 2)
        self.assertLessEqual(after.iterations, 2)
        self.assertEqual(delta.objects.keys(), deleted.keys() | created.keys())
        for oid in deleted:
            self.assertEqual(delta.objects[oid].removed_streams, (oid+'.0',))
        for oid in created:
            self.assertEqual(delta.objects[oid].added_streams, (oid+'.0',))

    def test_known_external_names_have_explicit_ownership_and_unknown_records_fail(self):
        metadata=[s.atom(0) for _ in range(17)];metadata[1]=s.atom(A);metadata[13]=[s.atom(0)]
        metadata[11]=[s.atom(1),s.atom('external-payload',True),s.atom(s.ZERO)]
        delta=Delta({A:b'body','external-payload':b'old'},{A:b'body','external-payload':b'new'},{A},{A},{A:[metadata]})
        self.assertEqual(delta.objects[A].changed_streams,('external-payload',))
        with self.assertRaisesRegex(ValueError,'Unclassified'):
            Delta({A:b'body'},{A:b'body','unowned-record':b'data'},{A},{A},{})

    def test_new_stream_of_declared_root_feature_belongs_to_configuration(self):
        metadata=[s.atom(0) for _ in range(17)];metadata[1]=s.atom(A)
        metadata[11]=[s.atom(0)];metadata[13]=[s.atom(1),s.atom(B)]
        delta=Delta({A:b'body'},{A:b'body',B+'.7':b'session module'},{A},{A},{A:[metadata]})
        self.assertEqual(delta.objects[A].added_streams,(B+'.7',))
        self.assertEqual(delta.records[B+'.7'],A)

    def test_service_version_list_is_not_an_object_but_cf_identity_cannot_change(self):
        delta=Delta({A:b'body','versions':b'old'},{A:b'body','versions':b'new'},{A},{A},{})
        self.assertFalse(delta.objects)
        with self.assertRaisesRegex(ValueError,'identity/format'):
            Delta({A:b'body','root':b'configuration'},{A:b'body','root':b'other'},{A},{A},{})

    def test_new_inline_feature_stream_uses_verified_target_ownership(self):
        index=mock.Mock();index.owner_for_feature.return_value=A
        before={A:b'old'};after={A:b'new',B+'.2':b'command module'}
        delta=Delta(before,after,{A},{A},{},target_index=index)
        self.assertEqual(delta.objects[A].added_streams,(B+'.2',))
        self.assertEqual(delta.records[B+'.2'],A)
        index.owner_for_feature.assert_called_once_with(B)

    def test_target_feature_cannot_explain_an_unknown_source_record(self):
        index=mock.Mock();index.owner_for_feature.return_value=A
        before={A:b'old',B+'.2':b'foreign source'}
        with self.assertRaisesRegex(ValueError,'Unclassified'):
            Delta(before,{A:b'new',B+'.2':b'new module'},{A},{A},{},target_index=index)
        index.owner_for_feature.assert_not_called()

    def test_unknown_and_unproved_target_feature_still_fail(self):
        for result in (None,ValueError('Unproved feature'),B):
            index=mock.Mock()
            if isinstance(result,Exception):index.owner_for_feature.side_effect=result
            else:index.owner_for_feature.return_value=result
            with self.subTest(result=result),self.assertRaises(ValueError):
                Delta({A:b'old'},{A:b'new',B+'.2':b'foreign module'},{A},{A},{},target_index=index)


if __name__=='__main__':unittest.main()
