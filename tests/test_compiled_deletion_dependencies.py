"""Deletion type identities come from the whole source CF, not class layouts."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

from test_plan_predefined_references import plan_stage
from crs_tools.changes import compiled_dependencies
from crs_tools.metadata import compiled_graph
from crs_tools.changes import external_dependencies as dependencies
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as s


class CompiledDeletionDependenciesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved = json.loads((Path(__file__).parent / 'fixtures' / 'compiled_plan_predefined_references.json').read_text(encoding='utf-8'))
        cls.fixture = json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))

    def setup_case(self):
        case = next(row for row in self.fixture['cases'] if row['kind']=='ChartOfCalculationTypes')
        source, target, request = plan_stage(self.fixture, case)
        objects = metadata_context.context_objects(request['context'])
        oid = self.fixture['form_id']; name = oid+'.0'; docs = objects[oid]; a = s.atom
        docs[0][11] = [a(1), a(name, True), a(s.ZERO)]
        metadata = s.text_bytes(docs); body = s.compress(source.image[oid]); stream = s.compress(source.image[name])
        digest = lambda value: a(hashlib.sha1(value).hexdigest(), True)
        storage = s.storage([metadata, body, stream], s.text_bytes([[a(0), a(1), a(oid),
            digest(metadata), digest(body), a(1), a(name, True), digest(stream)]]))
        request.update(storage=base64.b64encode(storage).decode(), snapshots={})
        return case, source, target, request, objects

    def test_form_reference_to_deleted_unprofiled_class_is_rejected(self):
        case, source, target, request, objects = self.setup_case()
        available={kind:layout for kind,layout in dependencies.profiles.profiles().items() if kind!=case['kind']}
        oid = self.fixture['form_id']; name = oid+'.0'
        changed = {oid: (objects[oid], target.image[oid], ((name, s.compress(target.image[name])),))}
        # A missing class profile can no longer silently disable validation.
        without_index = {key: value for key, value in request.items() if key!='_source_types'}
        with mock.patch.object(dependencies.profiles,'profiles',return_value=available):
            with self.assertRaisesRegex(ValueError, 'requires a bound source CF index'):
                dependencies.validate(without_index, objects, {case['id']}, {case['id']}, changed)
            with self.assertRaisesRegex(ValueError, 'external stream references deleted metadata'):
                dependencies.validate(request, objects, {case['id']}, {case['id']}, changed)

    def test_cleared_form_reference_allows_the_same_deletion(self):
        case, source, _, request, objects = self.setup_case()
        oid = self.fixture['form_id']; name = oid+'.0'
        changed = {oid: (objects[oid], source.image[oid], ((name, s.compress(source.image[name])),))}
        dependencies.validate(request, objects, {case['id']}, {case['id']}, changed)

    def test_complete_deletion_checks_retained_body_without_a_graph_edge_or_stream(self):
        case, source, _, request, objects = self.setup_case()
        oid = next(key for key, docs in objects.items()
                   if key != case['id'] and not dependencies.watched(docs[0])
                   and case['id'] not in s.metadata_relations(docs[0][14]))
        objects = {oid: objects[oid], case['id']: objects[case['id']]}
        deleted_type, owner = source.reference('cfg:' + case['kind'] + 'Ref.' + case['name'])
        self.assertEqual(owner, case['id'])
        typed = ('{"Pattern",{"#",'+deleted_type.upper()+'}}').encode('ascii')
        with tempfile.TemporaryDirectory() as area:
            path = Path(area) / 'final.cf'
            cf_records.write_cf(path, {'root': b'', 'version': b'', 'versions': b'', oid: typed})
            with cf_records.open_compiler_image(path) as image:
                with self.assertRaisesRegex(ValueError, 'Final native body type references deleted metadata: '+oid):
                    dependencies.validate(request, objects, {owner}, {owner}, {}, compiled_image=image)
                self.assertEqual(set(image.sizes), {oid})

        text_only = ('{"Pattern",{"S"},"'+deleted_type+'",'+deleted_type+'}').encode('ascii')
        dependencies.validate(request, objects, {owner}, {owner}, {}, compiled_image={oid: text_only})
        changed = {oid: (objects[oid], text_only, ())}
        dependencies.validate(request, objects, {owner}, {owner}, changed, compiled_image={oid: typed})
        with self.assertRaisesRegex(ValueError, deleted_type):
            changed[oid] = (objects[oid], typed, ())
            dependencies.validate(request, objects, {owner}, {owner}, changed, compiled_image={})

    def test_complete_addressed_snapshot_proves_the_same_references_without_version_storage(self):
        for clear in (False,True):
            with self.subTest(clear=clear):
                case,source,target,request,objects=self.setup_case();oid=self.fixture['form_id'];name=oid+'.0'
                request['snapshots']={oid:request.pop('storage')};image=source.image if clear else target.image
                changed={oid:(objects[oid],image[oid],((name,s.compress(image[name])),))}
                if clear:dependencies.validate(request,objects,{case['id']},{case['id']},changed)
                else:
                    with self.assertRaisesRegex(ValueError,'external stream references deleted metadata'):
                        dependencies.validate(request,objects,{case['id']},{case['id']},changed)

    def test_missing_watched_snapshot_does_not_disable_deletion_validation(self):
        case,source,_,request,objects=self.setup_case();request.pop('storage');request['snapshots']={}
        with self.assertRaisesRegex(ValueError,'complete current snapshots or version storage'):
            dependencies.validate(request,objects,{case['id']},{case['id']},{})

    def test_file_version_validates_each_watcher_before_reading_the_next(self):
        from crs_tools.formats.native_storage_file import write

        _,source,_,_,objects=self.setup_case()
        first=self.fixture['form_id']
        second='99999999-9999-4999-8999-999999999999'
        watchers={first,second}
        a=s.atom
        manifest=[a(0),a(2)]
        payloads=[]
        for oid in sorted(watchers,reverse=True):
            docs=copy.deepcopy(objects[first])
            name=oid+'.0'
            docs[0][1]=a(oid)
            docs[0][11]=[a(1),a(name,True),a(s.ZERO)]
            objects[oid]=docs
            body=s.compress(source.image[first])
            raw=s.compress(source.image[first+'.0'])
            metadata=s.text_bytes(docs)
            digest=lambda value:a(hashlib.sha1(value).hexdigest(),True)
            manifest.extend((a(oid),digest(metadata),digest(body),a(1),a(name,True),digest(raw)))
            payloads.extend((metadata,body,raw))
        inventory={oid:dict(kind='CommonForm') for oid in watchers}
        index=SimpleNamespace(inventory=inventory,facts=mock.Mock())
        events=[]
        read=dependencies.external_data.iter_native
        examine=dependencies.stream_references

        def track_read(*args,**kwargs):
            for row in read(*args,**kwargs):
                events.append(('read',row[0]))
                yield row

        def track_examination(kind,oid,*args,**kwargs):
            events.append(('check',oid))
            return examine(kind,oid,*args,**kwargs)

        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'version.bin'
            write(path,payloads,s.text_bytes([manifest]))
            request=dict(_source_types=index,storage_file=str(path),platform='8.5.1.1529')
            with mock.patch.object(dependencies.external_data,'iter_native',side_effect=track_read), \
                 mock.patch.object(dependencies,'stream_references',side_effect=track_examination), \
                 mock.patch.object(dependencies.native_asset_owners,'style_reference_owners',wraps=dependencies.native_asset_owners.style_reference_owners) as styles:
                dependencies.validate_streams(request,objects,watchers,set(),{})
                styles.assert_called_once()
            absent='88888888-8888-4888-8888-888888888888'
            objects[absent]=copy.deepcopy(objects[first])
            with mock.patch.object(dependencies.external_data,'iter_native',side_effect=AssertionError('Read before inventory check')):
                with self.assertRaisesRegex(ValueError,'Object missing'):
                    dependencies.validate_streams(request,objects,watchers|{absent},set(),{})
        self.assertEqual(events,[entry for oid in sorted(watchers) for entry in (('read',oid),('check',oid))])

    def test_form_companions_do_not_block_or_bypass_deletion_checks(self):
        for clear in (False,True):
            with self.subTest(clear=clear):
                case,source,target,request,objects=self.setup_case()
                oid=self.fixture['form_id'];name=oid+'.0';help_name=oid+'.1'
                docs=copy.deepcopy(objects[oid]);docs[0][11][0]=s.atom(2)
                docs[0][11].extend([s.atom(help_name,True),s.atom(s.ZERO)])
                image=source.image if clear else target.image
                # UUID text in help is user content; the form interface remains checked.
                changed={oid:(docs,image[oid],((name,s.compress(image[name])),
                    (help_name,s.compress(case['id'].encode()))))}
                if clear:
                    dependencies.validate(request,objects,{case['id']},{case['id']},changed)
                else:
                    with self.assertRaisesRegex(ValueError,'external stream references deleted metadata'):
                        dependencies.validate(request,objects,{case['id']},{case['id']},changed)

    def test_removed_object_expands_to_all_its_proven_features_and_generated_ids(self):
        case, source, _, _, _ = self.setup_case()
        with mock.patch.object(dependencies.profiles, 'layout', side_effect=AssertionError('class profile requested')):
            result = dependencies.compiled_targets(source, {case['id']}, {case['id']})
        facts = source.facts(case['id'])
        self.assertEqual(result, {case['id'], *facts.features, *facts.generated})

    def test_inline_types_are_selected_by_declared_feature_ownership(self):
        _, source, _, _, _ = self.setup_case()
        oid, record, owner, expected = next((oid, record, owner, values)
            for oid, record in source.inventory.items()
            for owner, values in compiled_dependencies.generated_owners(record).items()
            if owner!=oid and values)
        with mock.patch.object(dependencies.profiles, 'layout', side_effect=AssertionError('class profile requested')):
            result = dependencies.compiled_targets(source, set(), {owner})
        self.assertEqual(result, {owner, *expected})
        self.assertTrue(expected<=source.facts(oid).generated)

    def test_cf_identity_must_be_proven_before_its_generated_ids_are_used(self):
        case, source, _, _, _ = self.setup_case()
        declared = next(iter(compiled_graph.generated(source.inventory[case['id']])))
        source.image[case['id']] = source.image[case['id']].replace(declared.encode(), b'99999999-9999-4999-8999-999999999999')
        with self.assertRaisesRegex(ValueError, 'absent from compiled CF'):
            dependencies.compiled_targets(source, {case['id']}, {case['id']})

    def test_missing_deleted_source_identity_is_an_error(self):
        _, source, _, _, _ = self.setup_case()
        with self.assertRaisesRegex(ValueError, 'absent from bound source CF'):
            dependencies.compiled_targets(source, {'99999999-9999-4999-8999-999999999999'}, set())


if __name__ == '__main__':
    unittest.main()
