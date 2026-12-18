"""Standard row numbers from independent native forms of all tabular owners."""
import base64,copy,json,sys,unittest,zlib
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import compiled_metadata as compiled
from crs_tools.changes import form_attribute_types
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.changes import metadata_type_references
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.metadata.forms import native_form_profiles
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_tabular as tabular


def lists(value):
    if isinstance(value,list):
        yield value
        for child in value:yield from lists(child)


class TabularStandardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved=json.loads(Path(__file__).with_name('fixtures').joinpath('native_tabular_standard.json').read_text(encoding='utf-8'))
        cls.cases=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))['cases']

    def body(self,case,key='body'):return s.Parser(case[key]).documents()[0]

    def version_sources(self,case,*,owner_types=False):
        from test_repository_cache import ROOT,context,docs,snapshot

        owner=E.fromstring(case['xml'])[0];oid=owner.get('uuid');a=s.atom
        record=docs(oid,ROOT)
        record[0][2]=a(metadata_identifiers.class_id(case['kind']))
        record[0][9]=a(owner.findtext(tabular.Q+'Properties/'+tabular.Q+'Name'),True)
        features=[row.get('uuid') for row in owner.iter() if row is not owner and row.get('uuid')]
        record[0][13]=[a(len(features)),*[a(value) for value in features]]
        section=owner if owner_types else owner.find(tabular.Q+'ChildObjects/'+tabular.Q+'TabularSection')
        aliases={'cfg:'+row.get('name'):row.findtext(tabular.XR+'TypeId')
                 for row in section.find(tabular.Q+'InternalInfo').findall(tabular.XR+'GeneratedType')}
        request=dict(context=context({oid:record}),platform='8.5.1.1529')
        saved=snapshot(oid,record,s.native_body_bytes([self.body(case)]))
        return oid,record,request,saved,aliases

    def test_version_resolves_declared_types_of_tabular_owners(self):
        for case in self.cases:
            with self.subTest(kind=case['kind'],phase=case['phase']):
                oid,_,request,saved,aliases=self.version_sources(case,owner_types=True)
                self.assertTrue(aliases)
                self.assertEqual(metadata_type_references.resolve_required(aliases,request,s.decode_storage(saved)),aliases)
                self.assertEqual(metadata_type_references.resolve_required(aliases,dict(request,reference_snapshots={oid:saved})),aliases)

    def test_section_and_row_types_resolve_from_version_for_all_owners(self):
        for case in self.cases:
            with self.subTest(kind=case['kind'],phase=case['phase']):
                oid,record,request,saved,aliases=self.version_sources(case)
                xml=('<Form xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
                     +''.join('<v8:Type>'+alias+'</v8:Type>' for alias in aliases)+'</Form>')
                self.assertEqual(form_attribute_types.required(xml),set(aliases))
                self.assertEqual(metadata_references.plan(dict(request,xml=xml))['objects'],
                                 [dict(object_id=oid,name=s.val(record[0][9]))])
                self.assertEqual(form_attribute_types.resolve(xml,request,s.decode_storage(saved)),aliases)
                self.assertEqual(form_attribute_types.resolve(xml,dict(request,reference_snapshots={oid:saved})),aliases)

    def test_scoped_section_bindings_share_snapshot_identities_and_exclude_value_ids(self):
        from crs_tools.changes import native_input_context as inputs
        from crs_tools.metadata import native_object_profiles as profiles
        from crs_tools.changes import native_references
        from types import SimpleNamespace

        for case in self.cases:
            with self.subTest(kind=case['kind'],phase=case['phase']):
                oid,record,request,_,aliases=self.version_sources(case)
                name=s.val(record[0][9])
                kind=case['kind']
                prefix=profiles.xml_kind(kind)+'.'+name
                raw=s.native_body_bytes([self.body(case)])
                attribute=''.join('<v8:Type>'+alias+'</v8:Type>' for alias in aliases)
                text=('<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
                      'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
                      '<Attributes><Attribute name="Rows" id="1"><Type>'+attribute+'</Type></Attribute></Attributes></Form>')
                xml=inputs.input_xml(text.encode(),'CommonForms/Test/Ext/Form.xml')
                self.assertEqual(inputs.owner_names(xml),{(profiles.xml_kind(kind),name)})
                for context in (None,{oid:record}):
                    proof=inputs.resolve(xml,{prefix:oid},{oid:raw}.__getitem__,request['platform'],context)
                    self.assertEqual(proof.types,{key:(value,oid) for key,value in aliases.items()})
                    self.assertEqual(proof.owners,{oid})
                entry=native_references.Entry(SimpleNamespace(name=name,object_id=oid),raw,
                                              native_references.feature_ids(record[0]))
                types=native_references.known_generated_ids(entry,kind,request['platform'],types_only=True)
                self.assertTrue(set(aliases.values())<=types)
                self.assertFalse(types.intersection(n.text for n in E.fromstring(case['xml']).iter(tabular.XR+'ValueId')))
                invalid=copy.deepcopy(record)
                invalid[0][13]=[s.atom(0)]
                with self.assertRaisesRegex(ValueError,'section identity'):
                    inputs.resolve(xml,{prefix:oid},{oid:raw}.__getitem__,request['platform'],{oid:invalid})

    def test_version_requires_the_real_section_and_distinct_confirmed_uuids(self):
        from test_repository_cache import context,snapshot

        case=next(row for row in self.cases if row['kind']=='Document' and row['phase']=='default')
        oid,record,request,saved,aliases=self.version_sources(case)
        alias=next(key for key in aliases if 'TabularSectionRow.' in key)
        with self.assertRaisesRegex(ValueError,'Unsupported metadata reference type'):
            metadata_type_references.resolve_required({alias+'.Unknown'},request,s.decode_storage(saved))
        with self.assertRaisesRegex(ValueError,'section is missing'):
            metadata_type_references.resolve_required({alias.rsplit('.',1)[0]+'.Unknown'},request,s.decode_storage(saved))

        for change in ('owner','version','feature','type','duplicate'):
            with self.subTest(change=change):
                body=self.body(case);section,=tabular.collection(body,'Document')
                changed=copy.deepcopy(record)
                if change=='owner':native_form_profiles.owner_common(body,'Document')[2]=s.atom('OtherOwner',True)
                elif change=='version':changed[0][7]=s.atom(s.ZERO)
                elif change=='feature':changed[0][13]=[s.atom(0)]
                elif change=='type':section[0][1][3]=section[0][1][1]
                else:
                    group=body[tabular.layout('Document').get('slot',5)]
                    group[1]=s.atom(2);group.append(copy.deepcopy(section))
                current=dict(request,context=context({oid:changed if change=='feature' else record}))
                storage=s.decode_storage(snapshot(oid,changed,s.native_body_bytes([body])))
                with self.assertRaisesRegex(ValueError,'identity|UUID|version storage'):
                    metadata_type_references.resolve_required({alias},current,storage)

    def test_short_tabular_header_preserves_versioned_types_features_and_paths(self):
        from crs_tools.metadata import native_features
        from crs_tools.metadata import native_object_profiles
        from test_repository_cache import snapshot

        case=next(row for row in self.cases if row['kind']=='Document' and row['phase']=='default')
        oid,record,request,_,aliases=self.version_sources(case)
        body=self.body(case)
        paths=forms.object_paths(body,'Document')
        layout=native_object_profiles.layout('Document')
        features=native_features.scopes(body,layout)
        section,=tabular.collection(body,'Document')
        section[0][:]=[s.atom(1),section[0][1]]
        saved=snapshot(oid,record,s.native_body_bytes([body]))
        self.assertEqual(metadata_type_references.resolve_required(aliases,request,s.decode_storage(saved)),aliases)
        self.assertEqual(native_features.scopes(body,layout),features)
        self.assertEqual(forms.object_paths(body,'Document'),paths)
        compiled.validate_form_interface(case['form_xml'],body,'Document',case['interface'].encode(),{})
        section[0][0]=s.atom(2)
        with self.assertRaisesRegex(ValueError,'Unsupported TabularSection layout'):
            tabular.attributes(section)

    def test_form_replaces_the_verified_tabular_dependency_and_keeps_opaque_links(self):
        from test_repository_cache import ROOT,OTHER

        case=next(row for row in self.cases if row['kind']=='Task' and row['phase']=='default')
        oid,_,request,saved,aliases=self.version_sources(case)
        alias,value=next((alias,value) for alias,value in aliases.items() if 'TabularSectionRow.' in alias)
        xml=('<Form xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
             '<Parameters><Parameter name="Row"><Type><v8:Type>'+alias+'</v8:Type></Type></Parameter></Parameters></Form>')
        storage=s.decode_storage(saved)
        prior={OTHER:1}
        added=s.metadata_relations(metadata_references.form_relations(xml,request,ROOT,prior,storage=storage))
        self.assertEqual(added,{ROOT:1,oid:1,OTHER:1})
        raw=('{4,{59,{"Pattern",{"#",'+value+'}}},"",{0}}').encode()
        removed=metadata_references.form_relations('<Form/>',request,ROOT,added,raw,storage)
        self.assertEqual(s.metadata_relations(removed),{ROOT:1,OTHER:1})

    def test_native_examples_cover_every_supported_tabular_owner(self):
        for phase in ('default','minimum','rename'):
            self.assertEqual({c['kind'] for c in self.cases if c['phase']==phase},set(tabular.kinds()))

    def test_complete_native_forms_validate_in_all_modes(self):
        for case in self.cases:
            with self.subTest(kind=case['kind'],phase=case['phase']):
                compiled.validate_form_interface(case['form_xml'],self.body(case),case['kind'],case['interface'].encode(),{})

    def test_number_binding_matches_measured_native_control_and_section_uuid(self):
        for case in self.cases:
            with self.subTest(kind=case['kind'],phase=case['phase']):
                body=self.body(case);section,=tabular.collection(body,case['kind']);common=tabular.common(section)
                path='Object.'+s.val(common[2])+'.LineNumber';paths=forms.object_paths(body,case['kind'])
                expected='{3,{1},{0,'+s.val(common[1][2])+'},{-2}}'
                self.assertEqual(s.render(paths[path]),expected);self.assertEqual(paths.types[path],'N');self.assertNotIn(path,paths.tables)
                controls=[row for row in lists(s.Parser(case['interface']).documents())
                          if any(isinstance(v,s.Atom) and v.quoted and s.val(v)=='RowsLineNumber' for v in row)]
                self.assertEqual(len(controls),1)
                self.assertEqual(sum(s.render(row)==expected for row in lists(controls[0])),1)

    def test_rename_and_number_length_keep_native_identity_binding(self):
        for kind in tabular.kinds():
            rows={c['phase']:c for c in self.cases if c['kind']==kind};first=forms.object_paths(self.body(rows['default']),kind)
            for phase,name in [('minimum','Rows'),('rename','RenamedRows')]:
                paths=forms.object_paths(self.body(rows[phase]),kind)
                self.assertEqual(s.render(first['Object.Rows.LineNumber']),s.render(paths['Object.'+name+'.LineNumber']))
                if phase=='rename':self.assertNotIn('Object.Rows.LineNumber',paths)
            with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
                compiled.validate_form_paths(rows['default']['form_xml'],self.body(rows['rename']),kind)

    def test_missing_section_does_not_provide_a_standard_column(self):
        for case in self.cases:
            if case['phase']!='default':continue
            with self.subTest(kind=case['kind']):
                before=self.body(case,'before');paths=forms.object_paths(before,case['kind'])
                self.assertNotIn('Object.Rows.LineNumber',paths)
                with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
                    compiled.validate_form_paths(case['form_xml'],before,case['kind'])

    def test_user_column_cannot_shadow_standard_number_even_with_different_case(self):
        for case in self.cases:
            if case['phase']!='default':continue
            for name in ('LineNumber','linenumber'):
                with self.subTest(kind=case['kind'],name=name):
                    body=copy.deepcopy(self.body(case));section,=tabular.collection(body,case['kind'])
                    tabular.attributes(section)[0][0][1][1][1][2]=s.atom(name,True)
                    with self.assertRaisesRegex(ValueError,'Ambiguous tabular attribute'):
                        forms.object_paths(body,case['kind'])

    def test_standard_number_belongs_to_the_section_not_the_owner(self):
        for case in self.cases:
            if case['phase']!='default':continue
            with self.subTest(kind=case['kind']):
                body=self.body(case);self.assertNotIn('Object.LineNumber',forms.object_paths(body,case['kind']))
                xml=case['form_xml'].replace('Object.Rows.LineNumber','Object.LineNumber')
                with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
                    compiled.validate_form_paths(xml,body,case['kind'])


if __name__=='__main__':unittest.main()
