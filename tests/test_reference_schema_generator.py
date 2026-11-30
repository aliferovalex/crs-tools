"""Reference-schema generation follows extension, inline types and attributes."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import build_reference_schema as generator

MD=generator.MD;XR=generator.XR;X='http://www.w3.org/2001/XMLSchema'


class ReferenceSchemaGeneratorTests(unittest.TestCase):
    def build(self):
        readable=('<x:schema xmlns:x="'+X+'" xmlns:r="'+XR+'" targetNamespace="'+XR+'" elementFormDefault="qualified"><x:simpleType name="ReferenceType"><x:restriction base="x:string"/></x:simpleType><x:simpleType name="MDObjectRef"><x:restriction base="r:ReferenceType"/></x:simpleType><x:complexType name="Extra"><x:sequence><x:element name="Object" type="r:MDObjectRef"/></x:sequence><x:attribute name="from" type="r:MDObjectRef"/></x:complexType></x:schema>').encode()
        md=('<x:schema xmlns:x="'+X+'" xmlns:m="'+MD+'" xmlns:r="'+XR+'" targetNamespace="'+MD+'" elementFormDefault="qualified"><x:complexType name="ParentProperties"><x:sequence><x:element name="Parent" type="r:MDObjectRef"/></x:sequence></x:complexType><x:complexType name="Properties"><x:complexContent><x:extension base="m:ParentProperties"><x:sequence><x:element name="FreeText" type="x:string"/><x:element name="Extra" type="r:Extra"/><x:element name="Anonymous"><x:complexType><x:sequence><x:element name="Target" type="r:MDObjectRef"/></x:sequence></x:complexType></x:element></x:sequence></x:extension></x:complexContent></x:complexType><x:complexType name="Owner"><x:sequence><x:element name="Properties" type="m:Properties"/></x:sequence></x:complexType></x:schema>').encode()
        return generator.build([md,readable])

    def test_extension_and_inline_types_keep_qualified_paths(self):
        data=self.build();paths=data['classes']['Owner']
        self.assertIn(dict(path=['{'+MD+'}Properties','{'+MD+'}Parent'],kind='MDObjectRef'),paths)
        self.assertIn(dict(path=['{'+MD+'}Properties','{'+MD+'}Anonymous','{'+MD+'}Target'],kind='MDObjectRef'),paths)
        self.assertIn(dict(path=['{'+MD+'}Properties','{'+MD+'}Extra'],attribute='from',kind='MDObjectRef'),paths)
        self.assertFalse(any('FreeText' in str(row) for row in paths))

    def test_source_hashes_and_output_are_deterministic(self):
        self.assertEqual(self.build(),self.build())
        self.assertEqual({row['namespace'] for row in self.build()['schemas']},{MD,XR})

    def test_external_entities_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'entities'):generator.build([b'<!DOCTYPE schema><schema/>'])


if __name__=='__main__':unittest.main()
