"""Resolve enum values and form types from version-checked native bodies."""
import base64
import copy
import hashlib
import json
import sys
import unittest
import uuid
import zlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata.native_object_profiles import common_path
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.formats import native_metadata as s
from crs_tools.changes import metadata_references as refs
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_identity


class ReferenceTests(unittest.TestCase):
    def test_retarget_preserves_every_unaffected_generated_type(self):
        from crs_tools.changes.metadata_type_references import verify_type_retarget

        def pattern(*ids):
            return [s.atom('Pattern', True)] + [[s.atom('#', True), s.atom(value)] for value in ids]

        old, new, kept, extra = (str(uuid.UUID(int=i)) for i in range(1, 5))
        before = pattern(old, kept)
        verify_type_retarget('form', {old: new}, before, pattern(kept, new))
        for ids in ((kept, old), (new,), (kept, new, extra)):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, 'generated types: form'):
                verify_type_retarget('form', {old: new}, before, pattern(*ids))
        with self.assertRaisesRegex(ValueError, 'generated types: form'):
            verify_type_retarget('form', {extra: new}, before, pattern(old, kept, new))

    def test_main_and_local_attributes_declare_reference_dependencies(self):
        from crs_tools.changes import form_attribute_types as types
        xml='<Form xmlns="'+types.Q[1:-1]+'" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" xmlns:v8="'+types.CORE[1:-1]+'"><Attributes><Attribute name="Local" id="1"><Type><v8:Type>cfg:CatalogRef.Other</v8:Type></Type><MainAttribute>false</MainAttribute></Attribute></Attributes></Form>'
        self.assertEqual(types.required(xml),{'cfg:CatalogRef.Other'})
        self.assertEqual(types.required(xml.replace('false','true')),{'cfg:CatalogRef.Other'})

    @classmethod
    def setUpClass(cls):
        folder=Path(__file__).with_name('fixtures')
        cls.witness=json.loads((folder/'form_enum_references_851.json').read_text(encoding='utf-8'))['cases']
        cls.interfaces=json.loads((folder/'form_enum_choice_interfaces_851.json').read_text(encoding='utf-8'))
        saved=json.loads((folder/'native_catalog_document_standard.json').read_text(encoding='utf-8'))
        cases=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))['cases']
        sample=next(case for case in cases if case['kind']=='Catalog' and case['phase']=='default')
        body=s.Parser(sample['body']).documents()[0]
        layout=native_object_profiles.layout('Catalog','8.5.1.1529')
        common=native_at(body,common_path(layout))
        common[2]=s.atom('CRSAPI_FullCatalog',True)
        cls.catalog_id=native_identity.common_identity_uuid(common)
        metadata=s.Parser(cls.witness[0]['metadata']).documents()[0]
        metadata[1]=s.atom(cls.catalog_id);metadata[2]=s.atom(metadata_identifiers.class_id('Catalog'))
        metadata[9]=common[2];metadata[13]=[s.atom(0)]
        cls.catalog=dict(metadata=s.render(metadata),body=s.render(body))

    def fixture(self):
        cases=[*self.witness,self.catalog]
        objects=[];snapshots={};records=[];manifest=[s.atom(0),s.atom(len(cases))]
        version='11111111-1111-4111-8111-111111111111'
        for case in cases:
            m=s.Parser(case['metadata']).documents()[0];m[0]=s.atom(5);m[3]=s.atom('22222222-2222-4222-8222-222222222222')
            m[5]=m[6]=s.atom(1);m[7]=m[8]=s.atom(version)
            for i in (11,12,14):m[i]=[s.atom(0)]
            docs=[m,[s.atom(0)],[s.atom(0)]];meta=s.text_bytes(docs);body=s.compress(s.native_body_bytes(s.Parser(case['body']).documents()))
            oid=s.val(m[1]);row=[s.atom(oid),s.atom(hashlib.sha1(meta).hexdigest(),True),s.atom(hashlib.sha1(body).hexdigest(),True),s.atom(0)]
            snapshots[oid]=base64.b64encode(s.storage([meta,body],s.text_bytes([[s.atom(0),s.atom(1)]+row]))).decode()
            records.extend([meta,body]);manifest.extend(row);objects.append(docs)
        context=base64.b64encode(s.storage([s.text_bytes(d) for d in objects],s.text_bytes([[s.atom(0)]]))).decode()
        return dict(context=context,reference_snapshots=snapshots,platform='8.5.1.1529'),s.storage(records,s.text_bytes([manifest]))

    def test_snapshot_and_version_storage_resolve_same_native_references(self):
        request,storage=self.fixture()
        for case in self.interfaces['cases']:
            with self.subTest(xml=case['xml'][:20]):
                from_snapshot=refs.resolve(case['xml'],request);from_version=refs.resolve(case['xml'],request,storage)
                self.assertEqual(from_snapshot,from_version)
                for identity in from_snapshot.values():
                    type_id,value_id=(identity,None) if isinstance(identity,str) else identity
                    self.assertNotIn(type_id,request['reference_snapshots'])
                    uuid.UUID(type_id)
                    if value_id is not None:uuid.UUID(value_id)


    def test_missing_value_snapshot_or_context_enum_fails(self):
        request,_=self.fixture();xml=self.interfaces['cases'][0]['xml']
        with self.assertRaisesRegex(ValueError,'snapshot is required'):refs.resolve(xml,dict(request,reference_snapshots={}))
        missing=xml.replace('.EnumValue.','.EnumValue.Missing',1)
        with self.assertRaisesRegex(ValueError,'value is missing'):refs.resolve(missing,request)
        with self.assertRaisesRegex(ValueError,'missing from current context'):refs.resolve(xml.replace('Enum.','Enum.Missing',1),request)

    def test_stale_snapshot_and_stale_complete_version_are_rejected(self):
        request,storage=self.fixture();xml=self.interfaces['cases'][0]['xml']
        data=base64.b64decode(request['context']);documents=[];pos=12
        for _ in request['reference_snapshots']:
            raw,pos=s.read_record(data,pos);docs=s.Parser(raw.decode('utf-8-sig')).documents();docs[0][7]=s.atom('33333333-3333-4333-8333-333333333333');documents.append(docs)
        request['context']=base64.b64encode(s.storage([s.text_bytes(d) for d in documents],s.text_bytes([[s.atom(0)]]))).decode()
        with self.assertRaisesRegex(ValueError,'snapshot/context mismatch'):refs.resolve(xml,request)
        with self.assertRaisesRegex(ValueError,'storage/context mismatch'):refs.resolve(xml,request,storage)

    def test_features_and_body_identity_are_validated(self):
        case=self.witness[0];body=s.Parser(case['body']).documents()[0];meta=s.Parser(case['metadata']).documents()[0]
        broken=copy.deepcopy(body);broken[1][1]=broken[1][2]
        with self.assertRaisesRegex(ValueError,'generated type'):refs.add_enum({},broken,meta)
        broken=copy.deepcopy(body);broken[1][5][1][2]=s.atom('WrongName',True)
        with self.assertRaisesRegex(ValueError,'identity mismatch'):refs.add_enum({},broken,meta)
        broken=copy.deepcopy(body);broken[6].append(copy.deepcopy(broken[6][2]));broken[6][1]=s.atom(len(broken[6])-2)
        with self.assertRaisesRegex(ValueError,'value/features'):refs.add_enum({},broken,meta)

    def test_reference_free_xml_does_not_require_context_or_snapshots(self):
        self.assertEqual(refs.resolve(None,{}),{})
        self.assertEqual(refs.resolve('<Form/>',{}),{})
        with self.assertRaises(ValueError):refs.required('<!DOCTYPE Form><Form/>')

    def test_design_time_value_uses_its_local_namespace_scope(self):
        xml=('<Form xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xr="urn:foreign">'
             '<Value xmlns:xr="'+refs.XR+'" xsi:type="xr:DesignTimeRef">Enum.Test.EnumValue.First</Value>'
             '<Value xsi:type="xr:DesignTimeRef">Not.A.Configuration.Reference</Value>'
             '<Value xmlns:ref="'+refs.XR+'" xsi:type="ref:DesignTimeRef">Catalog.Test.EmptyRef</Value>'
             '</Form>')
        self.assertEqual(refs.required(xml),{'Enum.Test.EnumValue.First','Catalog.Test.EmptyRef'})

    def test_projected_value_name_requires_the_source_native_pair_and_typed_xml(self):
        old='Enum.Test.EnumValue.First'
        new='Enum.Test.EnumValue.Renamed'
        pair=('8d2d3e2e-ed5c-4772-8194-34a49c6a93ab','240c3fa2-a7f9-4ad7-80dc-805f22d989de')
        xml=(f'<Form xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xr="{refs.XR}">'
             f'<Label>{old}</Label><Value xsi:type="xr:DesignTimeRef">{old}</Value>'
             f'<Value xmlns:xr="urn:other" xsi:type="xr:DesignTimeRef">{old}</Value></Form>').encode()
        names={old:(new,pair)}
        expected=xml.replace(f'<Value xsi:type="xr:DesignTimeRef">{old}'.encode(),
                             f'<Value xsi:type="xr:DesignTimeRef">{new}'.encode())
        self.assertEqual(refs.project_names(xml,xml,names,lambda:{pair}),(expected,expected))
        self.assertEqual(refs.project_names(xml,xml,names,lambda:{(s.ZERO,pair[1])}),(xml,xml))

    def test_unbound_design_time_value_prefix_and_malformed_values_are_rejected(self):
        prefix='<Value xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        with self.assertRaisesRegex(ValueError,'Unbound XML type QName'):
            refs.required(prefix+'xsi:type="missing:DesignTimeRef">Catalog.Test.EmptyRef</Value>')
        for extra,content in [(' extra="1"','Catalog.Test.EmptyRef'),('','<Nested/>')]:
            xml=prefix+'xmlns:xr="'+refs.XR+'" xsi:type="xr:DesignTimeRef"'+extra+'>'+content+'</Value>'
            with self.subTest(xml=xml),self.assertRaisesRegex(ValueError,'Invalid design-time reference'):
                refs.required(xml)

    def test_scoped_enum_values_resolve_and_plan_against_the_same_native_snapshot(self):
        request,storage=self.fixture();xml=self.interfaces['cases'][0]['xml']
        expected=refs.resolve(xml,request,storage)
        # A root binding may be unrelated; each actual value supplies its own
        # readable namespace. All generated/native identities must stay equal.
        local=xml.replace('xmlns:xr="'+refs.XR+'"','xmlns:xr="urn:foreign"').replace(
            'xsi:type="xr:DesignTimeRef"','xmlns:xr="'+refs.XR+'" xsi:type="xr:DesignTimeRef"')
        self.assertNotEqual(local,xml)
        self.assertEqual(refs.resolve(local,request,storage),expected)
        self.assertEqual(refs.plan(dict(request,xml=local)),refs.plan(dict(request,xml=xml)))

    def test_removed_enum_value_requires_matching_feature_map(self):
        case=self.witness[0];body=s.Parser(case['body']).documents()[0];meta=s.Parser(case['metadata']).documents()[0]
        removed=body[6].pop();body[6][1]=s.atom(len(body[6])-2)
        removed_id=s.val(removed[0][1][1][2])
        with self.assertRaisesRegex(ValueError,'feature map differs'):refs.add_enum({},body,meta)
        meta[13]=[s.atom(len(body[6])-2)]+[s.atom(s.val(value[0][1][1][2])) for value in body[6][2:]]
        mapping={};refs.add_enum(mapping,body,meta)
        self.assertNotIn(removed_id,[value_id for _,value_id in mapping.values()])
        self.assertEqual(len(mapping),len(body[6])-2)

    def test_enum_value_uuid_cannot_reuse_generated_type_or_object_id(self):
        case=self.witness[0]
        for slot in (1,None):
            body=s.Parser(case['body']).documents()[0];meta=s.Parser(case['metadata']).documents()[0]
            replacement=body[1][slot] if slot is not None else meta[1]
            old=s.val(body[6][2][0][1][1][2]);body[6][2][0][1][1][2]=replacement
            meta[13]=[replacement if s.val(value)==old else value for value in meta[13]]
            with self.assertRaisesRegex(ValueError,'value/features'):refs.add_enum({},body,meta)

    def test_plan_deduplicates_enum_objects_and_includes_main_type_owner(self):
        request,_=self.fixture();xml=self.interfaces['cases'][0]['xml']
        result=refs.plan(dict(request,xml=xml))
        self.assertCountEqual([row['object_id'] for row in result['objects']],
                              [self.witness[0]['object_id'],self.catalog_id])
        self.assertEqual(refs.plan({'xml':'<Form/>'}),{'objects':[]})


if __name__=='__main__':unittest.main()
