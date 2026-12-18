"""Schema availability is distinct from verified native write coverage."""
import importlib.util, shutil, subprocess, sys, unittest
from pathlib import Path
from xml.etree import ElementTree as ET
root=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'src'))
from crs_tools.metadata import metadata_structure as structure
from crs_tools.metadata import metadata_identifiers
from crs_tools.exports import object_view_context
spec=importlib.util.spec_from_file_location('schema_map_builder',root/'tools'/'build_metadata_structure.py')
builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)


class MetadataStructureTests(unittest.TestCase):
    def test_builder_uses_the_same_collection_profiles(self):
        classes = structure.classes()
        fields = ('xml_name', 'item_type', 'storage')
        source = {key: {'xml_name': key, 'collections': [
            {field: row[field] for field in fields} for row in obj['collections']
        ]} for key, obj in classes.items()}
        actual = builder.enrich(source, root / 'src' / 'crs_tools' / 'metadata')
        def collection(items, kind, name):
            return next(row for row in items[kind]['collections'] if row['xml_name'] == name)
        expected = collection(classes, 'Enum', 'EnumValue')['native']
        current = collection(actual, 'Enum', 'EnumValue')['native']
        for field in ('path', 'status', 'collection_id'):
            self.assertEqual(current[field], expected[field])
        for kind in ('Catalog', 'Document'):
            self.assertEqual(actual[kind]['native_identity_path'], classes[kind]['native_identity_path'])
            self.assertEqual(actual[kind]['class_id'], classes[kind]['class_id'])
        tabular = actual['TabularSection']['collections'][0]['owner_native_profiles']
        from crs_tools.metadata import native_tabular
        self.assertCountEqual(tabular, native_tabular.kinds())
        for owner, profile in tabular.items():
            self.assertEqual(profile['collection_id'], native_tabular.layout(owner)['attribute_collection_id'])
        for owner, profile in classes['TabularSection']['collections'][0]['owner_native_profiles'].items():
            self.assertEqual(tabular[owner], profile)

    @unittest.skipUnless(shutil.which('oscript'), 'OneScript is not installed')
    def test_onescript_and_direct_graph_share_ids_and_form_kinds(self):
        from crs_tools.changes import direct_packet_graph
        process = subprocess.run([shutil.which('oscript'), str(root / 'tests/check-metadata-readers.os')],
                                 cwd=root.parent, capture_output=True, timeout=30)
        self.assertEqual(process.returncode, 0, (process.stdout + process.stderr).decode('utf-8', 'replace'))
        identifier, forms, kinds = process.stdout.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(identifier, metadata_identifiers.class_id('Configuration'))
        self.assertCountEqual(forms.split(','), direct_packet_graph.form_kinds())
        self.assertCountEqual(kinds.split(','), direct_packet_graph.object_profiles().keys())

    def test_complete_extracted_map_and_references(self):
        classes=structure.classes();self.assertEqual(len(classes),75)
        self.assertEqual(sum(len(v['collections']) for v in classes.values()),173)
        for owner in classes.values():
            for collection in owner['collections']:
                self.assertIn(collection['item_type'],classes)
                self.assertIn(collection['native']['status'],('unmapped','verified_profile','snapshot_collection'))

    def test_storage_and_native_paths_are_owner_specific(self):
        catalog={c['xml_name']:c for c in structure.profile('Catalog')['collections']}
        self.assertEqual(catalog['Form']['storage'],'stored_name');self.assertEqual(catalog['Form']['native']['path'],[7])
        self.assertEqual(catalog['Attribute']['storage'],'inline_xml');self.assertEqual(catalog['Attribute']['native']['path'],[6])
        self.assertEqual(catalog['Command']['native']['status'],'verified_profile')
        self.assertEqual(catalog['Command']['native']['path'],[4])
        self.assertEqual(catalog['Command']['native']['serializer'],'native_inline')
        for kind,slot in [('Enum',5),('InformationRegister',8),('AccumulationRegister',4),('AccountingRegister',6)]:
            command=next(row for row in structure.profile(kind)['collections'] if row['xml_name']=='Command')
            self.assertEqual(command['native']['status'],'verified_profile');self.assertEqual(command['native']['path'],[slot])
        tabular=structure.profile('TabularSection')['collections'][0]['owner_native_profiles']
        self.assertEqual(tabular['Catalog']['collection_id'],tabular['Document']['collection_id'])
        document={c['xml_name']:c for c in structure.profile('Document')['collections']}
        self.assertNotEqual(catalog['TabularSection']['native']['collection_id'],document['TabularSection']['native']['collection_id'])

    def test_unimplemented_parents_are_not_activated_by_the_schema(self):
        register={c['xml_name']:c for c in structure.profile('InformationRegister')['collections']}
        self.assertEqual(register['Form']['native']['status'],'snapshot_collection')
        self.assertIsNone(register['Form']['native']['path'])
        self.assertEqual(structure.automatic_owners(),frozenset())
        self.assertNotIn('Subsystem',structure.automatic_owners())
        self.assertIn(('Subsystem','Subsystem','stored_name'),structure.parents_of('Subsystem'))
        self.assertNotIn('Catalog',structure.automatic_owners())

    def test_aliases_and_returned_models_are_isolated(self):
        self.assertEqual(structure.profile('ChartOfCharacteristicTypes'),structure.profile('ChartOfCharacteristicType'))
        record=structure.profile('Catalog');record['collections'].clear()
        self.assertEqual(len(structure.profile('Catalog')['collections']),5)

    def test_configuration_routes_are_recursive_and_exclude_external_object_roots(self):
        routes=structure.stored_routes();pairs={(row['owner'],row['collection']) for row in routes}
        self.assertIn(('Subsystem','Subsystem'),pairs)
        self.assertIn(('Catalog','Form'),pairs)
        recalculation=next(row for row in routes if (row['owner'],row['collection'])==('CalculationRegister','Recalculation'))
        self.assertEqual(recalculation['class_id'],metadata_identifiers.class_id('Recalculation'))
        self.assertNotIn(('ExternalDataProcessor','Form'),pairs)
        self.assertNotIn(('ExternalReport','Form'),pairs)
        missing={(row['owner'],row['collection']) for row in routes if not row['class_id']}
        self.assertEqual(missing,set())
        routes[0]['owner']='Changed'
        self.assertNotEqual(structure.stored_routes()[0]['owner'],'Changed')

    def test_recalculation_reads_as_a_stored_child_instead_of_a_body_dependency(self):
        parent='c8821943-def5-4b6d-a260-819260b5dad8'
        child='da257021-a623-404c-82f1-0ad88e813092'
        cls='274bf899-db0e-4df6-8ab5-67bf6371ec0b'
        # Collection as stored in the native 8.5.1.1529 CalculationRegister.
        native=b'{274bf899-db0e-4df6-8ab5-67bf6371ec0b,1,da257021-a623-404c-82f1-0ad88e813092}'
        self.assertEqual(metadata_identifiers.class_labels()[cls],'Recalculation')
        plan=object_view_context.plan(native,parent,'CalculationRegister','8.5.1.1529')
        self.assertEqual(plan,dict(collections=[dict(class_id=cls,tag='Recalculation',ids=[child])],references=[]))
        ns='http://v8.1c.ru/8.3/MDClasses';q='{'+ns+'}'
        stub=f'<MetaDataObject xmlns="{ns}"><CalculationRegister uuid="{parent}"/></MetaDataObject>'.encode()
        descriptions={child:dict(class_id=cls,parent_id=parent,name='CRSAPI_Recalculation')}
        bound=object_view_context.bind_children(stub,parent,plan['collections'],descriptions)
        self.assertEqual(ET.fromstring(bound)[0].findtext(f'{q}ChildObjects/{q}Recalculation'),'CRSAPI_Recalculation')
        descriptions[child]['class_id']=metadata_identifiers.class_id('Catalog')
        with self.assertRaisesRegex(ValueError,'class/parent differs'):
            object_view_context.bind_children(stub,parent,plan['collections'],descriptions)

    def test_characteristic_collections_match_verified_owner_specific_slots(self):
        rules={r['xml_name']:r['native'] for r in structure.profile('ChartOfCharacteristicType')['collections']}
        for name,slot in [('Attribute',3),('TabularSection',5),('Command',6)]:
            self.assertEqual(rules[name]['path'],[slot]);self.assertEqual(rules[name]['status'],'verified_profile');self.assertEqual(rules[name]['format'],'collection_uuid,count,inline_entries')
        self.assertIn('ChartOfCharacteristicType',structure.profile('TabularSection')['collections'][0]['owner_native_profiles'])

    def test_schema_extraction_retains_empty_and_recursive_collections(self):
        text=b'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="http://v8.1c.ru/8.3/MDClasses">
          <xs:complexType name="MetaDataObject"><xs:choice><xs:element name="Owner" type="tns:Owner"/></xs:choice></xs:complexType>
          <xs:complexType name="Owner"><xs:sequence><xs:element name="Properties" type="tns:P"/><xs:element name="ChildObjects" type="tns:C"/></xs:sequence></xs:complexType>
          <xs:complexType name="P"><xs:sequence><xs:element name="Name" type="xs:string"/></xs:sequence></xs:complexType>
          <xs:complexType name="C"><xs:sequence><xs:element name="Owner" type="xs:string" minOccurs="0" maxOccurs="unbounded"/></xs:sequence></xs:complexType>
        </xs:schema>'''
        classes=builder.schema_classes(text);collection=classes['Owner']['collections'][0]
        self.assertEqual(collection['item_type'],'Owner');self.assertEqual(collection['storage'],'stored_name')
        self.assertTrue(classes['Owner']['exported'])
        with self.assertRaises(ValueError):builder.schema_classes(b'<!DOCTYPE x>'+text)


if __name__=='__main__':unittest.main()
