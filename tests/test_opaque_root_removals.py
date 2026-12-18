"""An opaque deletion never confuses outgoing references with owned types."""
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.formats import native_metadata as native
from crs_tools.changes import opaque_root_removals as removals


class OpaqueRootRemovalTests(unittest.TestCase):
    def test_managed_form_body_has_no_generated_types_and_requires_the_real_owner(self):
        oid,owner=(str(uuid.uuid4()) for _ in range(2));a=native.atom
        common=[a(3),[a(1),a(0),a(oid)],a('Selection',True)]
        record=[a(14),common,a(0),a(1),[a(0)],a(0)]
        data={'objects':{oid:dict(class_id=ids.class_id('CatalogForm'),parent_id=owner,entries=[oid,oid+'.0']),
                         owner:dict(class_id=ids.class_id('Catalog'),parent_id=native.ZERO)}}
        def prove():
            image={oid:native.text_bytes([[a(1),[a(0),record],a(0)]])}
            return removals.prove(data,image,{oid},'8.5.1.1529')[oid]

        self.assertEqual(prove()['generated'],[])
        record[3]=a(0)
        with self.assertRaisesRegex(ValueError,'verified managed form header'):prove()
        record[3]=a(1);data['objects'][owner]['class_id']=ids.class_id('Document')
        with self.assertRaisesRegex(ValueError,'managed form owner'):prove()

    def test_filter_criterion_owns_its_generated_pairs_and_not_its_pattern_type(self):
        oid,root,reference=(str(uuid.uuid4()) for _ in range(3))
        owned=sorted(str(uuid.uuid4()) for _ in range(4))
        a=native.atom
        common=[a(3),[a(1),a(0),a(oid)],a('Selection',True)]
        fields=[a(14),*map(a,owned),[a(2),common,[a('Pattern',True),[a('#',True),a(reference)]]],*[a(0)]*7]
        body=[a(1),fields,a(0)]
        data={'objects':{oid:dict(class_id=ids.class_id('FilterCriterion'),parent_id=root)}}
        image={oid:native.text_bytes([body])}
        proof=removals.prove(data,image,{oid},'8.5.1.1529')[oid]
        self.assertEqual(proof['generated'],owned)
        self.assertNotIn(reference,proof['generated'])
        self.assertEqual(proof['name'],'Selection')
        fields[0]=a(13)
        with self.assertRaisesRegex(ValueError,'Unsupported opaque FilterCriterion deletion layout'):
            removals.prove(data,{oid:native.text_bytes([body])},{oid},'8.5.1.1529')
