"""Whole-object lifecycle packets over actual stock-compiled CF records."""
import base64,copy,json,os,re,sys,unittest,uuid
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/partial_structure_preparation.py')).parent))
import commit_artifacts,external_data,ibcmd_backend,metadata_context,native_metadata as native
import partial_preparation,partial_baseline,partial_receipts,repository_baseline,repository_cache
import configuration_commit,configuration_export,packet_builder,xml_compare,xml_namespaces
from test_repository_cache import context,snapshot
import test_partial_structure_compilation as fixture


def packet_objects(dto):
    packet=base64.b64decode(dto['data']);envelope=native.inflate(packet[len(native.SERIALIZER):]);_,pos=native.read_record(envelope,0)
    storage,_=native.read_record(envelope,pos+4);payloads,manifest=external_data.records(storage);result={};pos=2
    for _ in range(int(native.val(manifest[1]))):
        oid=native.val(manifest[pos]);docs=native.Parser(payloads[native.val(manifest[pos+1])].decode('utf-8-sig')).documents()
        body=native.inflate(payloads[native.val(manifest[pos+2])]);count=int(native.val(manifest[pos+3]));pos+=4
        streams={native.val(manifest[i]):native.inflate(payloads[native.val(manifest[i+1])]) for i in range(pos,pos+2*count,2)};pos+=2*count
        result[oid]=(docs,body,streams)
    return result


def source_docs(docs):
    docs=copy.deepcopy(docs);m=docs[0];m[0]=native.atom(5);m[5]=native.atom(2);m[6]=native.atom(1)
    for index in (7,8):m[index]=native.atom(str(uuid.UUID(bytes_le=base64.b64decode(native.val(m[index]))[:16])))
    for i in range(2,len(m[11]),2):m[11][i]=native.atom(str(uuid.UUID(bytes_le=base64.b64decode(native.val(m[11][i]))[:16])))
    return docs


def add_information_register(root_path, *, recorder=False):
    import metadata_structure

    q=configuration_export.Q
    saved=Path(__file__).with_name('fixtures')/'native_register_collections_851.json'
    source=json.loads(saved.read_text(encoding='utf-8'))['request']['object_xml']
    register,scopes=xml_namespaces.parse(source)
    register_id=register[0].get('uuid')
    properties=register[0].find(q+'Properties')
    name=properties.findtext(q+'Name')
    if recorder:
        properties.find(q+'WriteMode').text='RecorderSubordinate'
    children=register[0].find(q+'ChildObjects')
    children[:]=[node for node in children if node.tag not in (q+'Form',q+'Template')]
    for node in properties:
        if (node.text or '').startswith(('InformationRegister.'+name+'.Form.',
                                         'InformationRegister.'+name+'.Template.')):
            node.text=None
    path=root_path.parent/'InformationRegisters'/(name+'.xml')
    path.parent.mkdir(exist_ok=True)
    path.write_text(xml_namespaces.render(register,source,scopes),encoding='utf-8')
    source=root_path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(source)
    children=tree[0].find(q+'ChildObjects')
    ET.SubElement(children,q+'InformationRegister').text=name
    order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
    children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
    root_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    return register_id,name,path


def document_movement_form(root_path, document_path, add_form):
    import compiled_graph
    import xml_qnames
    from test_form_reference_types import local_column_form,platform_form

    register_id,name,_=add_information_register(root_path,recorder=True)
    q=configuration_export.Q
    source=document_path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(source)
    owner=tree[0]
    document_id=owner.get('uuid')
    doc_type='cfg:DocumentObject.'+owner.findtext(q+'Properties/'+q+'Name')
    records=owner.find(q+'Properties/'+q+'RegisterRecords')
    ET.SubElement(records,compiled_graph.XR+'Item',{xml_qnames.XSI+'type':'xr:MDObjectRef'}).text='InformationRegister.'+name
    document_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    form=add_form(document_path,'MovementForm')
    layout=document_path.with_suffix('')/'Forms/MovementForm/Ext/Form.xml'
    original=layout.read_text(encoding='utf-8-sig')
    defaults=('\t<AutoTime>CurrentOrLast</AutoTime>\n\t<UsePostingMode>Auto</UsePostingMode>\n'
              '\t<RepostOnWrite>true</RepostOnWrite>\n')
    table='RegisterRecords.'+name
    target=local_column_form(original,doc_type,'LocalFlag',table)
    field=('\t\t<InputField name="MovementLine" id="201">\n'
           f'\t\t\t<DataPath>PlatformValue.{table}.LineNumber</DataPath>\n'
           '\t\t\t<ContextMenu name="MovementLineContextMenu" id="202"/>\n'
           '\t\t\t<ExtendedTooltip name="MovementLineExtendedTooltip" id="203"/>\n\t\t</InputField>\n')
    target=target.replace('</ChildItems>',field+'</ChildItems>',1)
    target=target.replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
    layout.write_text(target,encoding='utf-8')
    plain=platform_form(original,doc_type,main=True).replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
    return document_id,register_id,form,layout,plain


def document_tabular_form(document_path, add_form, *, catalog_name=None):
    from test_form_reference_types import platform_form
    from test_partial_inline import tabular_section

    q=configuration_export.Q
    source=document_path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(source)
    document=tree[0]
    name=document.findtext(q+'Properties/'+q+'Name')
    section=tabular_section('Document',name)
    table=section.findtext(q+'Properties/'+q+'Name')
    column=section.find(q+'ChildObjects/'+q+'Attribute/'+q+'Properties')
    field=column.findtext(q+'Name')
    values=column.find(q+'Type');values[:]=[]
    core='{'+xml_namespaces.CORE+'}'
    type_name='cfg:CatalogRef.'+catalog_name if catalog_name else 'xs:decimal'
    ET.SubElement(values,core+'Type').text=type_name
    if catalog_name is None:
        qualifiers=ET.SubElement(values,core+'NumberQualifiers')
        for qualifier,value in (('Digits','12'),('FractionDigits','2'),('AllowedSign','Any')):
            ET.SubElement(qualifiers,core+qualifier).text=value
    tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
    tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
    document.find(q+'ChildObjects').append(section)
    document_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    form_name='ForeignColumnForm' if catalog_name else 'AggregatesForm'
    form_id=add_form(document_path,form_name)
    path=document_path.with_suffix('')/'Forms'/form_name/'Ext/Form.xml'
    xml=platform_form(path.read_text(encoding='utf-8-sig'),'cfg:DocumentObject.'+name,main=True)
    defaults=('\t<AutoTime>CurrentOrLast</AutoTime>\n\t<UsePostingMode>Auto</UsePostingMode>\n'
              '\t<RepostOnWrite>true</RepostOnWrite>\n')
    def field_control(name,id_,data_path):
        return (f'\t\t<InputField name="{name}" id="{id_}">\n'
                f'\t\t\t<DataPath>{data_path}</DataPath>\n'
                f'\t\t\t<ContextMenu name="{name}ContextMenu" id="{id_+1}"/>\n'
                f'\t\t\t<ExtendedTooltip name="{name}ExtendedTooltip" id="{id_+2}"/>\n'
                '\t\t</InputField>\n')

    binding='PlatformValue.'+table+'.'+field
    if catalog_name:
        controls=field_control('ReferencedCode',101,binding+'.Code')
    else:
        controls=field_control('TotalValue',101,'PlatformValue.'+table+'.Total'+field)
        controls+=field_control('RowsCountValue',104,'PlatformValue.'+table+'.RowsCount')
    controls='\t<ChildItems>\n'+controls+'\t</ChildItems>\n'
    xml=xml.replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
    path.write_text(xml.replace('\t<Attributes>',controls+'\t<Attributes>',1),encoding='utf-8')
    return document.get('uuid'),form_id,path,binding


def common_attribute_form(directory, document, add_form):
    name='FixtureShared';oid=str(uuid.uuid4())
    owner,form,path,binding=document_tabular_form(document,add_form)
    q=configuration_export.Q
    document_name=ET.fromstring(document.read_bytes())[0].findtext(q+'Properties/'+q+'Name')
    declaration=directory/'CommonAttributes'/f'{name}.xml'
    declaration.parent.mkdir(exist_ok=True)
    declaration.write_text(f'''<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"
        xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xs="http://www.w3.org/2001/XMLSchema"
        xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">
        <CommonAttribute uuid="{oid}"><Properties>
        <Name>{name}</Name><Synonym/><Comment/>
        <Type><v8:Type>xs:string</v8:Type><v8:StringQualifiers><v8:Length>0</v8:Length>
          <v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers></Type>
        <PasswordMode>false</PasswordMode><Format/><EditFormat/><ToolTip/><MarkNegatives>false</MarkNegatives>
        <Mask/><MultiLine>false</MultiLine><ExtendedEdit>false</ExtendedEdit><MinValue xsi:nil="true"/>
        <MaxValue xsi:nil="true"/><FillFromFillingValue>false</FillFromFillingValue><FillValue xsi:type="xs:string"/>
        <FillChecking>DontCheck</FillChecking><ChoiceFoldersAndItems>Items</ChoiceFoldersAndItems>
        <ChoiceParameterLinks/><ChoiceParameters/><QuickChoice>Auto</QuickChoice><CreateOnInput>Auto</CreateOnInput>
        <ChoiceForm/><LinkByType/><ChoiceHistoryOnInput>Auto</ChoiceHistoryOnInput>
        <Content><xr:Item><xr:Metadata>Document.{document_name}</xr:Metadata><xr:Use>Use</xr:Use>
          <xr:ConditionalSeparation/></xr:Item></Content><AutoUse>DontUse</AutoUse><DataSeparation>DontUse</DataSeparation>
        <SeparatedDataUse>Independently</SeparatedDataUse><DataSeparationValue/><DataSeparationUse/><ConditionalSeparation/>
        <UsersSeparation>DontUse</UsersSeparation><AuthenticationSeparation>DontUse</AuthenticationSeparation>
        <ConfigurationExtensionsSeparation>DontUse</ConfigurationExtensionsSeparation><Indexing>DontIndex</Indexing>
        <FullTextSearch>Use</FullTextSearch><DataHistory>Use</DataHistory>
        </Properties></CommonAttribute></MetaDataObject>''',encoding='utf-8')
    config=directory/'Configuration.xml'
    raw=config.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
    children=tree[0].find(q+'ChildObjects')
    position=next(i for i,child in enumerate(children) if child.tag!=q+'Language')
    added=ET.Element(q+'CommonAttribute');added.text=name
    children.insert(position,added)
    config.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
    table,column=binding.split('.')[1:]
    xml=path.read_text(encoding='utf-8-sig').replace(f'PlatformValue.{table}.Total{column}',f'PlatformValue.{name}')
    path.write_text(xml,encoding='utf-8')
    return owner,form,oid,path,declaration


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialStoredPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.PartialStoredCompilationTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups);self.case=self.fixture.case
        # The saved capture has only selected stream payloads. Model current
        # complete source snapshots with its real CF, versions and metadata.
        for oid,docs in metadata_context.context_objects(self.case.data['context']).items():
            streams={native.val(key):self.case.image[native.val(key)] for key in docs[0][11][1::2]}
            self.case.data['snapshots'][oid]=snapshot(oid,docs,self.case.image[oid],streams)

    def request(self,result):
        return dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(result['review_file']).parent),
            review_sha256=result['review_sha256'],repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
            repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],
            context=self.case.data['context'],snapshots=self.case.data['snapshots'])

    def prepare(self):
        compiled=self.fixture.compile();dto=partial_preparation.prepare(self.request(compiled));return dto,compiled

    def advance(self,dto,compiled):
        update=partial_receipts.register(dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],executable=self.case.compiler,python=sys.executable),dto,base64.b64decode(dto['data']))
        self.last_update=update
        objects=metadata_context.context_objects(self.case.data['context'])
        for oid in dto['removed_ids']:objects.pop(oid)
        for oid,(docs,_,_) in packet_objects(dto).items():objects[oid]=source_docs(docs)
        state,_=self.case.cache.load_state();state=copy.deepcopy(state);state['objects']=repository_cache.inventory(context(objects))[1]
        state['repository_version']=str(uuid.uuid4());image=ibcmd_backend.read_cf(Path(compiled['compiled_cf']))
        image['versions']=repository_cache.service_versions(image,state['objects']);published=self.case.cache.publish(image,state)
        self.case.image=image;self.case.data.update(context=context(objects),repository_version=state['repository_version'])
        self.case.data['snapshots']={oid:snapshot(oid,docs,image[oid],{native.val(key):image[native.val(key)] for key in docs[0][11][1::2]}) for oid,docs in objects.items()}
        result=repository_baseline.run(dict(update,mode='advance',generation=published['generation'],packet=dto['data']))
        self.case.basis=result;self.case.coverage=partial_baseline.verify(Path(result['manifest_file']).parent,result,all_files=True)
        self.fixture.root=self.case.working/'Configuration.xml'
        return result

    def verify_packet(self,dto,compiled):
        sent=packet_objects(dto);image=ibcmd_backend.read_cf(Path(compiled['compiled_cf']))
        self.assertEqual(set(sent),set(dto['changed_ids'])|set(dto['new_ids']))
        for oid,(docs,body,streams) in sent.items():
            self.assertEqual(body,image[oid])
            for key,raw in streams.items():self.assertEqual(raw,image[key])
            saved=source_docs(docs);all_streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
            proof=next(row for row in dto['verification'] if row['id']==oid)
            commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,saved,body,all_streams)),oid,proof)
        return sent

    def test_new_catalog_uses_shared_allocation_graph_and_exact_native_streams(self):
        oid,_=self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();self.assertEqual(dto['new_ids'],[oid])
        sent=self.verify_packet(dto,compiled);self.assertIn(oid,dict(metadata_context.children(sent[self.case.ids['Configuration']][0][0])))
        self.assertTrue(dto['review']['packet_ready']);self.assertFalse(dto['review']['committed'])

    def check_partial_form_constants_set(self, *, opaque_root=False):
        import metadata_identifiers
        import native_configuration_reader
        import compiled_graph
        from test_form_reference_types import constants_set_form

        form_id=self.case.ids['CommonForm']
        root=self.case.ids['Configuration']
        if opaque_root:
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
        objects=metadata_context.context_objects(self.case.data['context'])
        const_class=metadata_identifiers.class_id('Constant')
        constant=next(oid for oid,docs in objects.items() if native.val(docs[0][2])==const_class)
        root_body=native.Parser(self.case.image[root].decode('utf-8-sig')).documents()
        groups=native_configuration_reader.contained_objects(root_body,root,self.case.data['platform'])
        group=groups[metadata_identifiers.group_id('Main')]
        path=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        edited=constants_set_form(original,main=True,constant=native.val(objects[constant][0][9]))
        for text,expected in ((edited,1),(original,None)):
            path.write_text(text,encoding='utf-8')
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{form_id})
            relations=native.metadata_relations(sent[form_id][0][0][14])
            self.assertEqual(relations.get(constant),expected)
            self.assertEqual(relations.get(group),expected)
            self.assertEqual(relations[root],1)
            self.advance(dto,compiled)
        if opaque_root:
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            invalid=copy.deepcopy(objects)
            invalid[root][0][13][1]=native.atom(uuid.uuid4())
            index=compiled_graph.TypeIndex({}, {root:self.case.image[root]},self.case.data['platform'],
                                           context=invalid,native_group_root=root)
            with self.assertRaisesRegex(ValueError,'Native type-group root features differ from context'):
                index.reference('cfg:ConstantsSet')

    def test_partial_form_constants_set_uses_native_dependency_flags(self):
        self.check_partial_form_constants_set()

    def test_partial_form_constants_set_proves_main_from_opaque_root(self):
        root=self.case.ids['Configuration']
        self.initialize_opaque_root('constants-native-root',{root})
        with self.hide_from_export({root}):
            self.check_partial_form_constants_set(opaque_root=True)

    def test_partial_form_dynamic_list_and_any_reference_with_an_opaque_root(self):
        import metadata_identifiers
        import metadata_type_sets as types
        import native_configuration_reader
        from test_form_reference_types import independent_main_form,platform_form,settings_composer_form

        root=self.case.ids['Configuration']
        form_id=self.case.ids['CommonForm']
        catalog=self.case.ids['Catalog']
        self.initialize_opaque_root('dynamic-list-opaque-root',{root})
        xml=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        original=xml.read_text(encoding='utf-8-sig')
        body=native.Parser(self.case.image[root].decode('utf-8-sig')).documents()
        general=native_configuration_reader.contained_objects(body,root,self.case.data['platform'])[metadata_identifiers.group_id('General')]
        catalog_name=self.case.coverage['objects'][catalog]['definition']['name']
        plans=((platform_form(original,types.DYNAMIC_LIST,main=True,table='Catalog.'+catalog_name),catalog),
               (independent_main_form(original,'cfg:CatalogObject.'+catalog_name),catalog),
               (independent_main_form(original,'xs:string'),None),
               (settings_composer_form(original),None),
               (platform_form(original,types.ANY_IB_REF).replace(types.ANY_IB_REF,'cfg:AnyRef'),general),(original,None))
        with self.hide_from_export({root}), mock.patch('native_form_reader.object_paths',
                side_effect=AssertionError('An independent form must not inspect owner fields')):
            for target,dependency in plans:
                xml.write_text(target,encoding='utf-8')
                dto,compiled=self.prepare()
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(set(sent),{form_id})
                relations=native.metadata_relations(sent[form_id][0][0][14])
                self.assertEqual(relations[root],1)
                for oid in (catalog,general):
                    self.assertEqual(relations.get(oid),1 if dependency==oid else None)
                self.advance(dto,compiled)
                self.assertIsNone(self.case.coverage['objects'][root]['definition'])

    def test_partial_packet_keeps_a_local_column_of_a_native_table(self):
        from test_form_reference_types import local_column_form
        from test_partial_inline import append_catalog_table

        catalog=self.case.materialize('Catalog')
        catalog_name,table=append_catalog_table(catalog)
        form_id=self.add_owned_form(catalog,'LocalColumnForm')
        layout=catalog.with_suffix('')/'Forms/LocalColumnForm/Ext/Form.xml'
        target=local_column_form(layout.read_text(encoding='utf-8-sig'),
                                 'cfg:CatalogObject.'+catalog_name,'LocalFlag',table)
        layout.write_text(target,encoding='utf-8')
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[form_id])
        self.assertEqual(dto['changed_ids'],[self.case.ids['Catalog']])
        self.assertIn(form_id+'.0',sent[form_id][2])

    def test_partial_packet_preserves_the_document_movement_form_and_register_link(self):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        doc_id,register_id,form_id,path,plain=document_movement_form(
            self.fixture.root,document,self.add_owned_form)
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['new_ids']),{register_id,form_id})
        self.assertEqual(native.metadata_relations(sent[doc_id][0][0][14])[register_id],0)
        self.assertEqual(native.metadata_relations(sent[form_id][0][0][14]),{doc_id:1,register_id:1})
        self.advance(dto,compiled)
        path.write_text(plain,encoding='utf-8')
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['changed_ids'],[form_id])
        self.assertEqual(native.metadata_relations(sent[form_id][0][0][14]),{doc_id:1})

    def test_partial_document_form_reconciles_a_reference_crossing(self):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        document=self.case.materialize('Document')
        owner,form,path,binding=document_tabular_form(document,self.add_owned_form,catalog_name=name)
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(native.metadata_relations(sent[owner][0][0][14])[catalog],0)
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1,catalog:1})
        self.advance(dto,compiled)
        xml=path.read_text(encoding='utf-8')
        path.write_text(xml.replace(binding+'.Code',binding),encoding='utf-8')
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1})
        self.advance(dto,compiled)
        section,field=binding.rsplit('.',1)
        path.write_text(xml.replace(binding+'.Code',section+'[2].'+field+'.Code'),encoding='utf-8')
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1,catalog:1})
        self.assertIn(catalog,dto['review']['dependency_ids'])
        self.advance(dto,compiled)
        from test_form_reference_types import platform_form

        common=self.case.ids['CommonForm']
        common_path=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        document_name=self.case.coverage['objects'][owner]['definition']['name']
        xml=platform_form(common_path.read_text(encoding='utf-8-sig'),'cfg:DocumentObject.'+document_name,main=True)
        field_path=section+'[2].'+field+'.Code'
        control=('<ChildItems><InputField name="Indexed" id="101"><DataPath>'+field_path+'</DataPath>'
                 '<ContextMenu name="IndexedContextMenu" id="102"/>'
                 '<ExtendedTooltip name="IndexedExtendedTooltip" id="103"/></InputField></ChildItems>\n')
        defaults='<AutoTime>CurrentOrLast</AutoTime><UsePostingMode>Auto</UsePostingMode><RepostOnWrite>true</RepostOnWrite>\n'
        xml=xml.replace('\t<Attributes>',control+'\t<Attributes>',1).replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
        common_path.write_text(xml,encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[common])
        sent=self.verify_packet(dto,compiled)
        graph=native.metadata_relations(sent[common][0][0][14])
        self.assertEqual(graph[catalog],1)
        self.assertIn(owner,graph)

    def test_partial_form_reconciles_an_explicit_common_attribute(self):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                      if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,attribute,path,declaration=common_attribute_form(self.case.working,document,self.add_owned_form)
        dto,compiled=self.prepare()
        self.assertEqual(set(dto['new_ids']),{attribute,form})
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1,attribute:1})
        self.advance(dto,compiled)
        settings=declaration.read_text(encoding='utf-8')
        declaration.write_text(settings.replace('<xr:Use>Use</xr:Use>','<xr:Use>DontUse</xr:Use>'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Unavailable native common attribute in form'):
            self.prepare()
        declaration.write_text(settings,encoding='utf-8')
        original=path.read_text(encoding='utf-8')
        path.write_text(original.replace('PlatformValue.FixtureShared','PlatformValue.Number'),encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1})
        self.advance(dto,compiled)
        path.write_text(original,encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[form])
        self.assertIn(attribute,dto['review']['dependency_ids'])
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1,attribute:1})
        relative=path.relative_to(self.case.working)
        root=self.case.ids['Configuration']
        self.initialize_opaque_root('common-attribute-opaque-root',{root})
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),
                                          baseline_id=self.case.basis['baseline_id'],object_ids=[form]))
        (self.case.working/relative).write_text(original,encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[form])
        self.assertTrue({root,attribute}<=set(dto['review']['dependency_ids']))
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1,attribute:1})

    def test_partial_structure_checks_retained_common_attribute_binding(self):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                      if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,_,path,declaration=common_attribute_form(self.case.working,document,self.add_owned_form)
        dto,compiled=self.prepare()
        self.advance(dto,compiled)
        name='NewAlongsideCommonAttribute'
        catalog,_=self.fixture.clone('Catalog',name,register=False)
        root=self.fixture.root
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=configuration_export.Q;children=tree[0].find(q+'ChildObjects')
        position=max(i for i,node in enumerate(children) if node.tag==q+'Catalog')+1
        child=ET.Element(q+'Catalog');child.text=name;children.insert(position,child)
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        settings=declaration.read_text(encoding='utf-8')
        declaration.write_text(settings.replace('<xr:Use>Use</xr:Use>','<xr:Use>DontUse</xr:Use>'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Unavailable native common attribute in form'):
            self.prepare()
        xml=path.read_text(encoding='utf-8')
        path.write_text(xml.replace('PlatformValue.FixtureShared','PlatformValue.Number'),encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[catalog])
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1})

    def add_second_form_with_opaque_common_attribute_member(self,*,opaque_root=False,add_form=True,hidden_ids=()):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                      if row['definition'] and row['definition']['kind']=='Document')
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        document=self.case.materialize('Document')
        owner,_,attribute,path,declaration=common_attribute_form(self.case.working,document,self.add_owned_form)
        layout=path.read_bytes()
        extra=('<xr:Item><xr:Metadata>Catalog.'+name+'</xr:Metadata><xr:Use>Use</xr:Use>'
               '<xr:ConditionalSeparation/></xr:Item>')
        declaration.write_text(declaration.read_text(encoding='utf-8').replace('</Content>',extra+'</Content>'),encoding='utf-8')
        dto,compiled=self.prepare()
        self.advance(dto,compiled)
        root=self.case.ids['Configuration']
        if opaque_root:
            self.initialize_opaque_root('common-attribute-opaque-root',{root,catalog,*hidden_ids})
        else:
            with self.hide_from_export({catalog,*hidden_ids}):self.initialize_sparse_copy()
        self.assertIsNone(self.case.coverage['objects'][catalog]['definition'])
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),
                                          baseline_id=self.case.basis['baseline_id'],object_ids=[attribute]))
        if not add_form:return owner,None,attribute,catalog
        document=self.case.materialize('Document')
        form=self.add_owned_form(document,'SecondSharedForm')
        path=document.with_suffix('')/'Forms/SecondSharedForm/Ext/Form.xml'
        path.write_bytes(layout)
        return owner,form,attribute,catalog

    def test_contextual_common_attribute_keeps_opaque_members_out_of_form_compilation(self):
        owner,form,attribute,catalog=self.add_second_form_with_opaque_common_attribute_member()
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[form])
        self.assertNotIn(attribute,dto['changed_ids'])
        used=compiled['compilation_context']['object_ids']
        self.assertIn(attribute,used)
        self.assertNotIn(catalog,used)
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1,attribute:1})
        state,source=self.case.cache.load_state()
        old,_=ibcmd_backend.record_fingerprints(source)
        new,service=ibcmd_backend.record_fingerprints(compiled['compiled_cf'])
        versions=repository_cache.versions(service['versions'])
        for oid in (attribute,catalog):
            self.assertEqual(old[oid],new[oid])
            self.assertEqual(versions[oid],state['objects'][oid]['local'])

    def edit_common_attribute(self,attribute,*,member_use=None):
        relative=self.case.coverage['objects'][attribute]['definition']['path']
        declaration=self.case.working/relative
        text=declaration.read_text(encoding='utf-8-sig')
        xml,scopes=xml_namespaces.parse(text)
        q=configuration_export.Q
        properties=xml[0].find(q+'Properties')
        properties.find(q+'Comment').text='Whole common attribute'
        if member_use is not None:
            xr='{http://v8.1c.ru/8.3/xcf/readable}'
            member=next(row for row in properties.find(q+'Content') if row.findtext(xr+'Metadata','').startswith('Catalog.'))
            member.find(xr+'Use').text=member_use
        declaration.write_text(xml_namespaces.render(xml,text,scopes),encoding='utf-8')
        return relative,declaration

    def verify_common_attribute_packet(self,*,opaque_root,member_use=None):
        owner,form,attribute,catalog=self.add_second_form_with_opaque_common_attribute_member(opaque_root=opaque_root)
        relative,declaration=self.edit_common_attribute(attribute,member_use=member_use)
        target=declaration.read_bytes()
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(set(dto['changed_ids']),{owner,attribute})
        compilation_context=compiled['compilation_context']
        self.assertEqual(list(compilation_context['common_attribute_references'].values()),
                         [dict(id=catalog,class_id=self.case.coverage['objects'][catalog]['class_id'])])
        self.assertNotIn(catalog,compilation_context['object_ids'])
        self.assertNotEqual(compilation_context['files'][relative]['sha256'],repository_cache.digest(target))
        self.assertEqual(declaration.read_bytes(),target)
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1,attribute:1})
        self.assertEqual(native.metadata_relations(sent[attribute][0][0][14])[catalog],1)
        _,source=self.case.cache.load_state()
        old,old_service=ibcmd_backend.record_fingerprints(source)
        new,service=ibcmd_backend.record_fingerprints(compiled['compiled_cf'])
        before=repository_cache.versions(old_service['versions']);after=repository_cache.versions(service['versions'])
        for oid in (catalog,self.case.ids['Configuration']):
            self.assertEqual(old[oid],new[oid])
            self.assertEqual(before[oid],after[oid])
        self.assertNotEqual(old[attribute],new[attribute])
        options=dict(compiler=dict(backend='ibcmd',executable=self.case.compiler,base_cf=str(source)))
        with ibcmd_backend.Compiler(options) as compiler:
            exported=compiler.work/'verified'
            compiler.export_configuration(compiled['compiled_cf'],exported,self.case.data['platform'],allow_partial=True)
            self.assertTrue(xml_compare.file_equal(relative,declaration.read_bytes(),(exported/relative).read_bytes()))
        import partial_structure_preparation
        forged=copy.deepcopy(compiled)
        forged['compilation_context'].pop('common_attribute_references')
        with self.assertRaisesRegex(ValueError,'compilation context changed'):
            partial_structure_preparation.reviewed_structure(forged,self.case.coverage,Path(self.case.basis['baseline_directory']),
                Path(compiled['review_file']).parent/'submitted',source=source)

        current=metadata_context.context_objects(self.case.data['context'])
        current[catalog][0][9]=native.atom('RenamedCatalog',True)
        with self.assertRaisesRegex(ValueError,'Common attribute member identity changed'):
            partial_preparation.prepare(dict(self.request(compiled),context=context(current)))

    def test_whole_common_attribute_with_opaque_member_and_new_form(self):
        self.verify_common_attribute_packet(opaque_root=False)

    def test_whole_common_attribute_changes_opaque_member_and_adds_form_without_root_xml(self):
        self.verify_common_attribute_packet(opaque_root=True,member_use='DontUse')

    def test_whole_common_attribute_changes_opaque_member_without_structural_edits(self):
        _,_,attribute,catalog=self.add_second_form_with_opaque_common_attribute_member(add_form=False)
        self.edit_common_attribute(attribute,member_use='DontUse')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[attribute])
        self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-metadata')
        references=compiled['compilation_context']['common_attribute_references']
        self.assertEqual({row['id'] for row in references.values()},{catalog})
        self.verify_packet(dto,compiled)

    def test_new_common_attribute_can_include_an_opaque_member(self):
        _,_,_,catalog=self.add_second_form_with_opaque_common_attribute_member(add_form=False)
        attribute,declaration=self.fixture.clone('CommonAttribute','NewCommonAttributeWithOpaqueMember')
        target=declaration.read_bytes()
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[attribute])
        self.assertEqual(dto['changed_ids'],[self.case.ids['Configuration']])
        references=compiled['compilation_context']['common_attribute_references']
        self.assertEqual({row['id'] for row in references.values()},{catalog})
        self.assertEqual(declaration.read_bytes(),target)
        self.verify_packet(dto,compiled)

    def add_separation_parameter(self,name,type_name):
        oid=str(uuid.uuid4())
        suffix=('<v8:StringQualifiers><v8:Length>0</v8:Length><v8:AllowedLength>Variable</v8:AllowedLength>'
                '</v8:StringQualifiers>' if type_name=='string' else '')
        path=self.case.working/'SessionParameters'/f'{name}.xml'
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'''<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"
 xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:v8="http://v8.1c.ru/8.1/data/core" version="2.21">
 <SessionParameter uuid="{oid}"><Properties><Name>{name}</Name><Synonym/><Comment/><Type>
 <v8:Type>xs:{type_name}</v8:Type>{suffix}</Type></Properties></SessionParameter></MetaDataObject>''',encoding='utf-8')
        root=self.fixture.root
        text=root.read_text(encoding='utf-8-sig')
        xml,scopes=xml_namespaces.parse(text)
        q=configuration_export.Q
        ET.SubElement(xml[0].find(q+'ChildObjects'),q+'SessionParameter').text=name
        root.write_text(xml_namespaces.render(xml,text,scopes),encoding='utf-8')
        return oid

    def add_separation_constant(self,name):
        oid,constant=self.fixture.clone('Constant',name)
        text=constant.read_text(encoding='utf-8')
        xml,scopes=xml_namespaces.parse(text)
        q=configuration_export.Q
        core='{http://v8.1c.ru/8.1/data/core}'
        declared=xml[0].find(q+'Properties/'+q+'Type')
        type_node=declared.find(core+'Type')
        type_node.text=type_node.text.partition(':')[0]+':boolean'
        declared[:]=[type_node]
        constant.write_text(xml_namespaces.render(xml,text,scopes),encoding='utf-8')
        return oid

    def prepare_addressed(self,owner,paths,native_only,*,preloaded=False):
        import object_commit,object_xml_changes
        working=self.case.work/('addressed-'+uuid.uuid4().hex)
        for path in paths:
            target=working/path.relative_to(self.case.working)
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(path.read_bytes())
        source_context=self.case.data['context']
        graph=metadata_context.context_objects(source_context)
        header=graph[owner][0]
        description=dict(id=owner,class_id=native.val(header[2]),parent_id=native.val(header[3]),name=native.val(header[9]),
                         version=int(native.val(header[5])),deleted=False)
        sources=dict(context=source_context,snapshots=[],repository='fixture',repository_id=self.case.data['repository_id'],
                     repository_version=self.case.data['repository_version'],description=description)
        if preloaded:
            sources['snapshots']=[snapshot(owner,graph[owner],self.case.image[owner],{})]
        request=dict(object_id=owner,expected_version=description['version'],platform=self.case.data['platform'],
                     sources=sources,executable=self.case.compiler,directory=str(working))
        reads=set()

        def fetch(ids,streams):
            self.assertFalse(any(stream['owner_id'] in native_only for stream in streams))
            reads.update(ids)
            return dict(sources,platform=request['platform'],repository_version_after=sources['repository_version'],
                        snapshots={oid:snapshot(oid,graph[oid],self.case.image[oid],
                            {row['name']:self.case.image[row['name']] for row in streams if row['owner_id']==oid}) for oid in ids})

        export=object_xml_changes.export
        def export_available(executable,platform,source,oid,*args,**kwargs):
            if oid in native_only:
                raise object_xml_changes.ExportUnavailable('Fixture native-only declaration')
            return export(executable,platform,source,oid,*args,**kwargs)

        with mock.patch.object(object_xml_changes,'export',export_available):
            dto=object_commit.prepare(request,fetcher=fetch)
        self.assertFalse(dto['review']['complete_cf_required'])
        self.assertTrue(reads&native_only)
        return dto

    def test_common_attribute_separation_binds_opaque_parameters_and_condition(self):
        q=configuration_export.Q
        xr='{http://v8.1c.ru/8.3/xcf/readable}'
        condition=self.add_separation_constant('FixtureSeparationCondition')
        active=self.add_separation_constant('FixtureActiveRuleCondition')
        excluded=self.add_separation_constant('FixtureExcludedRuleCondition')
        use=self.add_separation_parameter('FixtureActivateSeparation','boolean')
        value=self.add_separation_parameter('FixtureSeparationValue','string')
        hidden={condition,active,excluded,use,value}
        owner,form,attribute,catalog=self.add_second_form_with_opaque_common_attribute_member(hidden_ids=hidden)
        relative=self.case.coverage['objects'][attribute]['definition']['path']
        declaration=self.case.working/relative

        def change(add_links):
            raw=declaration.read_text(encoding='utf-8-sig')
            tree,bindings=xml_namespaces.parse(raw)
            properties=tree[0].find(q+'Properties')
            content=properties.find(q+'Content')
            condition_name='Constant.FixtureSeparationCondition'
            if add_links:
                member=ET.SubElement(content,xr+'Item')
                ET.SubElement(member,xr+'Metadata').text=condition_name
                ET.SubElement(member,xr+'Use').text='DontUse'
                ET.SubElement(member,xr+'ConditionalSeparation')
            properties.find(q+'DataSeparation').text='Separate' if add_links else 'DontUse'
            properties.find(q+'SeparatedDataUse').text='IndependentlyAndSimultaneously' if add_links else 'Independently'
            properties.find(q+'DataSeparationUse').text='SessionParameter.FixtureActivateSeparation' if add_links else None
            properties.find(q+'DataSeparationValue').text='SessionParameter.FixtureSeparationValue' if add_links else None
            properties.find(q+'ConditionalSeparation').text=condition_name if add_links else None
            next(row for row in content if row.findtext(xr+'Metadata','').startswith('Catalog.')).find(
                xr+'ConditionalSeparation').text='Constant.FixtureExcludedRuleCondition' if add_links else None
            next(row for row in content if row.findtext(xr+'Metadata','').startswith('Document.')).find(
                xr+'ConditionalSeparation').text='Constant.FixtureActiveRuleCondition' if add_links else None
            declaration.write_text(xml_namespaces.render(tree,raw,bindings),encoding='utf-8')

        for add_links in (True,False):
            with self.subTest(add_links=add_links):
                change(add_links)
                expected={owner:1,catalog:1,self.case.ids['Configuration']:1,condition:0 if add_links else 1}
                if add_links:expected.update({use:0,value:0,active:0,excluded:0})
                addressed=self.prepare_addressed(attribute,[declaration],hidden|{catalog},preloaded=not add_links)
                sent=packet_objects(addressed)
                self.assertEqual(set(sent),{attribute})
                self.assertEqual(native.metadata_relations(sent[attribute][0][0][14]),expected)
                dto,compiled=self.prepare()
                self.assertEqual(set(dto['changed_ids']),{attribute,owner} if add_links else {attribute})
                self.assertEqual(dto.get('new_ids',[]),[form] if add_links else [])
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(native.metadata_relations(sent[attribute][0][0][14]),expected)
                references=compiled['compilation_context']['common_attribute_references']
                self.assertEqual({row['id'] for row in references.values()},(hidden if add_links else {condition})|{catalog})
                with self.hide_from_export(hidden|{catalog}):self.advance(dto,compiled)
                if add_links:
                    document=self.case.materialize('Document')
                    layout=document.with_suffix('')/'Forms/SecondSharedForm/Ext/Form.xml'
                    new=self.add_owned_form(document,'ThirdSharedForm')
                    target=document.with_suffix('')/'Forms/ThirdSharedForm/Ext/Form.xml'
                    target.write_bytes(layout.read_bytes())
                    form_file=target.parent.parent.with_suffix('.xml')
                    addressed=self.prepare_addressed(owner,[document,form_file,target],hidden|{catalog})
                    sent=packet_objects(addressed)
                    self.assertEqual(set(sent),{owner,new})
                    self.assertEqual(native.metadata_relations(sent[new][0][0][14]),{owner:1,attribute:1})
                    addressed_refs=addressed['review']['compilation_context']['common_attribute_references']
                    self.assertEqual({row['id'] for row in addressed_refs.values()},{condition,active,use,value})
                    original=declaration.read_bytes()
                    _,source=self.case.cache.load_state()
                    dto,compiled=self.prepare()
                    self.assertEqual(dto['changed_ids'],[owner])
                    self.assertEqual(dto['new_ids'],[new])
                    compilation_context=compiled['compilation_context']
                    self.assertIn(attribute,compilation_context['context_ids'])
                    references=compilation_context['common_attribute_references']
                    self.assertEqual({row['id'] for row in references.values()},{condition,active,use,value})
                    self.assertEqual(declaration.read_bytes(),original)
                    sent=self.verify_packet(dto,compiled)
                    self.assertEqual(native.metadata_relations(sent[new][0][0][14]),{owner:1,attribute:1})
                    old,service=ibcmd_backend.record_fingerprints(source)
                    before=repository_cache.versions(service['versions'])
                    latest,service=ibcmd_backend.record_fingerprints(compiled['compiled_cf'])
                    after=repository_cache.versions(service['versions'])
                    for oid in hidden|{catalog,attribute}:
                        self.assertEqual((old[oid],before[oid]),(latest[oid],after[oid]))
                    with self.hide_from_export(hidden|{catalog}):self.advance(dto,compiled)

    def test_whole_common_attribute_with_opaque_member_rejects_inexact_export(self):
        _,_,attribute,_=self.add_second_form_with_opaque_common_attribute_member()
        relative,_=self.edit_common_attribute(attribute,member_use='DontUse')
        export=ibcmd_backend.Compiler.export_configuration

        def wrong_xml(compiler,cf,directory,*args,**kwargs):
            report=export(compiler,cf,directory,*args,**kwargs)
            if Path(cf).name=='compiled.cf':
                path=Path(directory)/relative
                path.write_bytes(path.read_bytes().replace(b'Whole common attribute',b'Omitted change'))
            return report

        with mock.patch.object(ibcmd_backend.Compiler,'export_configuration',wrong_xml):
            with self.assertRaisesRegex(ValueError,'Compiled partial owner differs from whole target file'):
                self.fixture.compile()

    def test_partial_grouped_reference_sets_use_native_groups_without_root_xml(self):
        import metadata_identifiers
        import metadata_type_references
        import metadata_type_sets
        import native_configuration_reader
        import native_form_reader
        from test_form_reference_types import platform_form

        root=self.case.ids['Configuration']
        form_id=self.case.ids['CommonForm']
        self.initialize_opaque_root('grouped-references-opaque-root',{root})
        path=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        body=native.Parser(self.case.image[root].decode('utf-8-sig')).documents()
        groups=native_configuration_reader.contained_objects(body,root,self.case.data['platform'])
        mixed_refs=('cfg:CatalogRef','cfg:ReportBuilder')
        steps=(
            (('cfg:CatalogRef',),('Main',)),
            (('cfg:DocumentRef',),('Main',)),
            (('cfg:ExchangePlanRef',),('General',)),
            (('cfg:BusinessProcessRoutePointRef',),('DocFlow',)),
            (('cfg:TaskRef','cfg:BusinessProcessRoutePointRef'),('DocFlow',)),
            (('cfg:TaskRef','cfg:ChartOfCharacteristicTypesRef','cfg:ChartOfCalculationTypesRef'),
             ('DocFlow','Main','Calculation')),
            (('cfg:ChartOfCharacteristicTypesRef','cfg:CatalogRef'),('Main',)),
            (('cfg:CatalogRef',),('Main',)),
            (mixed_refs,('Main',)),
            (('cfg:CatalogRef',),('Main',)),
            (('cfg:ReportBuilder',),()),
            ((),()),
        )
        with self.hide_from_export({root}):
            for refs,required_groups in steps:
                with self.subTest(refs=refs):
                    path.write_text(platform_form(original,*refs) if refs else original,encoding='utf-8')
                    dto,compiled=self.prepare()
                    sent=self.verify_packet(dto,compiled)
                    self.assertEqual(set(sent),{form_id})
                    expected={root:1}
                    expected.update((groups[metadata_identifiers.group_id(group)],1) for group in required_groups)
                    self.assertEqual(native.metadata_relations(sent[form_id][0][0][14]),expected)
                    actual=native_form_reader.interface(sent[form_id][2][form_id+'.0'])
                    attributes=native_form_reader.attribute_entries(actual)
                    if refs:
                        self.assertEqual(len(attributes),1)
                        self.assertEqual(metadata_type_references.type_ids(attributes[0][5]),
                                         {metadata_type_sets.profile()[name] for name in refs})
                    else:self.assertFalse(attributes)
                    self.advance(dto,compiled)
                    self.assertIsNone(self.case.coverage['objects'][root]['definition'])
                    if refs==mixed_refs:
                        path.write_text(platform_form(original,*reversed(refs)),encoding='utf-8')
                        self.assertFalse(self.fixture.compile(plan=True)['has_changes'])

    def test_partial_cf_adds_form_to_root_owned_catalog(self):
        root=self.case.ids['Configuration'];catalog=self.case.ids['Catalog']
        objects=metadata_context.context_objects(self.case.data['context'])
        docs=objects[catalog];docs[0][4]=native.atom(root)
        self.case.data['context']=context(objects)
        streams={native.val(key):self.case.image[native.val(key)] for key in docs[0][11][1::2]}
        self.case.data['snapshots'][catalog]=snapshot(catalog,docs,self.case.image[catalog],streams)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)
        self.case.initialize()

        form=self.add_owned_form(self.case.materialize('Catalog'),'BoundPartialForm')
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(set(sent),{catalog,form})
        self.assertIn(form,dict(metadata_context.children(sent[catalog][0][0])))
        self.assertEqual(native.val(sent[catalog][0][0][4]),root)
        self.assertEqual(native.val(sent[form][0][0][3]),catalog)
        self.assertIn(form+'.0',sent[form][2])

    def test_catalog_append_preserves_root_owned_pos_in_represented_and_opaque_root(self):
        import root_registration_edits

        root=self.case.ids['Configuration'];retained=self.case.ids['Catalog']
        objects=metadata_context.context_objects(self.case.data['context'])
        docs=objects[retained];header=docs[0]
        position=int(native.val(header[10]))+100
        header[4]=native.atom(root);header[10]=native.atom(position)
        self.case.data['context']=context(objects)
        streams={native.val(key):self.case.image[native.val(key)] for key in header[11][1::2]}
        self.case.data['snapshots'][retained]=snapshot(retained,docs,self.case.image[retained],streams)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)

        name='AppendedCatalog'
        created,path=self.fixture.clone('Catalog',name,register=False)
        relative=path.relative_to(self.case.working).as_posix()
        prefix=relative[:-4]+'/'
        submitted={key:(self.case.working/key).read_bytes() for key in partial_baseline.scan(self.case.working)
                   if key==relative or key.startswith(prefix)}
        hidden={root,*self.case.coverage['objects'][retained]['entries']}
        for opaque in (False,True):
            with self.subTest(opaque=opaque):
                if opaque:self.initialize_opaque_root('root-owned-append-opaque',hidden)
                else:self.case.initialize()
                for key,raw in submitted.items():
                    target=self.case.working/key
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_bytes(raw)
                if opaque:
                    self.assertIsNone(self.case.coverage['objects'][retained]['definition'])
                    _,source=self.case.cache.load_state()
                    plan=root_registration_edits.template(self.case.coverage,source,state['platform'])
                    catalogs=plan['collections']['Catalog']
                    catalogs['after'].append(created)
                    partial_baseline.json_file(self.case.working/root_registration_edits.PLAN_FILE,
                        dict(schema=1,collections=dict(Catalog=catalogs)))
                else:
                    root_xml=self.case.materialize('Configuration')
                    text=root_xml.read_text(encoding='utf-8-sig')
                    old='<Catalog>'+native.val(header[9])+'</Catalog>'
                    self.assertTrue(old in text)
                    root_xml.write_text(text.replace(old,old+'<Catalog>'+name+'</Catalog>'),encoding='utf-8')
                with self.hide_from_export(hidden if opaque else set()):
                    dto,compiled=self.prepare()
                self.assertEqual(dto['new_ids'],[created])
                self.assertEqual(dto['review']['position_ids'],[])
                self.assertEqual(set(self.verify_packet(dto,compiled)),{root,created})
                self.assertEqual(next(row['pos'] for row in dto['requested'] if row['id']==retained),position)
                if opaque:
                    catalogs['after']=[created,*catalogs['before']]
                    partial_baseline.json_file(self.case.working/root_registration_edits.PLAN_FILE,
                        dict(schema=1,collections=dict(Catalog=catalogs)))
                    with self.hide_from_export(hidden),self.assertRaisesRegex(ValueError,'Relocating metadata with a bound repository owner'):
                        self.prepare()
                    old_position=catalogs['before'].index(retained)
                    header[10]=native.atom(old_position)
                    self.case.data['context']=context(objects)
                    self.case.data['snapshots'][retained]=snapshot(retained,docs,self.case.image[retained],streams)
                    with self.hide_from_export(hidden):
                        dto,compiled=self.prepare()
                    sent=self.verify_packet(dto,compiled)
                    self.assertEqual(set(sent),{root,created,retained})
                    self.assertEqual(dto['review']['position_ids'],[retained])
                    restored=source_docs(sent[retained][0])[0]
                    self.assertEqual((native.val(restored[4]),int(native.val(restored[10]))),(root,old_position+1))
                    self.assertEqual(sent[retained][1],self.case.image[retained])
                    self.assertFalse(sent[retained][2])

    def initialize_opaque_root(self,folder,omitted):
        state,_=self.case.cache.load_state()
        with self.hide_from_export(omitted):
            basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
                cache_directory=str(self.case.cache.directory),generation=state['generation'],
                working_directory=str(self.case.work/folder)))
        self.case.basis=basis;self.case.working=Path(basis['working_directory'])
        self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis,all_files=True)
        self.assertIsNone(self.case.coverage['objects'][state['root_id']]['definition'])

    def test_first_root_module_prepares_and_advances_without_configuration_xml(self):
        root=self.case.ids['Configuration'];name='Ext/SessionModule.bsl'
        self.initialize_opaque_root('opaque-new-module',{root})
        source=self.case.image.copy();path=self.case.working/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'')
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        body=b'// first session module\r\n';path.write_bytes(body)
        plan=self.fixture.compile(True)
        self.assertEqual(plan['snapshot_ids'],[root])
        self.assertEqual(set(plan['submitted_files']),{name})
        with self.hide_from_export({root}):
            dto,compiled=self.prepare()
            self.assertEqual(dto['changed_ids'],[root])
            self.assertEqual(compiled['changed_records'],[])
            key,=compiled['added_records']
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent[root][2]),{key})
            self.assertEqual(sent[root][1],source[root])
            self.assertEqual(compiled['new_entries'][key]['outputs'],[name])
            self.advance(dto,compiled)
            self.assertEqual(self.case.coverage['files'][name]['owner_ids'],[root])
            self.assertEqual(path.read_bytes(),body)
            self.assertFalse(self.fixture.compile(True)['has_changes'])
        for record,raw in source.items():
            if record!='versions':self.assertEqual(self.case.image[record],raw,record)

        self.initialize_opaque_root('opaque-hidden-module',{root,key})
        self.assertNotIn(name,self.case.coverage['files'])
        path=self.case.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(body)
        with self.assertRaisesRegex(ValueError,'root resource slot already has a native stream'):
            self.fixture.compile(True)

    def test_opaque_root_adds_interface_and_removes_home_page_in_one_packet(self):
        import partial_resource_files

        root=self.case.ids['Configuration']
        page='Ext/HomePageWorkArea.xml';interface='Ext/MainSectionCommandInterface.xml'
        self.initialize_opaque_root('opaque-resource-lifecycle',{root})
        frozen=Path(self.case.basis['baseline_directory']);page_xml=(frozen/page).read_bytes()
        key=next(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[page])
        version=self.case.coverage['entries'][key]['version'];source=self.case.image.copy()
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                         object_ids=[root]))
        work=self.case.working;notice=work/partial_resource_files.ROOT_RESOURCE_PLAN
        (work/page).unlink()
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        (work/page).write_bytes(page_xml)
        partial_baseline.json_file(notice,dict(schema=1,remove={page:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'resource version changed'):
            self.fixture.compile(True)
        notice.unlink()
        partial_baseline.json_file(notice,dict(schema=1,remove={page:version}))
        (work/page).write_bytes(page_xml+b'\r\n')
        with self.assertRaisesRegex(ValueError,'competing local changes'):
            self.fixture.compile(True)
        (work/page).write_bytes(page_xml)
        empty=b'<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.20"/>'
        (work/interface).write_bytes(empty)

        with self.hide_from_export({root}):
            dto,compiled=self.prepare()
            added,=compiled['added_records']
            self.assertEqual(compiled['removed_records'],[key])
            self.assertEqual(compiled['new_entries'][added]['outputs'],[interface])
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root})
            self.assertEqual(sent[root][1],source[root])
            self.assertEqual(set(sent[root][2]),{added})
            self.assertNotIn(key,{native.val(name) for name in sent[root][0][0][11][1::2]})
            self.advance(dto,compiled)
            self.assertNotIn(key,self.case.coverage['entries'])
            self.assertNotIn(notice.name,self.case.coverage['files'])
            self.assertFalse((work/page).exists())
            self.assertEqual((work/interface).read_bytes(),empty)
            self.assertFalse(self.fixture.compile(True)['has_changes'])
            self.assertEqual({name for name,raw in source.items() if self.case.image.get(name)!=raw},{key,'versions'})

            notice.unlink()
            (work/page).write_bytes(page_xml)
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(compiled['added_records'],[key])
            self.assertEqual(set(sent[root][2]),{key})
            self.advance(dto,compiled)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/page).read_bytes(),page_xml)
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            version=self.case.coverage['entries'][added]['version']
            partial_baseline.json_file(notice,dict(schema=1,remove={interface:version}))
            dto,compiled=self.prepare()
            self.assertEqual(compiled['removed_records'],[added])
            self.assertFalse(self.verify_packet(dto,compiled)[root][2])
            self.advance(dto,compiled)
            self.assertFalse((work/interface).exists())
            self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_represented_root_removes_home_page_and_module_with_current_snapshots(self):
        from partial_resource_files import ROOT_RESOURCE_PLAN
        from standalone_exchange import PATH as standalone

        root=self.case.ids['Configuration'];work=self.case.working
        self.assertIsNotNone(self.case.coverage['objects'][root]['definition'])
        page='Ext/HomePageWorkArea.xml';module='Ext/SessionModule.bsl'
        page_key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[page])
        version=self.case.coverage['entries'][page_key]['version']
        plan=work/ROOT_RESOURCE_PLAN;page_path=work/page
        original_page=page_path.read_bytes()
        partial_baseline.json_file(plan,dict(schema=1,remove={page:str(uuid.uuid4())}))
        with self.assertRaisesRegex(ValueError,'resource version changed'):
            self.fixture.compile(True)
        partial_baseline.json_file(plan,dict(schema=1,remove={page:version}))
        page_path.write_bytes(original_page+b'\r\n')
        with self.assertRaisesRegex(ValueError,'competing local changes'):
            self.fixture.compile(True)
        page_path.write_bytes(original_page)

        definition=work/'Configuration.xml'
        text=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        q=configuration_export.Q
        tree[0].find(q+'Properties/'+q+'Version').text='9.2.1'
        definition.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.assertEqual(self.fixture.compile(True)['external_snapshot_ids'],[root])
        compiled=self.fixture.compile();request=self.request(compiled)
        source=self.case.image.copy()
        docs=metadata_context.context_objects(self.case.data['context'])[root]
        streams={native.val(key):source[native.val(key)] for key in docs[0][11][1::2] if native.val(key)!=page_key}
        request['snapshots']=dict(request['snapshots'],**{root:snapshot(root,docs,source[root],streams)})
        with self.assertRaisesRegex(ValueError,'matching current payloads'):
            partial_preparation.prepare(request)
        dto=partial_preparation.prepare(self.request(compiled));sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['version_code'],'9.2.1')
        self.assertEqual(compiled['removed_records'],[page_key])
        self.assertNotIn(page_key,{native.val(name) for name in sent[root][0][0][11][1::2]})
        self.assertFalse(sent[root][2])
        self.advance(dto,compiled)
        self.assertFalse(page_path.exists())
        self.assertEqual({key for key,raw in source.items() if self.case.image.get(key)!=raw},{root,page_key,'versions'})

        plan.unlink()
        module_path=work/module;module_path.write_bytes(b'// session module to remove\r\n')
        dto,compiled=self.prepare();module_key,=compiled['added_records']
        self.advance(dto,compiled)
        source=self.case.image.copy()
        standalone_key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[standalone])
        standalone_xml=(work/standalone).read_bytes()
        standalone_version=self.case.coverage['entries'][standalone_key]['version']
        partial_baseline.json_file(plan,dict(schema=1,remove={module:self.case.coverage['entries'][module_key]['version']}))
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(compiled['removed_records'],[module_key])
        self.assertEqual(sent[root][1],source[root])
        self.assertFalse(sent[root][2])
        self.advance(dto,compiled)
        self.assertFalse(module_path.exists())
        self.assertEqual((work/standalone).read_bytes(),standalone_xml)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/standalone).read_bytes(),standalone_xml)
        self.assertEqual(self.case.coverage['entries'][standalone_key]['version'],standalone_version)
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        self.assertEqual({key for key,raw in source.items() if self.case.image.get(key)!=raw},{module_key,'versions'})

    def test_opaque_standalone_creates_without_a_sibling_module_and_updates(self):
        import native_resource_references as refs

        root=self.case.ids['Configuration'];catalog=self.case.ids['Catalog']
        document=next(oid for oid,row in self.case.coverage['objects'].items()
                      if row['definition'] and row['definition']['kind']=='Document')
        objects=metadata_context.context_objects(self.case.data['context'])
        stream=next(native.val(key) for key in objects[root][0][11][1::2] if native.val(key).endswith('.f'))
        refs_row=objects[root][0][11]
        retained=[pair for pair in zip(refs_row[1::2],refs_row[2::2]) if native.val(pair[0])!=stream]
        objects[root][0][11]=[native.atom(len(retained)),*(value for pair in retained for value in pair)]
        modified_context=context(objects)
        state,_=self.case.cache.load_state()
        state=dict(state,objects=repository_cache.inventory(modified_context)[1],repository_version=str(uuid.uuid4()))
        self.case.image.pop(stream)
        self.case.image['versions']=repository_cache.service_versions(self.case.image,state['objects'])
        self.case.cache.publish(self.case.image,state)
        self.case.data.update(context=modified_context,repository_version=state['repository_version'])
        self.case.data['snapshots'][root]=snapshot(root,objects[root],self.case.image[root],
            {native.val(key):self.case.image[native.val(key)] for key,_ in retained})
        self.initialize_opaque_root('opaque-standalone',{root})

        name='Ext/StandaloneConfigurationContent.bin';module='Ext/SessionModule.bsl'
        work=self.case.working;target=work/name;target.parent.mkdir(parents=True,exist_ok=True)
        used='Catalog.'+self.case.coverage['objects'][catalog]['definition']['name']
        priority='Document.'+self.case.coverage['objects'][document]['definition']['name']
        layout=('<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.20">'
                '<UsedItem><Metadata>'+used+'</Metadata></UsedItem>'
                '<PriorityItem><Metadata>'+priority+'</Metadata><Priority>LocalServer</Priority></PriorityItem>'
                '</StandaloneContent>')
        target.write_bytes(layout.encode())
        with self.hide_from_export({root}):
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(compiled['new_entries']),{stream})
            self.assertEqual(set(sent[root][2]),{stream})
            self.assertEqual(refs.standalone_content(sent[root][2][stream]),{catalog,document})
            self.advance(dto,compiled)
            self.assertFalse((work/module).exists())
            self.assertFalse(any(row['outputs']==[module] for row in self.case.coverage['entries'].values()))
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            import metadata_identifiers,standalone_exchange
            defaults=('<DataExchangeSettings><ExchangePlanUUID/><ExchangeOnChangeData>true</ExchangeOnChangeData>'
                      '<ExchangePeriod>300</ExchangePeriod><TransactionCount>1000</TransactionCount>'
                      '<InactiveNodesCleanupTimeout>0</InactiveNodesCleanupTimeout></DataExchangeSettings>')
            target.write_bytes(layout.replace('</StandaloneContent>',defaults+'</StandaloneContent>').encode())
            self.assertFalse(self.fixture.compile()['has_changes'])

            plan_id,plan_row=next((oid,row) for oid,row in self.case.coverage['objects'].items()
                                  if row['definition'] and row['class_id']==metadata_identifiers.class_id('ExchangePlan'))
            selector='ExchangePlan.'+plan_row['definition']['name']
            settings=('<DataExchangeSettings><ExchangePlanUUID>'+selector+'</ExchangePlanUUID>'
                      '<ExchangeOnChangeData>false</ExchangeOnChangeData><ExchangePeriod>600</ExchangePeriod>'
                      '<TransactionCount>1500</TransactionCount><InactiveNodesCleanupTimeout>30</InactiveNodesCleanupTimeout>'
                      '</DataExchangeSettings>')
            new_xml=layout.replace('</StandaloneContent>',settings+'</StandaloneContent>').encode()
            target.write_bytes(new_xml)
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            compiled_layout=refs.standalone_layout(sent[root][2][stream])
            self.assertEqual(standalone_exchange.native_settings(compiled_layout),[plan_id,'0','600','1500','0','30'])
            self.assertEqual(native.val(compiled_layout.fields[compiled_layout.priority_index]),'1')
            self.advance(dto,compiled)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/name).read_bytes(),new_xml)
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            import root_registration_edits as registrations
            second_name='CRSAPI_SecondStandaloneExchangePlan'
            second_plan,_=self.fixture.clone('ExchangePlan',second_name,register=False)
            _,source=self.case.cache.load_state()
            template=registrations.template(self.case.coverage,source,self.case.data['platform'])
            collection=template['collections']['ExchangePlan']
            collection['after'].append(second_plan)
            partial_baseline.json_file(work/registrations.PLAN_FILE,dict(schema=1,collections={'ExchangePlan':collection}))
            previous_selector=selector
            selector='ExchangePlan.'+second_name
            new_xml=new_xml.replace(previous_selector.encode(),selector.encode())
            target.write_bytes(new_xml)
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            self.assertEqual(dto['new_ids'],[second_plan])
            self.assertEqual(standalone_exchange.native_settings(refs.standalone_layout(sent[root][2][stream]))[0],second_plan)
            self.advance(dto,compiled)
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            target.write_bytes(new_xml.replace(selector.encode(),b''))
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            compiled_layout=refs.standalone_layout(sent[root][2][stream])
            self.assertEqual(standalone_exchange.native_settings(compiled_layout),[native.ZERO,'0','600','1500','0','30'])
            self.assertEqual(compiled_layout.references,{catalog,document})
            self.advance(dto,compiled)
            self.assertFalse(self.fixture.compile(True)['has_changes'])
            target.write_bytes(layout.replace('<UsedItem><Metadata>'+used+'</Metadata></UsedItem>','').encode())
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            self.assertEqual(compiled['changed_records'],[stream]);self.assertFalse(compiled['added_records'])
            self.assertEqual(refs.standalone_content(sent[root][2][stream]),{document})
            self.advance(dto,compiled)
            self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_represented_root_standalone_settings_and_lifecycle(self):
        import metadata_identifiers,partial_resource_files,standalone_exchange as exchange
        from native_resource_references import standalone_layout

        root=self.case.ids['Configuration']
        state,_=self.case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
            cache_directory=str(self.case.cache.directory),generation=state['generation'],
            working_directory=str(self.case.work/'represented-standalone')))
        self.case.basis=basis;self.case.working=work=Path(basis['working_directory'])
        self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis,all_files=True)
        self.assertIsNotNone(self.case.coverage['objects'][root]['definition'])
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=basis['baseline_id'],object_ids=[root]))
        name=exchange.PATH;path=work/name;definition=work/'Configuration.xml'
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[name])
        self.assertNotIn('Ext/SessionModule.bsl',self.case.coverage['files'])
        plan_id,plan_row=next((oid,row) for oid,row in self.case.coverage['objects'].items()
                              if row['definition'] and row['class_id']==metadata_identifiers.class_id('ExchangePlan'))
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        for previous in tree.findall(exchange.SETTINGS):tree.remove(previous)
        settings=ET.SubElement(tree,exchange.SETTINGS)
        ET.SubElement(settings,exchange.SELECTOR).text='ExchangePlan.'+plan_row['definition']['name']
        for tag,value in zip(exchange.OPTION_NAMES,('false','600','1500','30')):
            ET.SubElement(settings,exchange.Q+tag).text=value
        explicit=xml_namespaces.render(tree,raw,scopes).encode('utf-8')
        path.unlink()
        self.assertFalse(self.fixture.compile(True)['has_changes'])

        original_body=self.case.image[root]
        path.write_bytes(explicit)
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['changed_ids'],[root])
        self.assertEqual(sent[root][1],original_body)
        self.assertEqual(set(sent[root][2]),{key})
        self.assertEqual(exchange.native_settings(standalone_layout(sent[root][2][key])),[plan_id,'0','600','1500','0','30'])
        self.advance(dto,compiled)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/name).read_bytes(),explicit)
        self.assertNotIn('Ext/SessionModule.bsl',self.case.coverage['files'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])

        def set_version(value):
            text=definition.read_text(encoding='utf-8-sig');node,scopes=xml_namespaces.parse(text)
            q=configuration_export.Q
            node[0].find(q+'Properties/'+q+'Version').text=value
            definition.write_text(xml_namespaces.render(node,text,scopes),encoding='utf-8')

        updated=explicit.replace(b'>600<',b'>900<')
        path.write_bytes(updated)
        set_version('9.1.6')
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['version_code'],'9.1.6')
        self.assertNotEqual(sent[root][1],original_body)
        self.assertEqual(exchange.native_settings(standalone_layout(sent[root][2][key])),[plan_id,'0','900','1500','0','30'])
        self.advance(dto,compiled)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/name).read_bytes(),updated)

        preserved=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        set_version('9.1.7')
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['version_code'],'9.1.7')
        self.assertFalse(sent[root][2])
        self.advance(dto,compiled)
        self.assertEqual(self.case.image[key],preserved)
        self.assertEqual(self.case.coverage['entries'][key]['version'],version)

        notice=work/partial_resource_files.ROOT_RESOURCE_PLAN
        partial_baseline.json_file(notice,dict(schema=1,remove={name:version}))
        dto,compiled=self.prepare()
        self.assertEqual(compiled['removed_records'],[key])
        self.assertFalse(self.verify_packet(dto,compiled)[root][2])
        self.advance(dto,compiled)
        self.assertFalse(path.exists())
        self.assertTrue(definition.exists())
        self.assertFalse(self.fixture.compile(True)['has_changes'])

        notice.unlink()
        path.write_bytes(explicit)
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(compiled['added_records'],[key])
        self.assertEqual(exchange.native_settings(standalone_layout(sent[root][2][key])),[plan_id,'0','600','1500','0','30'])
        self.advance(dto,compiled)
        self.assertEqual((Path(self.case.basis['baseline_directory'])/name).read_bytes(),explicit)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_deletion_cannot_drop_an_unrepresented_retained_reference(self):
        from standalone_exchange import PATH as standalone

        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[standalone])
        with self.hide_from_export({key}):self.initialize_sparse_copy()
        self.assertNotIn(standalone,self.case.coverage['files'])
        oid=self.case.ids['Catalog'];name=self.case.coverage['objects'][oid]['definition']['name'];path=self.fixture.root
        path.write_text(path.read_text(encoding='utf-8-sig').replace('<Catalog>'+name+'</Catalog>',''),encoding='utf-8')
        exchange=next(oid for oid,row in self.case.coverage['objects'].items() if row['definition'] and row['definition']['kind']=='ExchangePlan')
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[exchange]))
        declaration=self.case.coverage['objects'][exchange]['definition']['path'];content=self.case.working/(declaration[:-4]+'/Ext/Content.xml')
        content.write_text(re.sub(r'<Item>\s*<Metadata>Catalog\.'+re.escape(name)+r'</Metadata>.*?</Item>','',content.read_text(encoding='utf-8-sig'),flags=re.S),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'native content references deleted'):self.prepare()

    def test_new_catalog_promotes_then_can_be_deleted_with_its_module_streams(self):
        oid,path=self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();self.verify_packet(dto,compiled)
        result=self.advance(dto,compiled);self.assertIn(oid,self.case.coverage['objects'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        root=self.fixture.root;root.write_text(root.read_text(encoding='utf-8-sig').replace('<Catalog>NewStoredCatalog</Catalog>',''),encoding='utf-8')
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled);self.assertEqual(dto['removed_ids'],[oid]);self.assertNotIn(oid,sent)
        self.assertNotIn(oid,dict(metadata_context.children(sent[self.case.ids['Configuration']][0][0])))
        self.advance(dto,compiled);self.assertNotIn(oid,self.case.coverage['objects']);self.assertFalse(path.exists())
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def add_owned_form(self,catalog,form_name,*,first=False):
        form_id=str(uuid.uuid4())
        catalog_xml=catalog.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(catalog_xml)
        q=configuration_export.Q;children=tree[0].find(q+'ChildObjects')
        if children is None:children=ET.SubElement(tree[0],q+'ChildObjects')
        registration=ET.Element(q+'Form');registration.text=form_name
        children.insert(0 if first else len(children),registration)
        catalog.write_text(xml_namespaces.render(tree,catalog_xml,scopes),encoding='utf-8')
        form=catalog.with_suffix('')/'Forms'/form_name
        layout=form/'Ext/Form.xml';layout.parent.mkdir(parents=True)
        source_form=next(row['definition']['path'] for row in self.case.coverage['objects'].values()
                         if row['definition'] and row['definition']['kind']=='CommonForm')
        layout.write_bytes((Path(self.case.basis['baseline_directory'])/(source_form[:-4]+'/Ext/Form.xml')).read_bytes())
        form.with_suffix('.xml').write_text(
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:app="http://v8.1c.ru/8.2/managed-application/core" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
            'version="2.21"><Form uuid="'+form_id+'">'
            '<Properties><Name>'+form_name+'</Name><Synonym/><Comment/><FormType>Managed</FormType>'
            '<IncludeHelpInContents>false</IncludeHelpInContents><UsePurposes>'
            '<v8:Value xsi:type="app:ApplicationUsePurpose">PlatformApplication</v8:Value>'
            '<v8:Value xsi:type="app:ApplicationUsePurpose">MobilePlatformApplication</v8:Value></UsePurposes>'
            '<UseInInterfaceCompatibilityMode>Any</UseInInterfaceCompatibilityMode>'
            '</Properties></Form></MetaDataObject>',encoding='utf-8')
        return form_id

    def hide_from_export(self,omitted):
        execute=ibcmd_backend.Compiler.execute

        def omit_entries(driver,*args,**options):
            report=execute(driver,*args,**options)
            if args[:2]==('cf','export'):
                storage=report['export']['storage']
                for row in storage['entries']:
                    if row['logical_key'] not in omitted or row['disposition']!='supported':continue
                    for path in row['outputs']:(Path(args[3])/path).unlink()
                    report['export']['files_written']-=len(row['outputs'])
                    storage['supported']-=1;storage['opaque']+=1
                    row.update(disposition='opaque',outputs=[])
            return report
        return mock.patch.object(ibcmd_backend.Compiler,'execute',omit_entries)

    def initialize_sparse_copy(self):
        state,_=self.case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
            cache_directory=str(self.case.cache.directory),generation=state['generation'],
            working_directory=str(self.case.work/'opaque-catalog')))
        self.case.basis=basis;self.case.working=Path(basis['working_directory'])
        self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis)
        self.fixture.root=self.case.materialize('Configuration')

    def test_whole_root_removes_root_owned_catalog_omitted_by_partial_export(self):
        name='NewOpaqueCatalog'
        oid,catalog=self.fixture.clone('Catalog',name)
        form_id=self.add_owned_form(catalog,'Main')
        dto,compiled=self.prepare()
        self.advance(dto,compiled)
        root=self.case.ids['Configuration']
        objects=metadata_context.context_objects(self.case.data['context'])
        for key in (oid,form_id):
            docs=objects[key];docs[0][4]=native.atom(root)
            streams={native.val(name):self.case.image[native.val(name)] for name in docs[0][11][1::2]}
            self.case.data['snapshots'][key]=snapshot(key,docs,self.case.image[key],streams)
        self.case.data['context']=context(objects)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)
        streams=set(self.case.coverage['objects'][oid]['entries'])-{oid}
        self.assertTrue(streams)
        omitted=streams|{oid,form_id,form_id+'.0'}
        with self.hide_from_export(omitted):self.initialize_sparse_copy()
        self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
        self.assertIsNone(self.case.coverage['objects'][form_id]['definition'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        root=self.case.materialize('Configuration')
        raw=root.read_text(encoding='utf-8-sig');registration='<Catalog>'+name+'</Catalog>'
        self.assertIn(registration,raw)
        root.write_text(raw.replace(registration,''),encoding='utf-8')
        plan=self.fixture.compile(True)
        self.assertEqual(set(plan['removed_ids']),{oid,form_id})
        self.assertEqual(set(plan['removed_records']),omitted)
        self.assertNotIn('root_registrations',plan)
        dto,compiled=self.prepare()
        self.assertEqual(set(self.verify_packet(dto,compiled)),{self.case.ids['Configuration']})
        deleted={row['id']:row for row in dto['source_descriptions'] if row['id'] in (oid,form_id)}
        self.assertEqual({key:(row['parent_id'],row['owner_id']) for key,row in deleted.items()},
                         {oid:(self.case.ids['Configuration'],self.case.ids['Configuration']),
                          form_id:(oid,self.case.ids['Configuration'])})
        self.assertEqual(set(dto['review']['opaque_root_removals'][oid]['generated']),
                         set(compiled['opaque_root_removals'][oid]['generated']))
        self.assertEqual(set(dto['review']['opaque_root_removals'][oid]['children']),{form_id})
        self.fixture.assert_preserved(compiled)
        self.advance(dto,compiled)
        self.assertNotIn(oid,self.case.coverage['objects'])
        self.assertNotIn(form_id,self.case.coverage['objects'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_whole_collections_preserve_opaque_catalog_and_form_after_insertion(self):
        owner,owner_path=self.fixture.clone('Catalog','FormOwner')
        form=self.add_owned_form(owner_path,'OpaqueForm')
        catalog,_=self.fixture.clone('Catalog','OpaqueCatalog')
        dto,compiled=self.prepare();self.advance(dto,compiled)
        contents=self.case.image.copy()
        hidden={key for oid in (form,catalog) for key in self.case.coverage['objects'][oid]['entries']}
        with self.hide_from_export(hidden):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][catalog]['definition'])
            self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            new_catalog,_=self.fixture.clone('Catalog','InsertedCatalog',register=False)
            root=self.fixture.root;original=root.read_text(encoding='utf-8-sig')
            root.write_text(original.replace('<Catalog>OpaqueCatalog</Catalog>',
                '<Catalog>InsertedCatalog</Catalog><Catalog>OpaqueCatalog</Catalog>'),encoding='utf-8')
            owner_path=self.working_owner(owner)
            new_form=self.add_owned_form(owner_path,'InsertedForm',first=True)
            plan=self.fixture.compile(True)
            self.assertTrue({catalog,form}<=set(plan['snapshot_ids']))
            dto,compiled=self.prepare()
            result=self.verify_packet(dto,compiled)
            self.assertEqual(set(dto['new_ids']),{new_catalog,new_form})
            self.assertEqual(set(dto['review']['position_ids']),{catalog,form})
            self.assertEqual(set(plan['carried_collections']),{owner,self.case.ids['Configuration']})
            self.assertEqual(set(compiled['compilation_context']['carried_collection_proof']),set(plan['carried_collections']))
            self.assertEqual(result[form][2],{})
            self.assertEqual(result[catalog][2],{})
            self.assertEqual(self.case.image,contents)
            self.fixture.assert_preserved(compiled)
            reviewed=Path(compiled['review_file']);saved=reviewed.read_bytes()
            changed=json.loads(saved)
            changed['compilation_context'].pop('carried_collection_proof')
            partial_baseline.json_file(reviewed,changed)
            try:
                with self.assertRaisesRegex(ValueError,'carried collection proof changed'):
                    partial_preparation.prepare(dict(self.request(compiled),review_sha256=repository_cache.digest(reviewed.read_bytes())))
            finally:reviewed.write_bytes(saved)
            self.advance(dto,compiled)
            self.assertTrue(all(self.case.image[key]==contents[key] for key in hidden))
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            for path,tag,name in ((root,'Catalog','InsertedCatalog'),(owner_path,'Form','InsertedForm')):
                raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
                children=tree[0].find(configuration_export.Q+'ChildObjects')
                registration=next(row for row in children if row.tag==configuration_export.Q+tag and row.text==name)
                children.remove(registration)
                path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
            dto,compiled=self.prepare()
            self.assertEqual(set(dto['removed_ids']),{new_catalog,new_form})
            self.assertEqual(set(dto['review']['position_ids']),{catalog,form})
            self.fixture.assert_preserved(compiled)
            self.advance(dto,compiled)
            self.assertTrue(all(self.case.image[key]==contents[key] for key in hidden))
            self.assertFalse(self.fixture.compile(True)['has_changes'])

    def working_owner(self,oid):
        partial_baseline.materialize(dict(cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id'],object_ids=[oid]))
        return self.case.working/self.case.coverage['objects'][oid]['definition']['path']

    def test_form_replacement_uses_final_form_relations_and_modified_homepage(self):
        new,_=self.fixture.clone('CommonForm','NewHomeForm');oid=self.case.ids['CommonForm'];name=self.case.coverage['objects'][oid]['definition']['name']
        path=self.fixture.root;path.write_text(path.read_text(encoding='utf-8-sig').replace('<CommonForm>'+name+'</CommonForm>',''),encoding='utf-8')
        home=self.case.working/'Ext/HomePageWorkArea.xml';home.write_text(home.read_text(encoding='utf-8-sig').replace(name,'NewHomeForm'),encoding='utf-8')
        dto,compiled=self.prepare();self.verify_packet(dto,compiled);self.assertEqual(dto['new_ids'],[new]);self.assertEqual(dto['removed_ids'],[oid])
        for proof in dto['verification']:self.assertNotIn(oid,proof['relations'])
        self.advance(dto,compiled);self.assertNotIn(oid,self.case.coverage['objects']);self.assertIn(new,self.case.coverage['objects'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_same_named_form_replacement_rebinds_the_unchanged_whole_homepage(self):
        import standalone_exchange as exchange
        from native_resource_references import standalone_content

        old=self.case.ids['CommonForm'];name=self.case.coverage['objects'][old]['definition']['name']
        homepage=self.case.working/'Ext/HomePageWorkArea.xml';original=homepage.read_bytes()
        resource=self.case.working/exchange.PATH
        raw=resource.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        item=ET.Element(exchange.Q+'UsedItem');tree.insert(0,item)
        ET.SubElement(item,exchange.Q+'Metadata').text='CommonForm.'+name
        standalone_xml=xml_namespaces.render(tree,raw,scopes).encode('utf-8')
        resource.write_bytes(standalone_xml)
        self.advance(*self.prepare())
        new,_=self.fixture.clone('CommonForm',name,register=False)
        self.assertEqual(homepage.read_bytes(),original)
        self.assertEqual(resource.read_bytes(),standalone_xml)
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[new]);self.assertEqual(dto['removed_ids'],[old])
        root=self.case.ids['Configuration'];proof=next(row for row in dto['verification'] if row['id']==root)
        self.assertIn(new,proof['relations']);self.assertNotIn(old,proof['relations'])
        self.assertTrue(any(key.endswith('.8') for key in sent[root][2]))
        resource_key,=(key for key in sent[root][2] if key.endswith('.f'))
        links=standalone_content(sent[root][2][resource_key])
        self.assertIn(new,links);self.assertNotIn(old,links)
        self.assertEqual(dto['review']['retargeted_streams'],compiled['retargeted_streams'])
        review=Path(compiled['review_file']);saved=review.read_bytes();altered=json.loads(saved);altered.pop('retargeted_streams')
        partial_baseline.json_file(review,altered)
        request=dict(self.request(compiled),review_sha256=repository_cache.digest(review.read_bytes()))
        try:
            with self.assertRaisesRegex(ValueError,'resource reference proof changed'):partial_preparation.prepare(request)
        finally:review.write_bytes(saved)
        self.advance(dto,compiled);self.assertFalse(self.fixture.compile(True)['has_changes'])

    def add_catalog_with_form(self):
        oid,catalog=self.fixture.clone('Catalog','NewStoredCatalog');source_id=self.case.ids['CommonForm']
        definition=self.case.coverage['objects'][source_id]['definition'];old=definition['name'];new=str(uuid.uuid4())
        form=catalog.with_suffix('')/'Forms/Main.xml';form.parent.mkdir(parents=True)
        source=Path(self.case.basis['baseline_directory'])/definition['path']
        form_text=source.read_text(encoding='utf-8-sig').replace(source_id,new).replace(old,'Main').replace('CommonForm','Form')
        # These metadata properties belong to CommonForm, not an owned Form.
        for tag in ('UseStandardCommands','ExtendedPresentation','Explanation'):
            form_text=re.sub(r'<'+tag+r'(?:\s*/>|>.*?</'+tag+r'>)','',form_text,flags=re.S)
        form.write_text(form_text,encoding='utf-8')
        layout=form.with_suffix('')/'Ext/Form.xml';layout.parent.mkdir(parents=True)
        layout.write_bytes((source.with_suffix('')/'Ext/Form.xml').read_bytes())
        import xml_namespaces
        from xml.etree import ElementTree as E
        raw=catalog.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        children=tree[0].find(q+'ChildObjects')
        if children is None:children=E.SubElement(tree[0],q+'ChildObjects')
        E.SubElement(children,q+'Form').text='Main'
        import metadata_structure
        order=[row['xml_name'] for row in metadata_structure.profile('Catalog')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        catalog.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,new,form

    def test_new_catalog_and_owned_form_are_allocated_and_promoted_together(self):
        oid,new,_=self.add_catalog_with_form()
        dto,compiled=self.prepare();self.assertEqual(set(dto['new_ids']),{oid,new});self.verify_packet(dto,compiled)
        self.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][new]['parent_id'],oid)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_new_form_explicit_empty_module_survives_export_and_promotion(self):
        _,_,form=self.add_catalog_with_form();module=form.with_suffix('')/'Ext/Form/Module.bsl';module.parent.mkdir(parents=True);module.write_bytes(b'')
        dto,compiled=self.prepare();self.verify_packet(dto,compiled);self.advance(dto,compiled)
        name=module.relative_to(self.case.working).as_posix()
        self.assertIn(name,self.case.coverage['files']);self.assertEqual(module.read_bytes(),b'')
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_readback_uses_verified_schema_kind_without_a_static_class_uuid_label(self):
        from unittest import mock
        import metadata_identifiers
        self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();sent=packet_objects(dto)
        root=self.case.ids['Configuration'];docs,body,_=sent[root];saved=source_docs(docs);saved[0][12]=[native.atom(0)]
        proof=next(row for row in dto['verification'] if row['id']==root);image=ibcmd_backend.read_cf(Path(compiled['compiled_cf']))
        streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]};raw=native.decode_storage(snapshot(root,saved,body,streams))
        with mock.patch.object(metadata_identifiers,'class_labels',return_value={}):commit_artifacts.verify_contents(raw,root,proof)

    def test_missing_context_member_and_forged_compilation_scope_are_rejected(self):
        self.fixture.clone('Catalog','NewStoredCatalog');compiled=self.fixture.compile();request=self.request(compiled)
        request['snapshots']={}
        with self.assertRaisesRegex(ValueError,'Missing stored lifecycle source snapshots'):partial_preparation.prepare(request)
        path=Path(compiled['review_file']);review=json.loads(path.read_text(encoding='utf-8'));review['new_ids']=[]
        path.write_text(json.dumps(review),encoding='utf-8');request=self.request(compiled);request['review_sha256']=repository_cache.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'review differs'):partial_preparation.prepare(request)

    def test_wrong_child_map_is_rejected_even_if_body_and_streams_match(self):
        self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        root=self.case.ids['Configuration'];docs,body,_=sent[root];saved=source_docs(docs);saved[0][12][1][2]=native.atom(str(uuid.uuid4()))
        proof=next(row for row in dto['verification'] if row['id']==root);image=ibcmd_backend.read_cf(Path(compiled['compiled_cf']))
        streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
        with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
            commit_artifacts.verify_contents(native.decode_storage(snapshot(root,saved,body,streams)),root,proof)

    def test_common_agent_entry_seals_a_creation_packet_without_requesting_new_source_snapshots(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));import agent_partial
        oid,_=self.fixture.clone('Catalog','NewStoredCatalog');output=self.case.work/'agent-creation';output.mkdir()
        config=dict(cache_directory=str(self.case.cache.directory),platform=self.case.data['platform'],repository='fixture',
            ibcmd=self.case.compiler,python=sys.executable,url='tcp://127.0.0.1:1/fixture')
        calls=[]
        def reader(plan):
            calls.append(plan);self.assertNotIn(oid,plan['snapshot_ids']);self.assertEqual(plan['streams'],[])
            return dict(repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
                repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],
                context=self.case.data['context'],snapshots=self.case.data['snapshots'])
        result=agent_partial.prepare(dict(directory=str(self.case.working),output_directory=str(output)),config,self.case.basis,reader)
        sealed=commit_artifacts.artifact(output);self.assertEqual(sealed['packet']['new_ids'],[oid]);self.assertEqual(len(calls),1)
        self.assertTrue(result['has_changes']);self.assertFalse(result['captured'] or result['committed'])
        self.assertTrue(sealed['baseline_update']['refresh_representations'])

    def test_reordering_stored_children_updates_positions_without_recompiling_their_bodies(self):
        first,_=self.fixture.clone('Catalog','NewFirst');second,_=self.fixture.clone('Catalog','NewSecond')
        dto,compiled=self.prepare();self.advance(dto,compiled)
        path=self.fixture.root;raw=path.read_text(encoding='utf-8-sig').replace('NewFirst','SwapTemporary').replace('NewSecond','NewFirst').replace('SwapTemporary','NewSecond')
        path.write_text(raw,encoding='utf-8');dto,compiled=self.prepare();self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['review']['position_ids']),{first,second});self.assertTrue({first,second}<=set(dto['changed_ids']))
        self.assertNotIn(first,compiled['changed_records']);self.assertNotIn(second,compiled['changed_records'])
        self.advance(dto,compiled);self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_reorder_bound_parent_when_unbound_children_already_have_target_positions(self):
        parent=self.case.ids['Catalog'];root_id=self.case.ids['Configuration']
        catalog=self.case.materialize('Catalog')
        first=self.add_owned_form(catalog,'PrepositionedFirst')
        second=self.add_owned_form(catalog,'PrepositionedSecond')
        dto,compiled=self.prepare();self.advance(dto,compiled)

        objects=metadata_context.context_objects(self.case.data['context'])
        objects[parent][0][4]=native.atom(root_id)
        for ordinal,key in enumerate((second,first)):
            header=objects[key][0]
            self.assertEqual(native.val(header[4]),native.ZERO)
            header[10]=native.atom(ordinal)
        for key in (parent,first,second):
            docs=objects[key]
            streams={native.val(name):self.case.image[native.val(name)] for name in docs[0][11][1::2]}
            self.case.data['snapshots'][key]=snapshot(key,docs,self.case.image[key],streams)
        self.case.data['context']=context(objects)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)
        self.case.initialize()

        catalog=self.case.materialize('Catalog')
        raw=catalog.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(configuration_export.Q+'ChildObjects')
        left,right=children.findall(configuration_export.Q+'Form')
        children.remove(right);children.insert(list(children).index(left),right)
        catalog.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(sent),{parent});self.assertEqual(dto['review']['position_ids'],[])
        header=sent[parent][0][0]
        self.assertEqual([key for key,_ in metadata_context.children(header)],[second,first])
        self.assertEqual(native.val(header[4]),root_id)

    def test_reorder_root_owned_common_forms_preserves_relations_and_layout_versions(self):
        import metadata_identifiers

        new,_=self.fixture.clone('CommonForm','PositionPage')
        third,_=self.fixture.clone('CommonForm','RetainedPositionPage')
        fourth,_=self.fixture.clone('CommonForm','StablePositionPage')
        self.fixture.clone('Catalog','OtherPositionCatalog')
        dto,compiled=self.prepare();self.advance(dto,compiled)
        first=self.case.ids['CommonForm'];root_id=self.case.ids['Configuration']
        objects=metadata_context.context_objects(self.case.data['context'])
        for oid in (first,new,fourth):
            objects[oid][0][4]=native.atom(root_id)
        objects[third][0][10]=native.atom(23)
        objects[fourth][0][10]=native.atom(20)
        catalog_class=metadata_identifiers.class_id('Catalog')
        form_class=metadata_identifiers.class_id('CommonForm')
        root_groups=metadata_context.child_groups(objects[root_id][0])
        native_forms=root_groups[form_class]
        left,right,tail_left,tail_right=native_forms
        root_groups[form_class]=[left,right,tail_right,tail_left]
        native_catalogs=list(root_groups[catalog_class])
        self.assertEqual(len(native_catalogs),2)
        root_groups[catalog_class].reverse()
        objects[root_id][0][12]=metadata_context.children_row(root_groups)
        for oid in (first,new,third,fourth,root_id):
            docs=objects[oid]
            streams={native.val(name):self.case.image[native.val(name)] for name in docs[0][11][1::2]}
            self.case.data['snapshots'][oid]=snapshot(oid,docs,self.case.image[oid],streams)
        self.case.data['context']=context(objects)
        state,_=self.case.cache.load_state()
        state['objects']=repository_cache.inventory(self.case.data['context'])[1]
        self.case.cache.publish(self.case.image,state)
        self.case.initialize()
        root=self.fixture.root=self.case.materialize('Configuration')
        for name in partial_baseline.scan(self.case.working):
            if name.startswith('CommonForms/'):(self.case.working/name).unlink()
        import xml_namespaces
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        children=tree[0].find(q+'ChildObjects');forms=[node for node in children if node.tag==q+'CommonForm'];self.assertEqual(len(forms),4)
        children[:]=[node for node in children if node.tag!=q+'CommonForm']+[forms[1],forms[0],*forms[2:]]
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        original=metadata_context.context_objects(self.case.data['context'])
        final_graph=configuration_commit.final_graph
        expected_graphs=[]
        def compare_graph(objects,kept,changed,removed,created):
            self.assertEqual(objects,original)
            previous={}
            for oid,docs in kept.items():
                if oid in changed:
                    previous[oid]=docs
                    continue
                for slot in (11,12,13,14):
                    self.assertIs(docs[0][slot],objects[oid][0][slot])
                previous[oid]=copy.deepcopy(original[oid])
                header=previous[oid][0]
                versions=[uuid.UUID(native.val(header[slot])).bytes_le+bytes(4) for slot in (7,8)]
                packet_builder.commit_metadata(header,*versions)
            expected_graphs.append(final_graph(original,previous,changed,removed,created))
            return final_graph(objects,kept,changed,removed,created)

        with mock.patch.object(configuration_commit,'final_graph',side_effect=compare_graph), \
             mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as pack:
            dto,compiled=self.prepare()
        graph,records=pack.call_args.args
        expected,=expected_graphs
        self.assertEqual(native.text_bytes([graph]),native.text_bytes([expected]))
        self.assertEqual(base64.b64decode(dto['data']),packet_builder.assemble(expected,records))
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['review']['position_ids']),{left,right})
        root_docs,root_body,root_streams=sent[root_id]
        proof=next(row for row in dto['verification'] if row['id']==root_id)
        self.assertEqual(proof['children'][catalog_class],list(reversed(native_catalogs)))
        self.assertEqual(proof['native_children'][catalog_class],native_catalogs)
        self.assertEqual(proof['children'][form_class],[right,left,tail_right,tail_left])
        self.assertEqual(proof['native_children'][form_class],[right,left,tail_left,tail_right])
        saved=source_docs(root_docs)
        all_streams={native.val(name):root_streams.get(native.val(name),self.case.image[native.val(name)])
                     for name in saved[0][11][1::2]}
        for child_map in (metadata_context.children_row(proof['native_children']),[native.atom(0)]):
            saved[0][12]=child_map
            readback=native.decode_storage(snapshot(root_id,saved,root_body,all_streams))
            if len(child_map)>1:
                with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                    commit_artifacts.verify_contents(readback,root_id,proof)
            else:commit_artifacts.verify_contents(readback,root_id,proof)
        wrong_native=dict(proof,native_children=proof['children'])
        with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
            commit_artifacts.verify_contents(readback,root_id,wrong_native)
        for oid in (left,right):
            self.assertNotIn(oid,compiled['changed_records']);self.assertNotIn(oid+'.0',compiled['changed_records'])
            self.assertEqual(sent[oid][1],self.case.image[oid]);self.assertFalse(sent[oid][2])
            self.assertEqual(native.val(sent[oid][0][0][4]),root_id)
            self.assertEqual(native.render(source_docs(sent[oid][0])[0][11]),native.render(original[oid][0][11]))
            self.assertEqual(native.render(sent[oid][0][0][14]),native.render(original[oid][0][14]))
        self.advance(dto,compiled);self.assertFalse(self.fixture.compile(True)['has_changes'])
        updated=metadata_context.context_objects(self.case.data['context'])
        for oid in (tail_left,tail_right):
            self.assertNotIn(oid,sent)
            self.assertEqual(native.val(updated[oid][0][10]),native.val(original[oid][0][10]))

        replacement,new_file=self.fixture.clone('CommonForm','ReplacementPositionPage',register=False)
        root=self.fixture.root
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        forms=children.findall(q+'CommonForm')
        old_name=native.val(updated[right][0][9])
        self.assertEqual(forms[0].text,old_name)
        children.remove(forms[0])
        item=ET.Element(q+'CommonForm');item.text=new_file.stem
        children.insert(list(children).index(forms[1])+1,item)
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        old_file=self.case.working/'CommonForms'/f'{old_name}.xml'
        for path in (old_file,*old_file.with_suffix('').rglob('*')):
            if path.is_file():path.unlink()
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['removed_ids'],[right])
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['review']['position_ids'],[left])
        self.assertEqual(set(sent),{replacement,left,root_id})
        proof=next(row for row in dto['verification'] if row['id']==root_id)
        self.assertEqual(proof['children'][form_class],[left,replacement,tail_right,tail_left])
        self.assertEqual(proof['native_children'][form_class],[left,replacement,tail_left,tail_right])
        self.advance(dto,compiled);self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_late_edit_of_a_deleted_file_is_preserved_and_explicit_deletion_resolution_is_retryable(self):
        import partial_refresh,workspace_recovery
        oid,path=self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();self.advance(dto,compiled)
        root=self.fixture.root;root.write_text(root.read_text(encoding='utf-8-sig').replace('<Catalog>NewStoredCatalog</Catalog>',''),encoding='utf-8')
        dto,compiled=self.prepare();late=path.read_bytes()+b'\n<!-- later local edit -->\n';path.write_bytes(late)
        with self.assertRaises(partial_refresh.WorkspaceConflict):self.advance(dto,compiled)
        self.assertEqual(path.read_bytes(),late)
        request=dict(self.last_update,binding=dict(repository_id=self.case.data['repository_id'],platform=self.case.data['platform']),packet_sha256=dto['review']['packet_sha256'])
        report=workspace_recovery.inspect(request);self.assertEqual(len(report['files']),1);item=report['files'][0]
        self.assertIsNone(item['incoming_file']);self.assertIsNone(item['incoming_sha256']);self.assertEqual(Path(item['local_file']).read_bytes(),late)
        request.update(conflict_sha256=report['conflict_sha256'],resolutions=[dict(path=item['path'],choice='incoming',expected_local_sha256=item['current_local_sha256'])])
        resolved=workspace_recovery.resolve(request);self.assertTrue(resolved['workspace_updated']);self.assertFalse(path.exists())
        self.assertTrue(workspace_recovery.resolve(request)['already_resolved']);self.assertEqual(Path(item['local_file']).read_bytes(),late)


if __name__=='__main__':unittest.main()
