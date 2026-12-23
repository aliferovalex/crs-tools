"""Full controls for form fields whose registered owner cannot be exported."""
import base64
import json
import os
from pathlib import Path
import re
import unittest
from uuid import uuid4
import zlib

from crs_tools.metadata import compiled_graph
from crs_tools.changes import compiler_type_context
from crs_tools.repository import metadata_context
from crs_tools.changes import native_input_context
from crs_tools.formats import native_metadata as native
import test_partial_inline
import test_partial_rename as partial
from test_partial_structure_preparation import document_tabular_fields,packet_objects
from crs_tools.formats import xml_namespaces


def table_control(field):
    """Keep the original Designer table helpers and a single column."""
    fixture=Path(__file__).with_name('fixtures')/'native_tabular_form.json'
    saved=json.loads(fixture.read_bytes())
    xml=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))['create-tabular-form']['xml']
    table=re.search('<Table .*?</Table>',xml,re.S).group()
    column=re.search('<InputField .*?</InputField>',table,re.S).group()
    table=re.sub('<ChildItems>.*?</ChildItems>',lambda m:'<ChildItems>'+column+'</ChildItems>',table,flags=re.S)
    section=field.partition('.')[0]
    table=re.sub(r'Object\.CRSAPI_Rows\.\w+','Value.'+field,table)
    return '<ChildItems>'+table.replace('Object.CRSAPI_Rows','Value.'+section)+'</ChildItems>'


def field_layout(plain,alias,defaults,field,*,table=False):
    main=(f'<Attributes><Attribute name="Value" id="1"><Type><v8:Type>{alias}</v8:Type></Type>'
          '<MainAttribute>true</MainAttribute></Attribute></Attributes>')
    control=(f'<ChildItems><InputField name="TestInput" id="20"><DataPath>Value.{field}</DataPath>'
             '<ContextMenu name="TestInputContextMenu" id="21"/>'
             '<ExtendedTooltip name="TestInputExtendedTooltip" id="22"/></InputField></ChildItems>')
    if table:control=table_control(field)
    return plain.replace(b'<AutoCommandBar',defaults.encode()+b'<AutoCommandBar').replace(
        b'<Attributes/>',(control+main).encode())


def add_sections(model,owner,kind,title):
    model.materialize([owner])
    path=model.case.working/model.case.coverage['objects'][owner]['definition']['path']
    text=path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(text)
    q='{'+xml_namespaces.MD+'}'
    labels={}
    for name in ('Rows','OtherRows'):
        section=test_partial_inline.tabular_section(kind,title)
        section.find(q+'Properties/'+q+'Name').text=name
        for generated in section.iter(compiled_graph.XR+'GeneratedType'):
            generated.set('name',generated.get('name').removesuffix('.Rows')+'.'+name)
        fields=section.find(q+'ChildObjects')
        labels[name]=section.get('uuid')
        for field in fields.findall(q+'Attribute'):
            labels[name+'.'+field.findtext(q+'Properties/'+q+'Name')]=field.get('uuid')
        tree[0].find(q+'ChildObjects').append(section)
    path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
    model.model.advance(*model.model.prepare())
    return labels


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class RegisteredFieldTests(unittest.TestCase):
    def test_registered_target_of_represented_document_fields(self):
        model=partial.PartialRenameTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        case=model.case
        root,oid,catalog=(case.ids[k] for k in ('Configuration','CommonForm','Catalog'))
        owner=next(k for k,r in case.coverage['objects'].items()
                   if r['definition'] and r['definition']['kind']=='Document')
        name=case.coverage['objects'][catalog]['definition']['name']
        model.materialize([owner])
        doc=case.working/case.coverage['objects'][owner]['definition']['path']
        _,title,table,column=document_tabular_fields(doc,catalog_name=name,direct_reference=True)
        model.model.advance(*model.model.prepare())
        model.materialize([oid])
        path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
        file=case.working/path
        plain=file.read_bytes()
        defaults='<AutoTime>CurrentOrLast</AutoTime><UsePostingMode>Auto</UsePostingMode><RepostOnWrite>true</RepostOnWrite>'
        alias='cfg:DocumentObject.'+title
        controls={}
        for field in ('InlineA.Code','InlineA.Description',f'{table}[2].{column}.Code',
                      f'{table}.{column}.Code',f'{table}[2].{column}'):
            raw=field_layout(plain,alias,defaults,field)
            file.write_bytes(raw)
            controls[field]=(raw,packet_objects(model.model.prepare()[0])[oid])
        original={key:case.image[key] for key in (owner,catalog)}
        with model.model.hide_from_export({catalog}):
            model.model.initialize_sparse_copy()
            self.check_linked_proof(case,owner,catalog,path,controls)
            for field,(raw,control) in controls.items():
                with self.subTest(path=field):
                    model.materialize([oid])
                    file=case.working/path
                    file.write_bytes(raw)
                    addressed=model.model.prepare_addressed(oid,[file],{catalog})
                    dto,compiled=model.model.prepare()
                    expected={root:1,owner:1}
                    if field.endswith(('.Code','.Description')):expected[catalog]=1
                    for result in (dto,addressed):
                        packet=packet_objects(result)
                        self.assertEqual(set(packet),{oid})
                        self.assertEqual({row['id'] for row in result['source_descriptions']},{oid})
                        self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),expected)
                        self.assertEqual(packet[oid][1:],control[1:])
                    model.model.advance(dto,compiled)
                    self.assertEqual({key:case.image[key] for key in original},original)

    def check_linked_proof(self,case,owner,catalog,path,controls):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import native_references

        data=case.coverage
        state,_=case.cache.load_state()
        rows=state['objects'].copy()
        objects=metadata_context.context_objects(case.data['context'])
        image=case.image.copy()
        frozen=Path(case.basis['manifest_file']).parent/'xml'
        verify=native_input_context.owner_verifier(data,state,rows,objects,
            lambda keys:{key:image[key] for key in keys},case.data['platform'],frozen=frozen)
        raw,packet=controls['InlineA.Code']
        stream=case.ids['CommonForm']+'.0'
        def proof(actual=packet[2][stream]):
            return verify(path,raw.decode('utf-8-sig'),actual)
        self.assertEqual(proof().crossed,{catalog})
        with self.assertRaisesRegex(ValueError,'Compiled field path'):
            proof(controls['InlineA.Description'][1][2][stream])
        for key in (owner,catalog):
            rows[key]=None
            with self.assertRaisesRegex(ValueError,'version differs'):
                proof()
            rows[key]=state['objects'][key]
        fields=native_form_reader.object_paths(native_references.generated_body(image[owner]),'Document')
        value=fields.references['Object.InlineA']
        image[owner]=image[owner].replace(value.encode(),str(uuid4()).encode())
        with self.assertRaisesRegex(ValueError,'Unverified linked field type'):
            proof()
        image[owner]=case.image[owner]
        root=data['root_id']
        image[root]=image[root].replace(catalog.encode(),str(uuid4()).encode())
        with self.assertRaisesRegex(ValueError,'registration'):
            proof()

    def test_registered_standard_paths_match_real_catalog_and_document(self):
        self.check_paths('standard')

    def test_registered_attribute_paths_match_real_catalog_and_document(self):
        self.check_paths('attribute')

    def test_registered_tabular_paths_match_real_catalog_and_document(self):
        self.check_paths('table')

    def check_paths(self,mode):
        custom=mode=='attribute'
        tabular=mode=='table'

        for kind,initial,following,defaults in (
            ('Catalog','Code','Description','<UseForFoldersAndItems>Items</UseForFoldersAndItems>'),
            ('Document','Number','Date','<AutoTime>CurrentOrLast</AutoTime><UsePostingMode>Auto</UsePostingMode>'
                                        '<RepostOnWrite>true</RepostOnWrite>')):
            with self.subTest(kind=kind):
                model=partial.PartialRenameTests()
                model.setUp()
                self.addCleanup(model.doCleanups)
                case=model.case
                root,oid=case.ids['Configuration'],case.ids['CommonForm']
                owner=next(k for k,r in case.coverage['objects'].items()
                           if r['definition'] and r['definition']['kind']==kind)
                title=case.coverage['objects'][owner]['definition']['name']
                if custom:
                    initial,following='InlineA','InlineB'
                    members={field:str(uuid4()) for field in (initial,following)}
                    model.materialize([owner])
                    declaration=case.working/case.coverage['objects'][owner]['definition']['path']
                    text=declaration.read_text(encoding='utf-8-sig')
                    tree,scopes=xml_namespaces.parse(text)
                    q='{'+xml_namespaces.MD+'}'
                    for index,(name,key) in enumerate(members.items()):
                        node=test_partial_inline.catalog_attribute(key)
                        properties=node.find(q+'Properties')
                        properties.find(q+'Name').text=name
                        if kind=='Document' and properties.find(q+'Use') is not None:
                            properties.remove(properties.find(q+'Use'))
                        tree[0].find(q+'ChildObjects').insert(index,node)
                    tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
                    declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
                    model.model.advance(*model.model.prepare())
                elif tabular:
                    members=add_sections(model,owner,kind,title)
                    initial,following='Rows.Text','Rows.LineNumber'
                elif kind=='Catalog':
                    test_partial_inline.append_catalog_table(case.materialize('Catalog'))
                    model.model.advance(*model.model.prepare())
                model.materialize([oid])
                path=case.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Form.xml'
                file=case.working/path
                plain=file.read_bytes()
                alias='cfg:'+kind+'Object.'+title
                def layout(field,*,table=tabular):
                    return field_layout(plain,alias,defaults,field,table=table)
                first,second=layout(initial),layout(following)
                controls={}
                cases=[first,second]
                if kind=='Document' and mode=='standard':
                    cases.extend((layout('Ref.Number'),layout('Ref.Date')))
                if tabular:
                    cases.append(layout('OtherRows.Text'))
                    standalone={name:layout(name,table=False) for name in
                                ('Rows[0].Text','Rows[2].Text','Rows.RowsCount','Rows.TotalQuantity')}
                    cases.extend(standalone.values())
                    if kind=='Document':cases.append(layout('Ref.Rows[0].Text',table=False))
                for raw in cases:
                    file.write_bytes(raw)
                    controls[raw]=packet_objects(model.model.prepare()[0])[oid][1:]
                self.assertNotEqual(controls[first],controls[second])
                def bindings(raw,objects=None):
                    xml=native_input_context.input_xml(raw,path)
                    if objects is None:objects=metadata_context.context_objects(case.data['context'])
                    return native_input_context.resolve(xml,{kind+'.'+title:owner},case.image.__getitem__,
                        case.data['platform'],objects)
                with self.assertRaisesRegex(ValueError,'Compiled field path'):
                    bindings(first).check_types(controls[second][1][oid+'.0'])
                if kind=='Document' and mode=='standard':
                    with self.assertRaisesRegex(ValueError,'Compiled field path'):
                        bindings(layout('Ref.Number')).check_types(controls[first][1][oid+'.0'])
                with self.assertRaisesRegex(ValueError,'Unverified field path'):
                    bindings(layout('Rows.MissingField' if tabular else 'MissingField'))
                for invalid in ('Rows[0].Amount','Parent.Code'):
                    malformed=first.replace(('Value.'+initial).encode(),('Value.'+invalid).encode())
                    with self.assertRaisesRegex(ValueError,'Unverified field path'):
                        bindings(malformed)
                extra=(f'<Attribute name="Another" id="2"><Type><v8:Type>{alias}</v8:Type>'
                       '</Type></Attribute></Attributes>')
                mixed=first.replace(b'</Attributes>',extra.encode()).replace(
                    b'</Form>',b'<DataPath>Another.Nested.Value</DataPath></Form>')
                self.assertFalse(bindings(mixed).owners)
                proof=bindings(first).fields
                empty=b'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" version="2.21"><Configuration><ChildObjects/></Configuration></MetaDataObject>'
                if tabular:
                    self.check_sections(bindings,cases[:3],members,owner,case,empty,controls,oid)
                    self.assertEqual(bindings(standalone['Rows.RowsCount']).feature_owners,{members['Rows']:owner})
                    self.assertEqual(bindings(standalone['Rows.TotalQuantity']).feature_owners,
                                     {members['Rows']:owner,members['Rows.Quantity']:owner})
                    with self.assertRaisesRegex(ValueError,'Compiled field path'):
                        bindings(standalone['Rows[0].Text']).check_types(
                            controls[standalone['Rows[2].Text']][1][oid+'.0'])
                    for indexed in ('Rows[0].RowsCount','Rows[1].TotalQuantity'):
                        with self.assertRaisesRegex(ValueError,'Unverified field path'):
                            bindings(layout(indexed,table=False))
                if custom:
                    from dataclasses import replace
                    from xml.etree import ElementTree as ET
                    self.assertEqual(bindings(first).feature_owners,{members[initial]:owner})
                    objects=metadata_context.context_objects(case.data['context'])
                    header=list(objects[owner][0])
                    features=[value for value in header[13][1:] if native.val(value)!=members[initial]]
                    header[13]=[native.atom(len(features)),*features]
                    with self.assertRaisesRegex(ValueError,'Missing owner attribute feature'):
                        bindings(first,{owner:(header,)})
                    files={'Configuration.xml':empty}
                    proofs={'a':proof,'b':bindings(second).fields,'c':proof}
                    compiler_type_context.add_field_owners(files,proofs,case.data['platform'],root_selected=False)
                    self.assertEqual(len(files),2)
                    merged=ET.fromstring(files[case.coverage['objects'][owner]['definition']['path']])
                    fields=merged.findall('.//'+q+'Attribute')
                    for field in fields:
                        self.assertEqual(field.findtext(q+'Properties/'+q+'Use'),
                                         'ForItem' if kind=='Catalog' else None)
                    self.assertEqual([(node.findtext(q+'Properties/'+q+'Name'),node.get('uuid'))
                                      for node in fields],list(members.items()))
                    for pair in ((initial,members[following]),(following,members[initial])):
                        conflict=replace(proof,attributes=(pair,))
                        with self.assertRaisesRegex(ValueError,'Conflicting field identity'):
                            compiler_type_context.add_field_owners({'Configuration.xml':empty},
                                {'a':proof,'b':conflict},case.data['platform'],root_selected=False)
                files={'Configuration.xml':empty}
                with self.assertRaisesRegex(ValueError,'selected configuration root'):
                    compiler_type_context.add_field_owners(files,{path:proof},case.data['platform'],root_selected=True)
                self.assertEqual(files,{'Configuration.xml':empty})
                files[case.coverage['objects'][owner]['definition']['path']]=b'preserve'
                with self.assertRaisesRegex(ValueError,'replace a real declaration'):
                    compiler_type_context.add_field_owners(files,{path:proof},case.data['platform'],root_selected=False)
                original=case.image[owner]
                with model.model.hide_from_export({owner}):
                    model.model.initialize_sparse_copy()
                    for raw in (*cases,plain):
                        model.materialize([oid])
                        file=case.working/path
                        file.write_bytes(raw)
                        addressed=model.model.prepare_addressed(oid,[file],{owner})
                        dto,compiled=model.model.prepare()
                        for result in (dto,addressed):
                            packet=packet_objects(result)
                            self.assertEqual(set(packet),{oid})
                            self.assertEqual({row['id'] for row in result['source_descriptions']},{oid})
                            expected={root:1,owner:1} if raw!=plain else {root:1}
                            self.assertEqual(native.metadata_relations(packet[oid][0][0][14]),expected)
                            if raw!=plain:self.assertEqual(packet[oid][1:],controls[raw])
                        if raw!=plain:
                            model.model.advance(dto,compiled)
                            self.assertEqual(case.image[owner],original)

    def check_sections(self,bindings,cases,members,owner,case,empty,controls,oid):
        from xml.etree import ElementTree as ET
        first,standard,other=cases
        self.assertEqual(bindings(first).feature_owners,{members['Rows']:owner,members['Rows.Text']:owner})
        self.assertEqual(bindings(standard).feature_owners,{members['Rows']:owner})
        with self.assertRaisesRegex(ValueError,'Compiled field path'):
            bindings(first).check_types(controls[other][1][oid+'.0'])
        objects=metadata_context.context_objects(case.data['context'])
        for key in ('Rows','Rows.Text'):
            header=list(objects[owner][0])
            values=[value for value in header[13][1:] if native.val(value)!=members[key]]
            header[13]=[native.atom(len(values)),*values]
            with self.assertRaisesRegex(ValueError,'native tabular section identity|Missing owner attribute feature'):
                bindings(first,{owner:(header,)})
        files={'Configuration.xml':empty}
        proofs={i:bindings(raw).fields for i,raw in enumerate(cases)}
        compiler_type_context.add_field_owners(files,proofs,case.data['platform'],root_selected=False)
        merged=ET.fromstring(files[case.coverage['objects'][owner]['definition']['path']])
        q='{'+xml_namespaces.MD+'}'
        self.assertEqual({row.get('uuid'):[a.get('uuid') for a in row.iter(q+'Attribute')]
                          for row in merged.iter(q+'TabularSection')},
                         {members[name]:[members[name+'.Text']] for name in ('Rows','OtherRows')})
        for section in merged.iter(q+'TabularSection'):
            self.assertEqual(section.findtext(q+'Properties/'+q+'Use'),
                             'ForItem' if merged[0].tag==q+'Catalog' else None)
            for field in section.iter(q+'Attribute'):
                self.assertIsNone(field.find(q+'Properties/'+q+'Use'))
