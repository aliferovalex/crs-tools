"""Form and metadata declarations share generated categories and type groups."""
import copy,sys,types,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import form_attribute_types as forms
from crs_tools.metadata.native_object_profiles import common_path
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.repository import external_data
from crs_tools.changes import metadata_type_references as metadata
from crs_tools.metadata import metadata_type_sets as groups
from crs_tools.changes import native_references
from crs_tools.changes import metadata_references
from crs_tools.formats import native_metadata as s
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_object_profiles


def form(value,tag='Type'):
    return '<Form xmlns="'+forms.Q[1:-1]+'" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" xmlns:v8="'+forms.CORE[1:-1]+'"><Attributes><Attribute name="Local" id="1"><Type><v8:'+tag+'>'+value+'</v8:'+tag+'></Type></Attribute></Attributes></Form>'


def constants_set_form(original, *, main, constant=None):
    for prop,value in (('WindowOpeningMode','DontBlock'),('Group','Vertical')):
        if '<'+prop+'>' not in original:
            original=original.replace('\t<AutoCommandBar','\t<'+prop+'>'+value+'</'+prop+'>\n\t<AutoCommandBar',1)
    main_tag='\t\t\t<MainAttribute>true</MainAttribute>\n' if main else ''
    attributes=(
        '\t<Attributes>\n\t\t<Attribute name="FormConstants" id="300">\n'
        '\t\t\t<Type>\n\t\t\t\t<v8:Type>cfg:ConstantsSet</v8:Type>\n\t\t\t</Type>\n'
        +main_tag+'\t\t</Attribute>\n\t</Attributes>\n')
    if constant is not None:
        attributes=(
            '\t<ChildItems>\n\t\t<InputField name="ConstantField" id="101">\n'
            '\t\t\t<DataPath>FormConstants.'+constant+'</DataPath>\n'
            '\t\t\t<ContextMenu name="ConstantFieldContextMenu" id="102"/>\n'
            '\t\t\t<ExtendedTooltip name="ConstantFieldExtendedTooltip" id="103"/>\n'
            '\t\t</InputField>\n\t</ChildItems>\n'
            +attributes)
    return original.replace('\t<Attributes/>\n',attributes,1)


def platform_form(original, type_name, *additional_types, main=False, table=None, query=None):
    for prop,value in (('WindowOpeningMode','DontBlock'),('Group','Vertical')):
        if '<'+prop+'>' not in original:
            original=original.replace('\t<AutoCommandBar','\t<'+prop+'>'+value+'</'+prop+'>\n\t<AutoCommandBar',1)
    declarations=[]
    for name in (type_name,*additional_types):
        tag='TypeSet' if name.endswith('Ref') else 'Type'
        declarations.append(f'\t\t\t\t<v8:{tag}>{name}</v8:{tag}>\n')
    attributes=('\t<Attributes>\n\t\t<Attribute name="PlatformValue" id="300">\n'
                '\t\t\t<Type>\n'+''.join(declarations)+'\t\t\t</Type>\n')
    if main:attributes+='\t\t\t<MainAttribute>true</MainAttribute>\n'
    if table is not None or query is not None:
        settings=(
            '\t\t\t\t<ManualQuery>false</ManualQuery>\n\t\t\t\t<DynamicDataRead>true</DynamicDataRead>\n'
            '\t\t\t\t<MainTable>'+table+'</MainTable>\n') if query is None else (
            '\t\t\t\t<ManualQuery>true</ManualQuery>\n\t\t\t\t<DynamicDataRead>false</DynamicDataRead>\n'
            '\t\t\t\t<QueryText>'+query+'</QueryText>\n')
        attributes+=(
            '\t\t\t<Settings xsi:type="DynamicList">\n'+settings+
            '\t\t\t\t<ListSettings/>\n\t\t\t</Settings>\n')
    return original.replace('\t<Attributes/>\n',attributes+'\t\t</Attribute>\n\t</Attributes>\n',1)


def independent_main_form(original,type_name):
    xml=platform_form(original,type_name,main=True)
    if type_name=='xs:string':
        return xml.replace('</v8:Type>','</v8:Type>\n'
            '\t\t\t\t<v8:StringQualifiers><v8:Length>48</v8:Length>'
            '<v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers>',1)
    return xml.replace('\t<AutoCommandBar','\t<UseForFoldersAndItems>Items</UseForFoldersAndItems>\n\t<AutoCommandBar',1)


def settings_composer_form(original):
    if 'xmlns:dcsset=' not in original:
        original=original.replace('<Form ','<Form xmlns:dcsset="'+forms.DCS_SETTINGS+'" ',1)
    xml=platform_form(original,'dcsset:SettingsComposer',main=True)
    defaults=('\t<Enabled>false</Enabled>\n\t<CommandBarLocation>None</CommandBarLocation>\n'
              '\t<VerticalScroll>useIfNecessary</VerticalScroll>\n\t<ShowCommandBar>false</ShowCommandBar>\n')
    return xml.replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)


def local_column_form(original, type_name, column, table=None):
    xml=platform_form(original,type_name,main=True)
    if type_name.startswith('cfg:CatalogObject.'):
        xml=xml.replace('\t<AutoCommandBar','\t<UseForFoldersAndItems>Items</UseForFoldersAndItems>\n\t<AutoCommandBar',1)
    declaration=(f'<Column name="{column}" id="7">\n<Type>\n<v8:Type>xs:boolean</v8:Type>\n</Type>\n</Column>\n')
    if table:
        declaration=f'<AdditionalColumns table="PlatformValue.{table}">\n'+declaration+'</AdditionalColumns>\n'
    xml=xml.replace('</Attribute>','<Columns>\n'+declaration+'</Columns>\n</Attribute>',1)
    path='.'.join(part for part in ('PlatformValue',table,column) if part)
    control=('<ChildItems>\n<InputField name="ExtraField" id="101">\n'
             f'<DataPath>{path}</DataPath>\n'
             '<ContextMenu name="ExtraFieldContextMenu" id="102"/>\n'
             '<ExtendedTooltip name="ExtraFieldExtendedTooltip" id="103"/>\n</InputField>\n</ChildItems>\n')
    return xml.replace('\t<Attributes>',control+'\t<Attributes>',1)


class FormReferenceTypesTests(unittest.TestCase):
    def test_type_id_replacement_reorders_only_the_affected_canonical_pattern(self):
        retained='22222222-7214-45df-8222-1c878a222222'
        old='eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
        new='01010101-a63a-4b80-8101-7c84db010101'
        other=['33333333-7214-45df-8222-1c878a222222','44444444-7214-45df-8222-1c878a222222']

        def pattern(*ids):
            return [s.atom('Pattern',True),*([s.atom('#',True),s.atom(type_id)] for type_id in ids)]

        before=s.text_bytes([[pattern(retained,old),pattern(*other)]])
        after=s.text_bytes([[pattern(new,retained),pattern(*other)]])
        metadata_references.verify_native_substitutions(before,after,{},types={old:new})
        unrelated=s.text_bytes([[pattern(new,retained),pattern(*reversed(other))]])
        with self.assertRaisesRegex(ValueError,'outside verified'):
            metadata_references.verify_native_substitutions(before,unrelated,{},types={old:new})

    def test_type_id_replacement_keeps_primitive_qualifiers(self):
        old=b'eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
        new=b'01010101-a63a-4b80-8101-7c84db010101'
        mapping={old.decode():new.decode()}
        before=b'{"Pattern",\r\n{"S",9,0},\r\n{"#",'+old+b'}}'
        after=b'{"Pattern",\r\n{"#",'+new+b'},\r\n{"S",9,0}}'
        metadata_references.verify_native_substitutions(before,after,{},types=mapping)
        with self.assertRaisesRegex(ValueError,'outside verified'):
            metadata_references.verify_native_substitutions(before,after.replace(b'9,0',b'10,0'),{},types=mapping)
        noncanonical=b'{"Pattern",\r\n{"#",'+old+b'},\r\n{"S",9,0}}'
        with self.assertRaisesRegex(ValueError,'outside verified'):
            metadata_references.verify_native_substitutions(noncanonical,
                b'{"Pattern",\r\n{"S",9,0},\r\n{"#",'+new+b'}}',{},types=mapping)

    def test_form_type_rename_only_changes_qnames_in_the_configuration_namespace(self):
        old='CatalogObject.Old'
        xml=form('cfg:'+old).replace('<Attributes>',
            '<Title>cfg:'+old+'</Title><Attributes xmlns:other="urn:other">')
        xml=xml.replace('</Attribute>',
            '<v8:TypeSet>other:'+old+'</v8:TypeSet><v8:Type/></Attribute>')
        result=forms.project_type_names(xml.encode('utf-8'),{old:'CatalogObject.New'}).decode('utf-8')
        self.assertIn('cfg:CatalogObject.New',result)
        self.assertIn('other:CatalogObject.Old',result)
        self.assertIn('>cfg:CatalogObject.Old<',result)

    def external_sources(self):
        from test_repository_cache import ROOT,context,docs,snapshot

        classes=('ExternalDataSource','Table','Cube','DimensionTable')
        owners=[('SourceA',classes[0]),('SourceB',classes[0]),
                ('SourceA.Items',classes[1]),('SourceB.Items',classes[1]),
                ('SourceA.Cube',classes[2]),('SourceA.Cube.Dimension',classes[3])]
        graph={ROOT:docs(ROOT,s.ZERO)};images={};paths={}
        generated={};children={}
        a=s.atom
        for path,kind in owners:
            oid=str(uuid.uuid5(uuid.NAMESPACE_OID,path));paths[path]=oid
            scope,_,name=path.rpartition('.')
            parent=paths[scope] if scope else ROOT
            cls=metadata_identifiers.class_id(kind)
            row=docs(oid,parent);row[0][2]=a(cls);row[0][9]=a(name,True);graph[oid]=row
            children.setdefault(parent,{}).setdefault(cls,[]).append(oid)
            layout=native_object_profiles.layout(kind)
            body=s.Parser(layout['template']).documents()[0]
            common=native_at(body,common_path(layout))
            common[1][2]=a(oid);common[2]=a(name,True)
            for index,slot in enumerate(layout['generated_slots']):
                identity=str(uuid.uuid5(uuid.NAMESPACE_OID,path+':'+str(slot)))
                body[1][slot]=a(identity)
                if index%2==0:
                    category=layout['generated_categories'][index//2]
                    alias='cfg:'+native_object_profiles.generated_name(kind,category,path)
                    generated[alias]=identity
            images[oid]=s.native_body_bytes([body])
        for oid,groups in children.items():graph[oid][0][12]=metadata_context.children_row(groups)
        request=dict(context=context(graph),platform='8.5.1.1529',
                     reference_snapshots={oid:snapshot(oid,graph[oid],raw) for oid,raw in images.items()})
        return graph,paths,generated,images,request

    def test_external_types_select_exact_qualified_owners_for_plan_resolution_and_dependencies(self):
        _,paths,aliases,_,request=self.external_sources()
        for ref,path in (
            ('cfg:ExternalDataSourceTablesManager.SourceB','SourceB'),
            ('cfg:ExternalDataSourceTableRef.SourceA.Items','SourceA.Items'),
            ('cfg:ExternalDataSourceTableRef.SourceB.Items','SourceB.Items'),
            ('cfg:ExternalDataSourceCubeRecordSet.SourceA.Cube','SourceA.Cube'),
            ('cfg:ExternalDataSourceCubeDimensionTableRef.SourceA.Cube.Dimension','SourceA.Cube.Dimension'),
        ):
            with self.subTest(ref=ref):
                xml=form(ref);oid=paths[path]
                self.assertEqual(forms.resolve(xml,request),{ref:aliases[ref]})
                self.assertEqual(metadata_references.plan(dict(request,xml=xml))['objects'],
                                 [dict(object_id=oid,name=path.rsplit('.',1)[-1])])
                self.assertEqual(forms.dependencies(xml,native_references.catalog(request)),{oid})
                version=s.decode_storage(request['reference_snapshots'][oid])
                self.assertEqual(forms.resolve(xml,request,version),{ref:aliases[ref]})

        from test_repository_cache import ROOT
        old='cfg:ExternalDataSourceTableRef.SourceA.Items';new='cfg:ExternalDataSourceTableRef.SourceB.Items'
        old_owner=paths['SourceA.Items'];new_owner=paths['SourceB.Items']
        raw=('{4,{59,{"Pattern",{"#",'+aliases[old]+'}}},"",{0}}').encode()
        updated=metadata_references.form_relations(form(new),request,ROOT,{ROOT:1,old_owner:1},raw)
        self.assertEqual(s.metadata_relations(updated),{ROOT:1,new_owner:1})

    def test_external_types_reject_unregistered_ambiguous_and_foreign_owners(self):
        from test_repository_cache import context,snapshot

        graph,paths,_,images,request=self.external_sources()
        ref='cfg:ExternalDataSourceTableRef.SourceA.Items'
        for short in ('cfg:ExternalDataSourceTableRef.Items','cfg:ExternalDataSourceCubeDimensionTableRef.SourceA.Dimension'):
            with self.assertRaisesRegex(ValueError,'Unsupported metadata reference type'):forms.required(form(short))
        owner,table,other=(paths[path] for path in ('SourceA','SourceA.Items','SourceB.Items'))
        malformed=copy.deepcopy(graph)
        malformed[owner][0][12]=[s.atom(0)]
        with self.assertRaisesRegex(ValueError,'Unregistered'):
            metadata_references.plan(dict(request,context=context(malformed),xml=form(ref)))
        duplicate='88888888-8888-4888-8888-888888888888'
        malformed=copy.deepcopy(graph);malformed[duplicate]=copy.deepcopy(graph[table])
        malformed[duplicate][0][1]=s.atom(duplicate)
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            forms.resolve(form(ref),dict(request,context=context(malformed)))
        foreign=dict(request,reference_snapshots={table:snapshot(table,graph[table],images[other])})
        with self.assertRaisesRegex(ValueError,'identity mismatch'):forms.resolve(form(ref),foreign)
        stale=copy.deepcopy(graph[table]);stale[0][7]=s.atom(s.ZERO)
        stale_request=dict(request,reference_snapshots={table:snapshot(table,stale,images[table])})
        with self.assertRaisesRegex(ValueError,'snapshot/context mismatch'):forms.resolve(form(ref),stale_request)

    def test_form_categories_use_the_same_rules_as_metadata(self):
        for value in ('cfg:CatalogObject.Test','cfg:DocumentObject.Test','cfg:ChartOfAccountsRef.Test','cfg:ChartOfCharacteristicTypesRef.Test','cfg:Characteristic.Test'):
            with self.subTest(value=value):
                self.assertEqual(forms.required(form(value)),{value})
                self.assertEqual(forms.reference_name(value),metadata.reference_name(value))
        with self.assertRaisesRegex(ValueError,'Unsupported metadata reference'):
            forms.required(form('cfg:Unknown.Test'))

    def test_resolver_preserves_object_and_reference_categories(self):
        reader=types.SimpleNamespace(type_id=mock.Mock(return_value='native-generated-type'))
        storage=external_data.VersionIndex(s.storage([],s.text_bytes([[s.atom(0),s.atom(0)]])))
        with mock.patch.object(native_references,'catalog',return_value=reader):
            value='cfg:CatalogObject.Test'
            self.assertEqual(forms.resolve(form(value),{},storage),{value:'native-generated-type'})
            reader.type_id.assert_called_once_with('Catalog','Test','Object',storage=storage)

    def test_accounting_register_shapes_share_versioned_and_main_type_resolution(self):
        from crs_tools.changes import compiled_metadata
        from crs_tools.metadata.forms import native_form_reader
        from test_repository_cache import ROOT,context,docs,snapshot

        kind='AccountingRegister'
        name='TestLedger'
        owner_id=str(uuid.uuid4())
        layout=native_object_profiles.layout(kind)
        generated=[str(uuid.uuid4()) for _ in layout['generated_slots']]
        expected={'cfg:'+native_object_profiles.generated_name(kind,category,name):generated[2*i]
                  for i,category in enumerate(layout['generated_categories'])}
        row=docs(owner_id,ROOT)
        row[0][2]=s.atom(metadata_identifiers.class_id(kind))
        row[0][9]=s.atom(name,True)
        request=dict(context=context({owner_id:row}),platform='8.5.1.1529')
        key='cfg:AccountingRegisterRecordSet.'+name
        xml=form(key).replace('</Attribute>','<MainAttribute>true</MainAttribute></Attribute>')

        for revision in ('21','22'):
            with self.subTest(revision=revision):
                body=s.Parser(layout['template']).documents()[0]
                common=native_at(body,layout['common_path'])
                common[1][2]=s.atom(owner_id)
                common[2]=s.atom(name,True)
                for slot,value in zip(layout['generated_slots'],generated):
                    body[1][slot]=s.atom(value)
                if revision=='22':
                    body[1][0]=s.atom(22)
                    body[1].insert(1,s.atom(22))
                raw=s.native_body_bytes([body])
                saved=snapshot(owner_id,row,raw)
                self.assertEqual(metadata.resolve_required(expected,request,s.decode_storage(saved)),expected)
                self.assertEqual(compiled_metadata.validate_form_paths(xml,body,kind),(key,expected[key]))
                self.assertEqual(native_form_reader.object_paths(body,kind).main_types,{key:expected[key]})
                if revision=='22':
                    body[1][1]=s.atom(0)
                    with self.assertRaisesRegex(ValueError,'Unsupported reference type native layout'):
                        native_form_reader.object_paths(body,kind)

    def test_type_sets_use_shared_platform_id_and_root_feature_dependency(self):
        value='cfg:CatalogObject';reader=types.SimpleNamespace(request={})
        with mock.patch.object(native_references,'catalog',return_value=reader),mock.patch.object(groups,'dependencies',return_value={'root-feature'}) as dependencies:
            xml=form(value,'TypeSet')
            self.assertEqual(forms.resolve(xml,{}),{value:groups.profile()[value]})
            self.assertEqual(forms.dependencies(xml,reader,b'source'),{'root-feature'})
            dependencies.assert_called_once_with({value},reader,b'source')

    def test_main_object_type_enters_the_shared_reference_context(self):
        xml=form('cfg:CatalogObject.Test').replace('</Attribute>','<MainAttribute>true</MainAttribute></Attribute>')
        self.assertEqual(forms.required(xml),{'cfg:CatalogObject.Test'})

    def test_constants_set_main_type_and_named_fields_enter_context(self):
        from crs_tools.changes import xml_metadata_references

        value=groups.CONSTANTS_SET
        xml=form(value).replace('</Attribute>','<MainAttribute>true</MainAttribute>'
            '<UseAlways><Field>Local.Second</Field></UseAlways></Attribute>')
        xml=xml.replace('</Form>','<ChildItems><InputField><DataPath>Local.First</DataPath>'
            '<Title>Local.Ignored</Title></InputField></ChildItems></Form>')
        self.assertEqual(forms.required(xml),{value})
        self.assertEqual(forms.constant_names(xml),{'First','Second'})
        self.assertEqual(xml_metadata_references.read(xml),
                         ({('Constant.First','MDObjectRef'),('Constant.Second','MDObjectRef')},{value}))

    def test_dynamic_list_context_keeps_virtual_table_owner_and_ignores_query_text(self):
        from crs_tools.metadata import compiled_graph
        from crs_tools.changes import xml_metadata_references

        value=groups.DYNAMIC_LIST
        xml=form(value).replace('</Attribute>', '<MainAttribute>true</MainAttribute><Settings>'
            '<MainTable>InformationRegister.Rates.SliceLast</MainTable>'
            '<QueryText>Catalog.IgnoreMe</QueryText></Settings></Attribute>')
        self.assertEqual(forms.required(xml),{value})
        self.assertEqual(forms.dynamic_table_context(xml),{('InformationRegister','Rates')})
        self.assertEqual(xml_metadata_references.read(xml),
                         ({('InformationRegister.Rates.SliceLast','MDObjectRef')},{value}))
        index=compiled_graph.TypeIndex({},{})
        self.assertEqual(index.reference(value),(groups.profile()[value],None))
        self.assertEqual(index.object_ids_required({value}),set())

    def test_any_reference_alias_is_canonical_only_in_the_configuration_type_namespace(self):
        from crs_tools.changes import xml_compare
        from crs_tools.changes import xml_metadata_references

        for tag in ('Type','TypeSet'):
            alias=form('cfg:AnyRef',tag)
            canonical=form(groups.ANY_IB_REF,tag)
            self.assertEqual(forms.required(alias),{groups.ANY_IB_REF})
            self.assertEqual(xml_metadata_references.read(alias),(set(),{groups.ANY_IB_REF}))
            self.assertEqual(xml_compare.document(alias),xml_compare.document(canonical))
            foreign=alias.replace(metadata.CONFIG_NAMESPACE,'urn:foreign')
            self.assertEqual(forms.required(foreign),set())
            self.assertNotEqual(xml_compare.document(foreign),
                                xml_compare.document(foreign.replace('AnyRef','AnyIBRef')))
        self.assertNotEqual(xml_compare.document('<Title>cfg:AnyRef</Title>'),
                            xml_compare.document('<Title>cfg:AnyIBRef</Title>'))
        arbitrary=('<Value xmlns:cfg="'+metadata.CONFIG_NAMESPACE+'" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                   'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="xs:QName">cfg:AnyRef</Value>')
        self.assertNotEqual(xml_compare.document(arbitrary),
                            xml_compare.document(arbitrary.replace('AnyRef','AnyIBRef')))

    def test_compiled_local_type_must_be_present_in_the_native_form_stream(self):
        from crs_tools.changes import compiled_dependencies
        from test_repository_cache import CHILD,OLD,OTHER,ROOT
        a=s.atom
        declaration=form('cfg:CatalogRef.Test')
        record=dict(id=CHILD,kind='CommonForm')
        index=types.SimpleNamespace(
            facts=lambda _:types.SimpleNamespace(features=(),generated=(),children={},parent_id=ROOT),
            inventory={},feature_owners={},owner_for_generated=lambda _:None,reference=lambda _:None,
            resolve_required=lambda _:dict(catalog=OLD),object_ids_required=lambda refs:{OTHER} if refs else set())
        pattern=[a('Pattern',True),[a('#',True),a(OLD)]]
        body=s.text_bytes([pattern])
        stream=CHILD+'.0'
        native_form=[a(4),[a(59)],a('',True)]
        assets={CHILD:dict(kind='CommonForm',object_id=CHILD)}
        with mock.patch('crs_tools.metadata.native_asset_owners.assets',return_value=assets):
            with self.assertRaisesRegex(ValueError,'lacks declared reference type UUIDs'):
                compiled_dependencies.references(index,record,body,{stream:s.text_bytes([native_form])},declaration)
            graph=compiled_dependencies.references(index,record,body,
                {stream:s.text_bytes([native_form+[pattern]])},declaration)
            ordinary=compiled_dependencies.references(index,dict(record,kind='Catalog'),body,{},declaration)
        self.assertEqual(graph,{OTHER:1,ROOT:1})
        self.assertEqual(ordinary,{OTHER:0,ROOT:1})

    def test_reference_namespace_is_independent_of_prefix_spelling(self):
        xml=form('cfg:CatalogRef.Test').replace('xmlns:cfg=', 'xmlns:project=').replace(
            '>cfg:CatalogRef.Test<','>project:CatalogRef.Test<')
        self.assertEqual(forms.required(xml),{'cfg:CatalogRef.Test'})
        self.assertEqual(metadata.required(xml),{'cfg:CatalogRef.Test'})

    def test_local_prefix_binding_wins_over_root_binding(self):
        xml=form('cfg:CatalogRef.Test').replace('</Attribute>',
            '<Columns><Column name="Foreign" id="1" xmlns:cfg="urn:foreign">'
            '<Type><v8:Type>cfg:CatalogRef.Other</v8:Type></Type></Column>'
            '<Column name="Project" id="2" xmlns:project="'+metadata.CONFIG_NAMESPACE+'">'
            '<Type><v8:Type>project:DocumentRef.Other</v8:Type></Type></Column>'
            '</Columns></Attribute>')
        expected={'cfg:CatalogRef.Test','cfg:DocumentRef.Other'}
        self.assertEqual(forms.required(xml),expected)
        self.assertEqual(metadata.required(xml),expected)

    def test_unbound_prefix_is_rejected_instead_of_silently_losing_a_dependency(self):
        xml=form('missing:CatalogRef.Test')
        for reader in (forms.required,metadata.required):
            with self.subTest(reader=reader.__module__),self.assertRaisesRegex(ValueError,'Unbound XML type QName'):
                reader(xml)

    def test_parameters_and_nested_declarations_share_metadata_type_resolution(self):
        xml=('<Form xmlns="'+forms.Q[1:-1]+'" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" xmlns:v8="'+forms.CORE[1:-1]+'">'
             '<Parameters><Parameter name="Selected" id="1"><Type>'
             '<v8:Type>cfg:CatalogRef.Test</v8:Type><v8:TypeSet>cfg:DocumentRef</v8:TypeSet>'
             '</Type></Parameter></Parameters><Attributes><Attribute name="Rows" id="1">'
             '<Columns><Column name="Value" id="1"><Type><v8:Type>cfg:EnumRef.Test</v8:Type>'
             '</Type></Column></Columns></Attribute></Attributes></Form>')
        index=types.SimpleNamespace(reference=mock.Mock())
        expected={'cfg:CatalogRef.Test','cfg:DocumentRef','cfg:EnumRef.Test'}
        self.assertEqual(forms.required(xml,index),expected)
        self.assertEqual(metadata.required(xml,index),expected)
        reader=types.SimpleNamespace(request={'_compiled_types':types.SimpleNamespace(
            reference=mock.Mock(),object_ids_required=lambda refs: {'owner:'+ref for ref in refs})})
        self.assertEqual(forms.dependencies(xml,reader),{'owner:'+ref for ref in expected})

    def test_main_attribute_columns_still_require_their_own_reference_types(self):
        xml=form('cfg:CatalogObject.Test').replace('</Attribute>',
            '<MainAttribute>true</MainAttribute><Columns><Column name="Other" id="1">'
            '<Type><v8:Type>cfg:DocumentRef.Other</v8:Type></Type></Column></Columns></Attribute>')
        self.assertEqual(forms.required(xml),{'cfg:CatalogObject.Test','cfg:DocumentRef.Other'})

    def test_unknown_or_malformed_parameter_types_cannot_bypass_validation(self):
        for declaration in ('<v8:Type>cfg:Unknown.Test</v8:Type>',
                            '<v8:Type extra="1">cfg:CatalogRef.Test</v8:Type>'):
            xml=form('cfg:CatalogRef.Test').replace('<Attributes><Attribute','<Parameters><Parameter').replace(
                '</Attribute></Attributes>','</Parameter></Parameters>').replace(
                '<v8:Type>cfg:CatalogRef.Test</v8:Type>',declaration)
            with self.subTest(declaration=declaration),self.assertRaises(ValueError):forms.required(xml)

    def test_removing_last_parameter_reference_removes_only_its_proven_dependency(self):
        parent='11111111-1111-4111-8111-111111111111'
        target='22222222-2222-4222-8222-222222222222'
        generated='33333333-3333-4333-8333-333333333333'
        opaque='44444444-4444-4444-8444-444444444444'
        xml=form('cfg:CatalogRef.Test').replace('<Attributes><Attribute','<Parameters><Parameter').replace(
            '</Attribute></Attributes>','</Parameter></Parameters>')
        final=types.SimpleNamespace(reference=mock.Mock(),object_ids_required=lambda refs: {target} if refs else set())
        source=types.SimpleNamespace(owner_for_generated=lambda value: target if value==generated else None,
                                     object_ids_required=lambda refs:set())
        request={'_compiled_types':final,'_source_types':source}
        reader=types.SimpleNamespace(request=request)
        raw=s.text_bytes([[s.atom(4),[s.atom(0)],s.atom('',True),[s.atom(generated)]]])
        with mock.patch.object(native_references,'catalog',return_value=reader):
            added=metadata_references.form_relations(xml,request,parent,{opaque:1})
            self.assertEqual(s.metadata_relations(added),{opaque:1,parent:1,target:1})
            removed=metadata_references.form_relations('<Form/>',request,parent,
                s.metadata_relations(added),raw=raw)
            self.assertEqual(s.metadata_relations(removed),{opaque:1,parent:1})


if __name__=='__main__':unittest.main()
