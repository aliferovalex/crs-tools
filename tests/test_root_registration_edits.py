"""Plans are anchored to the native slot order and coherent object inventory."""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import native_metadata as native
from crs_tools.changes import root_registration_edits as registrations
from test_configuration_root import body,CHILD,CLASS,OID,OTHER


class RootRegistrationEditTests(unittest.TestCase):
    def setUp(self):
        self.source=Path('source.cf');self.platform='8.5.1.1529'
        self.data=dict(root_id=OID,objects={OID:dict(parent_id=native.ZERO,definition=None),
            CHILD:dict(parent_id=OID,class_id=CLASS)})
        image={OID:native.text_bytes(body())}
        reader=mock.patch.object(registrations.cf_records,'read_records',return_value=image)
        reader.start();self.addCleanup(reader.stop)

    def read(self,left,right):
        value=dict(schema=1,collections=dict(Catalog=dict(before=left,after=right)))
        return registrations.read(self.data,self.source,self.platform,json.dumps(value).encode())

    def test_new_edit_returns_ordered_collection_and_already_applied_is_noop(self):
        template=registrations.template(self.data,self.source,self.platform)
        self.assertEqual(template['collections']['Catalog'],dict(before=[CHILD],after=[CHILD]))
        changes=self.read([CHILD],[OTHER,CHILD])
        self.assertEqual(registrations.replacements(changes.collections),{CLASS:[OTHER,CHILD]})
        self.assertIsNone(self.read([CHILD,OTHER],[CHILD]))

    def test_stale_order_invalid_uuid_and_duplicate_member_fail(self):
        for left,right,message in (
            ([OTHER],[OTHER,CHILD],'Root collection changed'),
            ([CHILD],[CHILD,CHILD],'Invalid or duplicate root child'),
            ([CHILD],[None],'Invalid or duplicate root child'),
        ):
            with self.subTest(left=left,right=right),self.assertRaisesRegex(ValueError,message):
                self.read(left,right)

    def test_native_slot_inventory_is_checked_even_for_noop(self):
        self.data['objects'][OTHER]=dict(parent_id=OID,class_id=CLASS)
        with self.assertRaisesRegex(ValueError,'coherent child ownership'):
            self.read([CHILD],[CHILD])

    def test_available_root_must_use_whole_xml(self):
        self.data['objects'][OID]['definition']={'path':'Configuration.xml'}
        with self.assertRaisesRegex(ValueError,'Use Configuration.xml'):
            self.read([CHILD],[OTHER])

    def test_rename_checks_native_opaque_names_and_current_position(self):
        from test_repository_cache import docs
        self.data['objects'][CHILD]['definition']=dict(name='CatalogOld')
        self.data['objects'][OTHER]=dict(parent_id=OID,class_id=CLASS,definition=None)
        def record(oid,name):
            return native.text_bytes([[native.atom(3),[native.atom(1),native.atom(0),native.atom(oid)],native.atom(name,True)]])
        bodies={OID:native.text_bytes(body(children=(CHILD,OTHER))),
                CHILD:record(CHILD,'CatalogOld'),OTHER:record(OTHER,'CatalogHidden')}
        targets={CHILD:dict(before=dict(name='CatalogOld'),after=dict(name='cataloghidden'))}
        with mock.patch.object(registrations.cf_records,'read_records',side_effect=lambda _,ids:{oid:bodies[oid] for oid in ids}):
            with self.assertRaisesRegex(ValueError,'Root member name collides'):
                registrations.prove_renames(self.data,self.source,self.platform,targets,{},{})
            targets[CHILD]['after']['name']='CatalogRenamed'
            proof=registrations.prove_renames(self.data,self.source,self.platform,targets,{},{})
        self.assertEqual(proof[CHILD],dict(class_id=CLASS,position=0,before='CatalogOld',after='CatalogRenamed'))
        read=mock.Mock(side_effect=lambda ids:{oid:bodies[oid] for oid in ids})
        with mock.patch.object(registrations.cf_records,'read_records',side_effect=AssertionError('No source CF')):
            self.assertEqual(registrations.prove_renames(self.data,None,self.platform,targets,{},{},read_source=read),proof)
            targets[CHILD]['after']['name']='cataloghidden'
            with self.assertRaisesRegex(ValueError,'Root member name collides'):
                registrations.prove_renames(self.data,None,self.platform,targets,{},{},read_source=read)
        self.assertEqual(read.call_args_list,[mock.call({OID}),mock.call({CHILD,OTHER})]*2)
        current={oid:docs(oid,OID) for oid in (CHILD,OTHER)}
        for position,(oid,name) in enumerate(((CHILD,'CatalogOld'),(OTHER,'CatalogHidden'))):
            row=current[oid][0];row[2]=native.atom(CLASS);row[9]=native.atom(name,True);row[10]=native.atom(position)
        registrations.verify_renames(self.data,proof,current,{},{})
        current[OTHER][0][9]=native.atom('CATALOGRENAMED',True)
        with self.assertRaisesRegex(ValueError,'Root member name collides'):
            registrations.verify_renames(self.data,proof,current,{},{})
        current[CHILD][0][10]=native.atom(1)
        with self.assertRaisesRegex(ValueError,'differs from the current source context'):
            registrations.verify_renames(self.data,proof,current,{},{})
