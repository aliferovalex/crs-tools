"""Preserve verified whole native groups without writing application values."""
import base64,copy,json,sys,unittest,zlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import native_collections as collections
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import metadata_identifiers as ids
from test_configuration_root import body,OID,CHILD,OTHER,CLASS


class NativeCollectionTests(unittest.TestCase):
    def test_scoped_root_projection_changes_only_the_registration_row(self):
        source=native.text_bytes(body(children=(CHILD,OTHER),version='Source'))
        projected=collections.project_root_members(source,OID,'8.5.1.1529',{OID,OTHER})
        self.assertEqual(projected,native.text_bytes(body(children=(OTHER,),version='Source')))
        self.assertEqual(collections.project_root_members(source,OID,'8.5.1.1529',{OID,CHILD,OTHER}),source)

    def test_restore_members_keeps_compiled_properties_and_checks_projection(self):
        source=native.text_bytes(body(children=(CHILD,),version='Source'))
        candidate=native.text_bytes(body(children=(OTHER,),version='Target'))
        plan={CLASS:dict(before=[CHILD],after=[OTHER,CHILD],omitted={CHILD:'Opaque'})}
        expected={CHILD:CLASS}
        result,proof=collections.restore_members(source,candidate,OID,'Configuration','8.5.1.1529',expected,plan)
        self.assertEqual(proof[CLASS]['carried'],[CHILD])
        self.assertEqual(result,native.text_bytes(body(children=(OTHER,CHILD),version='Target')))
        self.assertEqual(collections.restore_members(source,result,OID,'Configuration','8.5.1.1529',expected,plan,reviewing=True),(result,proof))
        with self.assertRaisesRegex(ValueError,'requested UUID order'):
            collections.restore_members(source,candidate,OID,'Configuration','8.5.1.1529',expected,plan,reviewing=True)

    def test_transplant_merges_source_uuid_with_the_compiled_projection(self):
        new='9d53fa40-1368-4a99-bf2a-49fcb0aca5bc'
        source=native.text_bytes(body(children=(CHILD,OTHER)))
        candidate=native.text_bytes(body(children=(OTHER,new),version='Temporary'))
        ownership={CHILD:CLASS,OTHER:CLASS};requested={CLASS:[OTHER,CHILD,new]};carried={CLASS:[CHILD]}
        result,proof=collections.transplant_root(source,candidate,OID,'8.5.1.1529',ownership,requested,carried=carried)
        self.assertEqual(collections.groups(result,OID,'Configuration','8.5.1.1529')[1],requested)
        self.assertEqual(proof[CLASS]['carried'],[CHILD])
        self.assertEqual(collections.verify_root_transplant(source,result,OID,'8.5.1.1529',ownership,requested,carried=carried),proof)

        tampered=result.replace(CHILD.encode(),b'"'+CHILD.encode()+b'"')
        with self.assertRaisesRegex(ValueError,'Carried root UUID bytes differ'):
            collections.verify_root_transplant(source,tampered,OID,'8.5.1.1529',ownership,requested,carried=carried)
        with self.assertRaisesRegex(ValueError,'absent from its source'):
            collections.transplant_root(source,candidate,OID,'8.5.1.1529',ownership,requested,carried={CLASS:[new]})
        wrong=native.text_bytes(body(children=(new,OTHER)))
        with self.assertRaisesRegex(ValueError,'requested UUID order'):
            collections.transplant_root(source,wrong,OID,'8.5.1.1529',ownership,requested,carried=carried)

    def test_transplant_accepts_an_empty_compiled_projection_for_opaque_positions(self):
        source=native.text_bytes(body(children=(CHILD,OTHER)))
        candidate=native.text_bytes(body(children=()))
        ownership={CHILD:CLASS,OTHER:CLASS};requested={CLASS:[OTHER,CHILD]};carried={CLASS:[OTHER,CHILD]}
        result,proof=collections.transplant_root(source,candidate,OID,'8.5.1.1529',ownership,requested,carried=carried)
        self.assertEqual(collections.groups(result,OID,'Configuration','8.5.1.1529')[1],requested)
        self.assertEqual(collections.verify_root_transplant(source,result,OID,'8.5.1.1529',ownership,requested,carried=carried),proof)

    def test_transplant_edits_only_the_requested_slot_and_is_reversible(self):
        cls=ids.class_id('Constant');constant='55555555-5555-4555-8555-555555555555'
        prior=body();prior[0][-1].append([native.atom(cls),native.atom(1),native.atom(constant)])
        source=b'\xef\xbb\xbf'+native.text_bytes(prior).removeprefix(b'\xef\xbb\xbf')
        candidate=native.text_bytes(body(children=(OTHER,CHILD),version='Временная версия'))
        expected={CHILD:CLASS,constant:cls};plan={CLASS:[OTHER,CHILD]}

        result,proof=collections.transplant_root(source,candidate,OID,'8.5.1.1529',expected,plan)
        old,_,source_nodes=collections.groups(source,OID,'Configuration','8.5.1.1529')
        compiled,_,target_nodes=collections.groups(candidate,OID,'Configuration','8.5.1.1529')
        left=source_nodes[CLASS];right=target_nodes[CLASS]
        self.assertEqual(result,b'\xef\xbb\xbf'+(old[:left.start]+compiled[right.start:right.end]+old[left.end:]).encode())
        self.assertEqual(proof[CLASS]['count'],2)
        self.assertEqual(collections.verify_root_transplant(source,result,OID,'8.5.1.1529',expected,plan),proof)

        restored,_=collections.transplant_root(result,source,OID,'8.5.1.1529',{**expected,OTHER:CLASS},{CLASS:[CHILD]})
        self.assertEqual(restored,source)
        with self.assertRaisesRegex(ValueError,'^Root bytes outside approved native fields differ from source$'):
            tampered=result.replace(cls.encode()+b',1',cls.encode()+b',\n1')
            self.assertNotEqual(tampered,result)
            collections.verify_root_transplant(source,tampered,OID,'8.5.1.1529',expected,plan)

    def test_reorder_validates_both_orders_and_preserves_other_native_bytes(self):
        source=native.text_bytes(body(children=(CHILD,OTHER),version='Source'))
        candidate=native.text_bytes(body(children=(OTHER,CHILD),version='Compiled'))
        expected={CHILD:CLASS,OTHER:CLASS};orders={CLASS:([CHILD,OTHER],[OTHER,CHILD])}
        args=(OID,'Configuration','8.5.1.1529',expected,orders)
        result=collections.reorder(source,candidate,*args)
        self.assertEqual(result,native.text_bytes(body(children=(OTHER,CHILD),version='Source')))
        self.assertEqual(collections.reorder(source,result,*args,reviewing=True),result)
        with self.assertRaisesRegex(ValueError,'outside the verified collections'):
            collections.reorder(source,candidate,*args,reviewing=True)
        with self.assertRaisesRegex(ValueError,'source native collection'):
            collections.reorder(result,candidate,*args)
        with self.assertRaisesRegex(ValueError,'requested UUID order'):
            collections.reorder(source,source,*args)

    def test_transplant_rejects_unverified_inventory_order_slots_and_class_changes(self):
        cls=ids.class_id('Constant')
        source=native.text_bytes(body());candidate=native.text_bytes(body(children=(CHILD,OTHER)))
        for expected,plan,message in (
            ({},{CLASS:[CHILD,OTHER]},'coherent child ownership'),
            ({CHILD:CLASS},{CLASS:[OTHER,CHILD]},'requested UUID order'),
            ({CHILD:CLASS},{cls:[]},'lacks a requested stored collection slot'),
        ):
            with self.subTest(plan=plan),self.assertRaisesRegex(ValueError,message):
                collections.transplant_root(source,candidate,OID,'8.5.1.1529',expected,plan)
        prior=body();prior[0][-1].append([native.atom(cls),native.atom(0)])
        target=body(children=());target[0][-1].append([native.atom(cls),native.atom(1),native.atom(CHILD)])
        with self.assertRaisesRegex(ValueError,'cannot change class'):
            collections.transplant_root(native.text_bytes(prior),native.text_bytes(target),OID,'8.5.1.1529',{CHILD:CLASS},
                                        {CLASS:[],cls:[CHILD]})

    def test_changed_catalog_group_and_preserved_constant_group_are_independent(self):
        cls=ids.class_id('Constant');left=body();right=body(children=(CHILD,OTHER))
        constant='55555555-5555-4555-8555-555555555555'
        left[0][-1].append([native.atom(cls),native.atom(1),native.atom(constant)])
        right[0][-1].append([native.atom(cls),native.atom(0)])
        source=native.text_bytes(left);compiled=native.text_bytes(right);expected={CHILD:CLASS,constant:cls}
        result,proof=collections.preserve(source,compiled,OID,'Configuration','8.5.1.1529',expected,classes={cls})
        _,groups,_=collections.groups(result,OID,'Configuration','8.5.1.1529')
        self.assertEqual(groups[CLASS],[CHILD,OTHER]);self.assertEqual(groups[cls],[constant])
        self.assertEqual(set(proof),{cls})
        self.assertEqual(collections.verify(source,result,OID,'Configuration','8.5.1.1529',expected,classes={cls}),proof)
        with self.assertRaisesRegex(ValueError,'coherent child ownership'):
            collections.preserve(source,compiled,OID,'Configuration','8.5.1.1529',{constant:cls},classes={cls})

    def preserve(self,left,right,expected=None):
        return collections.preserve(left,right,OID,'Configuration','8.5.1.1529',
            {CHILD:CLASS} if expected is None else expected)

    def test_exact_source_group_bytes_and_other_compiled_bytes_are_retained(self):
        left=native.text_bytes(body()).replace(CLASS.encode()+b',1',CLASS.encode()+b',\n 1')
        right=b'\xef\xbb\xbf'+native.text_bytes(body(children=(),version='Новое, "значение"')).removeprefix(b'\xef\xbb\xbf')
        result,proof=self.preserve(left,right)
        old,_,nodes=collections.groups(left,OID,'Configuration','8.5.1.1529')
        new,_,candidate=collections.groups(right,OID,'Configuration','8.5.1.1529')
        group=nodes[CLASS];slot=candidate[CLASS]
        expected=new[:slot.start]+old[group.start:group.end]+new[slot.end:]
        self.assertEqual(result,b'\xef\xbb\xbf'+expected.encode('utf-8'))
        self.assertEqual(proof[CLASS]['count'],1)
        self.assertEqual(collections.verify(left,result,OID,'Configuration','8.5.1.1529',{CHILD:CLASS}),proof)

    def test_wrong_source_ownership_and_invented_candidate_child_are_rejected(self):
        left=native.text_bytes(body())
        for target,expected in [(body(),{}),(body(),{OTHER:CLASS}),(body(children=(OTHER,)),{CHILD:CLASS})]:
            with self.subTest(expected=expected),self.assertRaises(ValueError):
                self.preserve(left,native.text_bytes(target),expected)

    def test_missing_slot_duplicate_class_and_bad_count_are_rejected(self):
        left=native.text_bytes(body());missing=body();missing[0][-1]=[]
        duplicate=body();duplicate[0][-1].append(copy.deepcopy(duplicate[0][-1][0]))
        bad=body();bad[0][-1][0][1]=native.atom(2)
        for target in (missing,duplicate,bad,body(children=(CHILD,CHILD))):
            with self.subTest(target=target),self.assertRaises(ValueError):self.preserve(left,native.text_bytes(target))

    def test_verify_rejects_semantically_equal_reformatted_source_group(self):
        source=native.text_bytes(body());target=source.replace(CLASS.encode()+b',1',CLASS.encode()+b',\n1')
        self.assertNotEqual(source,target)
        with self.assertRaisesRegex(ValueError,'bytes differ'):
            collections.verify(source,target,OID,'Configuration','8.5.1.1529',{CHILD:CLASS})

    def test_wrong_native_owner_is_rejected(self):
        source=native.text_bytes(body());target=source.replace(OID.encode(),OTHER.encode())
        with self.assertRaisesRegex(ValueError,'UUID'):self.preserve(source,target)

    def test_catalog_collections_survive_pruning_with_inline_property_changes(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/compiled_attribute_types.json').read_text())
        stages=json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))['stages']
        source=stages['before']['owner'].encode();target=stages['reference']['owner'].encode()
        from xml.etree import ElementTree as E
        oid=E.fromstring(stages['before']['owner_xml'])[0].get('uuid')
        text,rows,nodes=collections.groups(target,oid,'Catalog','8.5.1.1529')
        expected={child:cls for cls,children in rows.items() for child in children}
        self.assertTrue(expected,'Fixture must contain separately stored children')
        for cls,node in sorted(nodes.items(),key=lambda pair:pair[1].start,reverse=True):
            text=text[:node.start]+'{'+cls+',0}'+text[node.end:]
        pruned=text.encode()
        result,proof=collections.preserve(source,pruned,oid,'Catalog','8.5.1.1529',expected)
        self.assertEqual(native.render(native.Parser(result.decode('utf-8-sig')).documents()),
                         native.render(native.Parser(target.decode('utf-8-sig')).documents()))
        self.assertEqual(collections.verify(source,result,oid,'Catalog','8.5.1.1529',expected),proof)


if __name__=='__main__':unittest.main()
