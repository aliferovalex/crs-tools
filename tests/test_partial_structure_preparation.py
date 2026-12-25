"""Whole-object lifecycle packets over actual stock-compiled CF records."""
import base64,copy,json,os,re,sys,unittest,uuid
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.formats.native_metadata import splice
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.ibcmd import Driver
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.build import partial_preparation
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.workspace import partial_receipts, repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.exports import configuration_export
from crs_tools.changes import packet_builder
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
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


def set_default_roles(root_path, names, *, create=()):
    from crs_tools.metadata import metadata_structure
    from crs_tools.formats import xml_qnames

    q=configuration_export.Q
    source=root_path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(source)
    root=tree[0]
    children=root.find(q+'ChildObjects')
    added={}
    for name in create:
        oid=str(uuid.uuid4())
        path=root_path.parent/'Roles'/(name+'.xml')
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
            f'<Role uuid="{oid}"><Properties><Name>{name}</Name><Synonym/><Comment/></Properties>'
            '</Role></MetaDataObject>',encoding='utf-8')
        ET.SubElement(children,q+'Role').text=name
        added[name]=(oid,path)
    order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
    children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(q)))
    roles=root.find(q+'Properties/'+q+'DefaultRoles')
    roles.clear()
    for name in names:
        role=ET.SubElement(roles,'{'+xml_namespaces.READABLE+'}Item',
                           {xml_qnames.XSI+'type':'xr:MDObjectRef'})
        scopes.declarations[role]={'xr':xml_namespaces.READABLE}
        role.text='Role.'+name
    root_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    return added


def add_information_register(root_path, *, recorder=False):
    from crs_tools.metadata import metadata_structure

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


def add_calculation_register(root_path, *, search='Use'):
    from crs_tools.metadata import compiled_graph
    from crs_tools.metadata import metadata_structure
    from crs_tools.metadata import native_object_profiles

    q=configuration_export.Q;xr=compiled_graph.XR
    source=root_path.read_text(encoding='utf-8-sig')
    tree,scopes=xml_namespaces.parse(source)
    registrations=tree[0].find(q+'ChildObjects')
    plan=str(uuid.uuid4());register=str(uuid.uuid4())
    plan_name='FixtureCalculationPlan';name='FixtureCalculation'
    register_path=f'CalculationRegisters/{name}.xml'
    definitions=(
        ('ChartOfCalculationTypes',plan,plan_name,f'ChartsOfCalculationTypes/{plan_name}.xml'),
        ('CalculationRegister',register,name,register_path),
    )
    example=Path(__file__).parent/'fixtures/ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml'
    members=copy.deepcopy(ET.parse(example).getroot()[0].find(q+'ChildObjects'))
    dimension=members.find(q+'Dimension')
    props=dimension.find(q+'Properties')
    props.remove(props.find(q+'UseInTotals'))
    position=list(props).index(props.find(q+'Indexing'))
    base_dimension=ET.Element(q+'BaseDimension');base_dimension.text='false'
    props.insert(position,base_dimension);props.insert(position+1,ET.Element(q+'ScheduleLink'))
    attribute=copy.deepcopy(dimension)
    attribute.tag=q+'Attribute'
    props=attribute.find(q+'Properties')
    props.find(q+'Name').text='Notes'
    for tag in ('DenyIncompleteValues','BaseDimension'):props.remove(props.find(q+tag))
    members.insert(1,attribute)
    for member in members:member.set('uuid',str(uuid.uuid4()))
    for kind,oid,title,path in definitions:
        layout=native_object_profiles.layout(kind)
        doc=ET.Element(q+'MetaDataObject',version='2.21')
        owner=ET.SubElement(doc,q+kind,uuid=oid)
        info=ET.SubElement(owner,q+'InternalInfo')
        for category in layout['generated_categories']:
            entry=ET.SubElement(info,xr+'GeneratedType',category=category,
                name=native_object_profiles.generated_name(kind,category,title))
            for tag in ('TypeId','ValueId'):ET.SubElement(entry,xr+tag).text=str(uuid.uuid4())
        props=ET.SubElement(owner,q+'Properties')
        ET.SubElement(props,q+'Name').text=title
        ET.SubElement(props,q+'Synonym');ET.SubElement(props,q+'Comment')
        for tag,value in layout['defaults'].items():ET.SubElement(props,q+tag).text=value
        if oid==register:
            props.find(q+'ChartOfCalculationTypes').text='ChartOfCalculationTypes.'+plan_name
            field=props.find(q+'FullTextSearch')
            if search is None:props.remove(field)
            else:field.text=search
            owner.append(members)
            doc.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        target=root_path.parent/path
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(ET.tostring(doc,encoding='utf-8',xml_declaration=True))
        ET.SubElement(registrations,q+kind).text=title
    order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
    registrations[:]=sorted(registrations,key=lambda item:order.index(item.tag.removeprefix(q)))
    root_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    return register,plan,register_path


def document_movement_form(root_path, document_path, add_form):
    from crs_tools.metadata import compiled_graph
    from crs_tools.formats import xml_qnames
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


def document_tabular_fields(document_path, *, catalog_name=None, direct_reference=False):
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
    if direct_reference:
        from test_partial_inline import catalog_attribute
        attr=catalog_attribute(str(uuid.uuid4()))
        props=attr.find(q+'Properties')
        props.remove(props.find(q+'Use'))
        value=props.find(q+'FillValue')
        value.clear()
        value.set('{http://www.w3.org/2001/XMLSchema-instance}nil','true')
        props.find(q+'Type')[:]=[copy.deepcopy(values[0])]
        document.find(q+'ChildObjects').insert(0,attr)
    if catalog_name is None:
        qualifiers=ET.SubElement(values,core+'NumberQualifiers')
        for qualifier,value in (('Digits','12'),('FractionDigits','2'),('AllowedSign','Any')):
            ET.SubElement(qualifiers,core+qualifier).text=value
    tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
    tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
    document.find(q+'ChildObjects').append(section)
    document_path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
    return document.get('uuid'),name,table,field


def document_tabular_form(document_path, add_form, *, catalog_name=None, direct_reference=False):
    from test_form_reference_types import platform_form

    owner,name,table,field=document_tabular_fields(document_path,catalog_name=catalog_name,direct_reference=direct_reference)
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
    return owner,form_id,path,binding


def document_tabular_name_swap(document,add_form):
    """Create two numeric columns and a form bound to the first column by name."""
    owner,form,layout,binding=document_tabular_form(document,add_form)
    table,column=binding.split('.')[1:]
    q=configuration_export.Q
    raw=document.read_text(encoding='utf-8-sig')
    root,scopes=xml_namespaces.parse(raw)
    section=next(node for node in root[0].iter(q+'TabularSection')
                 if node.findtext(q+'Properties/'+q+'Name')==table)
    fields=section.find(q+'ChildObjects')
    first=next(node for node in fields.findall(q+'Attribute')
               if node.findtext(q+'Properties/'+q+'Name')==column)
    second=copy.deepcopy(first)
    first_id=first.get('uuid');second_id=str(uuid.uuid4())
    second.set('uuid',second_id)
    second_name='SecondSwapValue'
    second.find(q+'Properties/'+q+'Name').text=second_name
    fields.append(second)
    root.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
    root.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
    document.write_text(xml_namespaces.render(root,raw,scopes),encoding='utf-8')
    first.find(q+'Properties/'+q+'Name').text=second_name
    second.find(q+'Properties/'+q+'Name').text=column
    swapped=xml_namespaces.render(root,raw,scopes)
    return owner,form,layout,first_id,second_id,swapped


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
class IdentityCacheTests(unittest.TestCase):
    def test_only_verified_current_members_contribute_identities(self):
        import hashlib
        import zlib
        from crs_tools.build import partial_structure_preparation as lifecycle
        cache=mock.Mock()
        raw=b'body'
        compressor=zlib.compressobj(wbits=-15)
        packed=compressor.compress(raw)+compressor.flush()
        index=dict(repository_id='repo',platform='platform',root_id='root',
                   objects={'same':dict(local='v1'),'changed':dict(local='v0'),'missing':dict(local='v1')},
                   entries={'same':hashlib.sha256(raw).hexdigest()})
        cache.load_index.return_value=index
        cache.selected.return_value={'same':packed}
        rows={key:dict(local='v1') for key in index['objects']}
        read=lifecycle._cached_identity_bodies
        for binding in [('other','platform','root'),('repo','other','root'),('repo','platform','other')]:
            self.assertEqual(read(cache,*binding,rows,set(rows)),{})
        cache.selected.assert_not_called()
        args=cache,'repo','platform','root',rows,set(rows)
        self.assertEqual(read(*args),{'same':raw})
        cache.selected.assert_called_once_with(index,{'same','missing'})
        index['entries']['same']='0'*64
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):
            read(*args)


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
        state['repository_version']=str(uuid.uuid4());image=cf_records.read_cf(Path(compiled['compiled_cf']))
        image['versions']=repository_cache.service_versions(image,state['objects']);published=self.case.cache.publish(image,state)
        self.case.image=image;self.case.data.update(context=context(objects),repository_version=state['repository_version'])
        self.case.data['snapshots']={oid:snapshot(oid,docs,image[oid],{native.val(key):image[native.val(key)] for key in docs[0][11][1::2]}) for oid,docs in objects.items()}
        result=repository_baseline.run(dict(update,mode='advance',generation=published['generation'],packet=dto['data']))
        self.case.basis,self.case.coverage=repository_baseline.read_with_coverage(self.case.cache.directory,verify_all_files=True)
        self.assertEqual(self.case.basis['baseline_id'],result['baseline_id'])
        self.fixture.root=self.case.working/'Configuration.xml'
        return result

    def verify_packet(self,dto,compiled):
        sent=packet_objects(dto);image=cf_records.read_cf(Path(compiled['compiled_cf']))
        self.assertEqual(set(sent),set(dto['changed_ids'])|set(dto['new_ids']))
        for oid,(docs,body,streams) in sent.items():
            self.assertEqual(body,image[oid])
            for key,raw in streams.items():self.assertEqual(raw,image[key])
            saved=source_docs(docs);all_streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
            proof=next(row for row in dto['verification'] if row['id']==oid)
            commit_artifacts.verify_contents(native.decode_storage(snapshot(oid,saved,body,all_streams)),oid,proof)
        return sent

    def native_reference_attribute(self,catalog,definitions=None):
        import test_partial_inline

        q=configuration_export.Q
        text=catalog.read_text(encoding='utf-8-sig')
        root,scopes=xml_namespaces.parse(text)
        field_node=test_partial_inline.catalog_attribute(str(uuid.uuid4()))
        root[0].find(q+'ChildObjects').insert(0,field_node)
        root.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        scalar=xml_namespaces.render(root,text,scopes).encode()
        props=field_node.find(q+'Properties')
        types=props.find(q+'Type')
        types[:]=[]
        field=ET.SubElement(types,'{'+xml_namespaces.CORE+'}Type')
        fill=props.find(q+'FillValue')
        fill.clear()
        fill.set('{http://www.w3.org/2001/XMLSchema-instance}nil','true')
        root.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        references={}
        for oid,row in (definitions or self.case.coverage['objects']).items():
            definition=row['definition']
            if definition and definition['kind'] in ('Document','ExchangePlan'):
                field.text='cfg:'+definition['kind']+'Ref.'+definition['name']
                references[definition['kind']]=(oid,xml_namespaces.render(root,text,scopes).encode())
        return scalar,references['Document'],references['ExchangePlan']

    def test_native_declaration_type_add_retarget_and_remove(self):
        from crs_tools.metadata import compiled_graph
        from crs_tools.changes import native_input_context

        owner=self.case.ids['Catalog']
        root=self.case.ids['Configuration']
        file=self.case.materialize('Catalog')
        scalar,(doc,typed),(plan,other)=self.native_reference_attribute(file)
        file.write_bytes(typed)
        control=packet_objects(self.prepare()[0])[owner][1:]
        declaration=self.case.coverage['objects'][doc]['definition']
        raw=(Path(self.case.basis['baseline_directory'])/declaration['path']).read_bytes()
        aliases=compiled_graph.generated_type_aliases(dict(node=ET.fromstring(raw)[0]))
        alias='cfg:DocumentRef.'+declaration['name']
        wrong=aliases['cfg:DocumentObject.'+declaration['name']]
        with self.assertRaisesRegex(ValueError,'registered native identity'):
            native_input_context.Bindings(types={alias:(wrong,doc)}).check_types(control[0],layout=False)
        hidden={doc,plan}
        with self.hide_from_export(hidden):
            self.initialize_sparse_copy()
            file=self.case.materialize('Catalog')
            source=typed.decode()
            tree,scopes=xml_namespaces.parse(source)
            field=next(node for node in tree.iter('{'+xml_namespaces.CORE+'}Type') if node.text==alias)
            field.tag+='Id'
            field.text=aliases[alias]
            file.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Unverified explicit metadata TypeId'):
                self.prepare_addressed(owner,[file],set())
            for content,linked in ((typed,doc),(other,plan),(scalar,None)):
                if linked!=doc:file=self.case.materialize('Catalog')
                file.write_bytes(content)
                addressed=self.prepare_addressed(owner,[file],hidden)
                self.assertEqual(addressed['target_files'][file.relative_to(self.case.working).as_posix()],content)
                compiled=self.fixture.compile()
                request=self.request(compiled)
                if linked==doc:
                    stale=copy.deepcopy(metadata_context.context_objects(request['context']))
                    stale[doc][0][8]=native.atom(str(uuid.uuid4()))
                    with self.assertRaisesRegex(ValueError,'version differs'):
                        partial_preparation.prepare(dict(request,context=context(stale)))
                dto=partial_preparation.prepare(request)
                for result in (dto,addressed):
                    packet=packet_objects(result)
                    self.assertEqual(set(packet),{owner})
                    self.assertEqual({row['id'] for row in result['source_descriptions']},{owner})
                    expected={root:1} if linked is None else {root:1,linked:0}
                    self.assertEqual(native.metadata_relations(packet[owner][0][0][14]),expected)
                    if linked==doc:self.assertEqual(packet[owner][1:],control)
                self.assertEqual(packet_objects(dto)[owner][1:],packet_objects(addressed)[owner][1:])
                if linked:self.advance(dto,compiled)

    def test_direct_reference_in_new_declaration_does_not_export_unchanged_owner(self):
        from crs_tools.changes import object_bootstrap
        root=self.case.ids['Configuration']
        owner,file=self.fixture.clone('Catalog','DirectReferenceCatalog')
        _,(doc,typed),_=self.native_reference_attribute(file)
        file.write_bytes(typed)
        expected,_=self.prepare()
        companions=[path for path in file.with_suffix('').rglob('*') if path.is_file()]
        original=object_bootstrap.Context.declaration
        def checked(context,key):
            self.assertNotEqual(doc,key)
            return original(context,key)
        with mock.patch.object(object_bootstrap.Context,'declaration',checked):
            actual=self.prepare_addressed(root,[self.fixture.root,file,*companions],set())
        packet=packet_objects(actual)
        self.assertEqual(set(packet),{root,owner})
        self.assertEqual(native.metadata_relations(packet[owner][0][0][14]),{root:1,doc:0})
        self.assertEqual(packet[owner][1:],packet_objects(expected)[owner][1:])

    def test_new_catalog_with_native_declaration_type(self):
        root=self.case.ids['Configuration']
        definitions=self.case.coverage['objects']
        doc=next(key for key,row in self.case.coverage['objects'].items()
                 if row['definition'] and row['definition']['kind']=='Document')
        with self.hide_from_export({doc}):
            self.initialize_sparse_copy()
            owner,file=self.fixture.clone('Catalog','NativeTypesCatalog')
            _,(_,typed),_=self.native_reference_attribute(file,definitions)
            file.write_bytes(typed)
            dto,compiled=self.prepare()
            companions=[path for path in file.with_suffix('').rglob('*') if path.is_file()]
            addressed=self.prepare_addressed(root,[self.fixture.root,file,*companions],{doc})
            for result in (dto,addressed):
                packet=packet_objects(result)
                self.assertEqual(set(packet),{root,owner})
                self.assertEqual(native.metadata_relations(packet[owner][0][0][14]),{root:1,doc:0})
            self.assertEqual(packet_objects(dto)[owner][1:],packet_objects(addressed)[owner][1:])

    def test_new_catalog_uses_shared_allocation_graph_and_exact_native_streams(self):
        oid,_=self.fixture.clone('Catalog','NewStoredCatalog')
        compiled=self.fixture.compile()
        with mock.patch.object(commit_artifacts,'read_document',wraps=commit_artifacts.read_document) as documents:
            dto=partial_preparation.prepare(self.request(compiled))
        review=Path(compiled['review_file']).resolve()
        self.assertEqual(sum(call.args[0]==review for call in documents.call_args_list),1)
        self.assertEqual(dto['new_ids'],[oid])
        sent=self.verify_packet(dto,compiled);self.assertIn(oid,dict(metadata_context.children(sent[self.case.ids['Configuration']][0][0])))
        self.assertTrue(dto['review']['packet_ready']);self.assertFalse(dto['review']['committed'])

    def test_addressed_and_partial_recalculation_lifecycle_with_dimension_and_module(self):
        from crs_tools.metadata import metadata_structure
        from crs_tools.repository import repository_metadata

        q = configuration_export.Q
        register, _, relative = add_calculation_register(self.fixture.root)
        self.advance(*self.prepare())
        owner = self.case.working/relative
        raw = owner.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        children = tree[0].find(q+'ChildObjects')
        register_dimension = children.findtext(q+'Dimension/'+q+'Properties/'+q+'Name')
        fixture_path = Path(__file__).with_name('fixtures')/'native_recalculation_module.json'
        sample = json.loads(fixture_path.read_text(encoding='utf-8'))
        recalculation = sample['object_id']
        kind = 'Recalculation'
        name = 'CRSAPI_Recalculation'
        ET.SubElement(children, q+kind).text = name
        owner.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        declaration = owner.with_suffix('')/'Recalculations'/(name+'.xml')
        declaration.parent.mkdir(parents=True)
        definition = sample['xml'].replace('CRSFormOwnerCalculationRegister', owner.stem)
        definition = definition.replace('KeyDimension', register_dimension)
        declaration.write_text(definition, encoding='utf-8')
        module = declaration.with_suffix('')/'Ext/RecordSetModule.bsl'
        module.parent.mkdir(parents=True)
        module.write_bytes(base64.b64decode(sample['module']))
        key = recalculation+'.0'

        addressed = self.prepare_addressed(register, [owner, declaration, module], set())
        created, compiled = self.prepare()
        sent = self.verify_packet(created, compiled)
        self.assertEqual(addressed['new_ids'], created['new_ids'])
        self.assertEqual(created['new_ids'], [recalculation])
        self.assertEqual(addressed['changed_ids'], [register])
        addressed_records = packet_objects(addressed)
        self.assertEqual({oid: row[1:] for oid, row in addressed_records.items()},
                         {oid: row[1:] for oid, row in sent.items()})
        header = sent[recalculation][0][0]
        self.assertEqual(native.val(header[2]), metadata_structure.profile(kind)['class_id'])
        self.assertEqual(native.val(header[3]), register)
        self.assertEqual(set(sent[recalculation][2]), {key})
        self.advance(created, compiled)
        self.assertFalse(self.fixture.compile(plan=True)['has_changes'])

        source_version = repository_metadata.stream_versions(
            metadata_context.context_objects(self.case.data['context'])[recalculation][0])[key]
        raw = declaration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].find(q+'ChildObjects/'+q+'Dimension/'+q+'Properties/'+q+'Name').text = 'RenamedDimension'
        declaration.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        addressed = self.prepare_addressed(recalculation, [declaration], set())
        edited, compiled = self.prepare()
        sent = self.verify_packet(edited, compiled)
        self.assertEqual(addressed['changed_ids'], edited['changed_ids'])
        self.assertEqual(edited['changed_ids'], [recalculation])
        self.assertEqual(packet_objects(addressed)[recalculation][1:], sent[recalculation][1:])
        self.assertFalse(sent[recalculation][2])
        for packet in (addressed, edited):
            proof, = packet['verification']
            self.assertEqual(proof['streams'], [dict(name=key, version=source_version)])
        self.advance(edited, compiled)

        raw = owner.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        children = tree[0].find(q+'ChildObjects')
        children.remove(children.find(q+kind))
        owner.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        declaration.unlink()
        module.unlink()
        addressed = self.prepare_addressed(register, [owner], set())
        removed, compiled = self.prepare()
        self.assertEqual(addressed['removed_ids'], removed['removed_ids'])
        self.assertEqual(removed['removed_ids'], [recalculation])
        self.assertEqual(addressed['changed_ids'], removed['changed_ids'])
        self.assertEqual(removed['changed_ids'], [register])
        self.assertIn(key, compiled['removed_records'])
        self.assertEqual(packet_objects(addressed)[register][1:],
                         self.verify_packet(removed, compiled)[register][1:])

    def test_supplied_form_stream_with_stored_creation_and_deletion(self):
        old_name='CatalogToRemoveAlongsideForm'
        old,_=self.fixture.clone('Catalog',old_name)
        seeded,seed=self.prepare()
        self.advance(seeded,seed)
        root=self.case.ids['Configuration']
        form=self.case.ids['CommonForm']
        key=form+'.0'
        layout=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        original=layout.read_bytes()
        target=original.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
        self.assertNotEqual(target,original)
        layout.write_bytes(target)
        _,donor=self.case.prepare()
        stream=cf_records.read_records(donor['compiled_cf'],{key})[key]

        new_name='CatalogAlongsideCompiledForm'
        new,_=self.fixture.clone('Catalog',new_name)
        config=self.fixture.root
        text=config.read_text(encoding='utf-8-sig')
        config.write_text(text.replace('<Catalog>'+old_name+'</Catalog>',''),encoding='utf-8')
        result=self.fixture.compile(form_cf=donor['compiled_cf'])
        self.assertEqual(result['supplied_form_records'],[key])
        self.assertEqual(result['new_ids'],[new])
        self.assertIn(old,result['removed_ids'])
        packet=partial_preparation.prepare(self.request(result))
        self.assertEqual(packet['review']['supplied_form_records'],[key])
        payload=self.verify_packet(packet,result)
        self.assertEqual(set(payload),{root,form,new})
        self.assertEqual(payload[form][1:],(self.case.image[form],{key:stream}))
        self.assertEqual(packet['new_ids'],[new])
        self.assertIn(old,packet['removed_ids'])

        _,source=self.case.cache.load_state()
        with self.assertRaisesRegex(ValueError,'differs from whole target file'):
            self.fixture.compile(form_cf=str(source))
        self.advance(packet,result)
        self.assertEqual(layout.read_bytes(),target)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_created_form_uses_donor_and_leaves_other_new_forms_on_compiler_route(self):
        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        new=self.add_owned_form(catalog,'NewFormFromCF')
        key=new+'.0'
        path=catalog.with_suffix('')/'Forms/NewFormFromCF/Ext/Form.xml'
        original=path.read_bytes()
        donor_without_edit=self.fixture.compile()
        target=original.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
        self.assertNotEqual(target,original)
        path.write_bytes(target)
        donor=Path(self.fixture.compile()['compiled_cf'])
        records=cf_records.read_records(donor,{new,key})
        ordinary=self.add_owned_form(catalog,'OrdinaryForm')
        _,source=self.case.cache.load_state()
        without_registration=cf_records.read_records(source,{parent})
        wrong_parent=self.case.work/'wrong-registration.cf'
        cf_records.replace_records(donor,wrong_parent,without_registration)
        wrong_declaration=self.case.work/'wrong-declaration.cf'
        cf_records.replace_records(donor,wrong_declaration,{new:records[new].replace(b'NewFormFromCF',b'AnotherFormName')})
        for invalid,message in ((wrong_parent,'requested parent'),(wrong_declaration,'declaration differs'),
                                (donor_without_edit['compiled_cf'],'differs from whole target file')):
            with self.subTest(donor=Path(invalid).name),self.assertRaisesRegex(ValueError,message):
                self.fixture.compile(form_cf=str(invalid))

        result=self.fixture.compile(form_cf=str(donor))
        self.assertEqual(result['supplied_form_records'],[key])
        packet=partial_preparation.prepare(self.request(result))
        self.assertEqual(packet['review']['supplied_form_records'],[key])
        self.assertEqual(set(packet['new_ids']),{new,ordinary})
        sent=self.verify_packet(packet,result)
        self.assertEqual(native.val(sent[new][0][0][3]),parent)
        self.assertEqual(sent[new][2],{key:records[key]})
        self.assertIn(ordinary+'.0',sent[ordinary][2])
        self.advance(packet,result)
        self.assertEqual(path.read_bytes(),target)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_partial_and_addressed_packets_change_configuration_default_roles(self):
        from crs_tools.metadata import native_configuration_reader

        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        first,second='FirstDefaultRole','SecondDefaultRole'
        roles=set_default_roles(config,(first,second),create=(first,second))
        ids=tuple(roles[name][0] for name in (first,second))
        addressed=self.prepare_addressed(root,[config,*(path for _,path in roles.values())],set())
        self.assertEqual(set(addressed['new_ids']),set(ids))
        packet=packet_objects(addressed)
        body=native.Parser(packet[root][1].decode('utf-8-sig')).documents()
        self.assertEqual(native_configuration_reader.default_roles(body,root,self.case.data['platform']),ids)
        dto,compiled=self.prepare()
        self.assertEqual(set(dto['new_ids']),set(ids))
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(packet[root][1],sent[root][1])
        self.advance(dto,compiled)

        set_default_roles(config,(second,))
        addressed=self.prepare_addressed(root,[config],set())
        self.assertEqual(addressed['changed_ids'],[root])
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[root])
        self.assertFalse(dto['removed_ids'])
        body=self.verify_packet(dto,compiled)[root][1]
        self.assertEqual(packet_objects(addressed)[root][1],body)
        docs=native.Parser(body.decode('utf-8-sig')).documents()
        self.assertEqual(native_configuration_reader.default_roles(docs,root,self.case.data['platform']),(ids[1],))
        self.advance(dto,compiled)

        replacement=str(uuid.uuid4())
        definition=roles[second][1]
        definition.write_bytes(definition.read_bytes().replace(ids[1].encode(),replacement.encode()))
        addressed=self.prepare_addressed(root,[config,definition],set())
        dto,compiled=self.prepare()
        for result in (addressed,dto):
            self.assertEqual(result['new_ids'],[replacement])
            self.assertEqual(result['removed_ids'],[ids[1]])
            docs=native.Parser(packet_objects(result)[root][1].decode('utf-8-sig')).documents()
            self.assertEqual(native_configuration_reader.default_roles(docs,root,self.case.data['platform']),(replacement,))

    def test_native_root_replaces_assigned_roles_and_preserves_opaque_neighbor(self):
        from crs_tools.metadata import native_collections
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import partial_incoming
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        names=('FirstNativeDefaultRole','RetainedNativeDefaultRole','LastNativeDefaultRole')
        roles=set_default_roles(config,names,create=names)
        before=[roles[name][0] for name in names]
        self.advance(*self.prepare())

        hidden={root,before[1]}
        self.initialize_opaque_root('default-roles-native-root',hidden)
        state,source=self.case.cache.load_state()
        platform=state['platform']
        control=self.case.working/root_registration_edits.PLAN_FILE
        roles_plan=root_registration_edits.template(self.case.coverage,source,platform)['collections']['Role']
        roles_plan['after']=[oid for oid in roles_plan['before'] if oid!=before[0]]
        partial_baseline.json_file(control,dict(schema=1,collections={'Role':roles_plan}))
        with self.assertRaisesRegex(ValueError,'Removing an assigned default role requires a same-name replacement'):
            self.prepare_addressed(root,[control],{before[1]})

        changed=[]
        after=before.copy()
        for position in (0,2):
            oid=before[position]
            path=self.case.working/'Roles'/(names[position]+'.xml')
            after[position]=str(uuid.uuid4())
            path.parent.mkdir(exist_ok=True)
            declaration=roles[names[position]][1].read_bytes()
            path.write_bytes(declaration.replace(oid.encode(),after[position].encode()))
            changed.append(path)
        mapped=dict(zip(before,after))
        roles_plan['after']=[mapped.get(oid,oid) for oid in roles_plan['before']]
        partial_baseline.json_file(control,dict(schema=1,collections={'Role':roles_plan}))
        proof=dict(before=before,after=after,names={after[index]:names[index] for index in (0,2)})
        addressed=self.prepare_addressed(root,[control,*changed],{before[1]})
        source_body=self.case.image[root]
        with self.hide_from_export(hidden):
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            target=sent[root][1]
            self.assertEqual(packet_objects(addressed)[root][1],target)
            for result in (addressed,dto):
                self.assertEqual(result['review']['root_default_roles'],proof)
                self.assertEqual(set(result['new_ids']),{after[0],after[2]})
                self.assertEqual(set(result['removed_ids']),{before[0],before[2]})
            difference=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
            self.assertIn('"DefaultRoles"',difference)
            old_text=source_body.decode('utf-8-sig')
            new_text=target.decode('utf-8-sig')
            _,prior_scalar,prior_group=native_configuration_reader.default_role_fields(native.Parser(old_text).documents(),root,platform)
            identities,scalar,final_group=native_configuration_reader.default_role_fields(
                native.Parser(new_text).documents(),root,platform)
            prior,final=prior_group[2:],final_group[2:]
            self.assertEqual(list(identities),after)
            self.assertEqual(old_text[prior[1].start:prior[1].end],new_text[final[1].start:final[1].end])
            self.assertFalse(sent[root][2])
            relations=native.metadata_relations(sent[root][0][0][14])
            self.assertFalse({before[0],before[2]}&relations.keys())
            self.assertEqual({oid:relations[oid] for oid in after},{oid:1 for oid in after})

            registrations=root_registration_edits.replacements({'Role':roles_plan})
            owner_map=root_registration_edits.children(self.case.coverage)
            carried=compiled['carried_root_members']
            def validate(body):
                return native_collections.verify_root_transplant(source_body,body,root,platform,owner_map,registrations,
                    carried=carried,default_roles=proof)
            self.assertEqual(validate(target),compiled['root_collection_proof'])
            objects=metadata_context.context_objects(self.case.data['context'])
            for oid in dto['removed_ids']:
                del objects[oid]
            objects.update({oid:source_docs(docs) for oid,(docs,_,_) in sent.items()})
            incoming=dict(state,objects=repository_cache.inventory(context(objects))[1])
            incoming_proof=partial_incoming.verify_root_body(self.case.coverage,incoming,source_body,target)
            expected_groups={cls:{key:row[key] for key in ('count','sha256')}
                             for cls,row in compiled['root_collection_proof'].items()}
            self.assertEqual(incoming_proof,dict(native_root_collections=expected_groups,
                native_root_default_roles=dict(before=before,after=after)))
            dangling=splice(target,new_text,[
                native_collections.scalar_edit(scalar,prior_scalar,old_text),
                (final_group.start,final_group.end,old_text[prior_group.start:prior_group.end]),
            ])
            with self.assertRaisesRegex(ValueError,'DefaultRoles includes an unregistered role'):
                partial_incoming.verify_root_body(self.case.coverage,incoming,source_body,dangling)
            bad_scalar=splice(target,new_text,[(scalar.start,scalar.end,before[0])])
            with self.assertRaisesRegex(ValueError,'default role scalar differs'):
                validate(bad_scalar)
            swapped=splice(target,new_text,[
                (final[1].start,final[1].end,new_text[final[2].start:final[2].end]),
                (final[2].start,final[2].end,new_text[final[1].start:final[1].end]),
            ])
            with self.assertRaisesRegex(ValueError,'DefaultRoles differs from the verified replacement order'):
                validate(swapped)
            with self.assertRaisesRegex(ValueError,'Root bytes outside approved native fields'):
                validate(target.replace(b'{',b'{ ',1))

            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            self.assertIsNone(self.case.coverage['objects'][before[1]]['definition'])
            self.assertFalse(self.fixture.compile(True)['has_changes'])

            nonfirst=str(uuid.uuid4())
            roles_plan['before']=roles_plan['after'].copy()
            roles_plan['after']=[nonfirst if oid==after[2] else oid for oid in roles_plan['before']]
            partial_baseline.json_file(control,dict(schema=1,collections={'Role':roles_plan}))
            previous_declaration=roles[names[2]][1].read_bytes()
            changed[-1].write_bytes(previous_declaration.replace(before[2].encode(),nonfirst.encode()))
            dto,compiled=self.prepare()
            body=self.verify_packet(dto,compiled)[root][1].decode('utf-8-sig')
            identities,retained_scalar,_=native_configuration_reader.default_role_fields(
                native.Parser(body).documents(),root,platform)
            self.assertEqual(list(identities),[*after[:2],nonfirst])
            self.assertEqual(new_text[scalar.start:scalar.end],body[retained_scalar.start:retained_scalar.end])

    def test_explicit_native_default_roles_prepare_reorder_and_clear(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        names=('ExplicitFirstRole','ExplicitSecondRole','ExplicitOpaqueRole')
        roles=set_default_roles(config,names[:2],create=names)
        first,second,opaque=(roles[name][0] for name in names)
        self.advance(*self.prepare())

        hidden={root,opaque}
        self.initialize_opaque_root('explicit-default-roles',hidden)
        self.assertIsNone(self.case.coverage['objects'][opaque]['definition'])
        state,source=self.case.cache.load_state()
        plan=root_registration_edits.template(self.case.coverage,source,state['platform'])
        self.assertEqual(plan['default_roles'],dict(before=[first,second],after=[first,second]))
        control=self.case.working/root_registration_edits.PLAN_FILE

        for before,after,error in (
            ([second],[opaque],'DefaultRoles changed since the plan'),
            ([first,second],[opaque,opaque],'Invalid or duplicate root child UUID'),
            ([first,second],[self.case.ids['Catalog']],'DefaultRoles includes an unregistered role'),
        ):
            partial_baseline.json_file(control,dict(schema=1,collections={},default_roles=dict(before=before,after=after)))
            with self.subTest(after=after),self.assertRaisesRegex(ValueError,error):
                self.prepare_addressed(root,[control],set())

        source_image=self.case.image.copy()
        after=[opaque,second,first]
        plan['default_roles']['after']=after
        partial_baseline.json_file(control,plan)
        addressed=self.prepare_addressed(root,[control],{opaque})
        with self.hide_from_export(hidden):
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
            self.assertEqual(set(sent),{root})
            self.assertEqual(sent[root][2],{})
            self.assertEqual(dto['review']['root_default_roles']['after'],after)
            diff=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
            self.assertIn('"DefaultRoles"',diff)
            self.advance(dto,compiled)

        for oid in (first,second,opaque):
            self.assertEqual(self.case.image[oid],source_image[oid])
        self.assertFalse(self.prepare_addressed(root,[control],set())['has_changes'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])

        partial_baseline.json_file(control,dict(schema=1,collections={},default_roles=dict(before=after,after=[])))
        addressed=self.prepare_addressed(root,[control],set())
        with self.hide_from_export(hidden):
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
            documents=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
            self.assertEqual(native_configuration_reader.default_roles(documents,root,state['platform']),())
            self.advance(dto,compiled)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_explicit_native_default_roles_can_assign_new_role_and_remove_old_role(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        first,second='RetainedDefaultRole','RemovedDefaultRole'
        roles=set_default_roles(config,(first,second),create=(first,second))
        keep,old=(roles[name][0] for name in (first,second))
        self.advance(*self.prepare())

        self.initialize_opaque_root('explicit-default-roles-register',{root})
        state,source=self.case.cache.load_state()
        plan=root_registration_edits.template(self.case.coverage,source,state['platform'])
        control=self.case.working/root_registration_edits.PLAN_FILE
        replacement=str(uuid.uuid4())
        name='DifferentDefaultRole'
        declaration=self.case.working/'Roles'/(name+'.xml')
        declaration.parent.mkdir(exist_ok=True)
        raw=roles[second][1].read_bytes()
        declaration.write_bytes(raw.replace(old.encode(),replacement.encode()).replace(second.encode(),name.encode()))
        members=plan['collections']['Role']
        members['after']=[replacement if oid==old else oid for oid in members['before']]
        partial_baseline.json_file(control,plan)
        with self.assertRaisesRegex(ValueError,'Removing an assigned default role requires a same-name replacement'):
            self.prepare_addressed(root,[control,declaration],set())
        plan['default_roles']['after']=[replacement,keep]
        partial_baseline.json_file(control,plan)

        addressed=self.prepare_addressed(root,[control,declaration],set())
        with self.hide_from_export({root}):
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root,replacement})
            self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
            self.assertEqual(dto['removed_ids'],[old])
            self.assertEqual(dto['new_ids'],[replacement])
            documents=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
            self.assertEqual(native_configuration_reader.default_roles(documents,root,state['platform']),(replacement,keep))
            self.advance(dto,compiled)
        self.assertNotIn(old,self.case.coverage['objects'])
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_native_root_text_properties_and_packet_version(self):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        language=self.case.ids['Language']
        self.initialize_opaque_root('explicit-root-text',{root})
        state,source=self.case.cache.load_state()
        platform=state['platform']
        control=self.case.working/root_registration_edits.PLAN_FILE
        plan=root_registration_edits.template(self.case.coverage,source,platform)
        name_prefix_projection=native_configuration_reader.COMPILER_NAME_PREFIX_SLOT
        initial_documents=native.Parser(self.case.image[root].decode('utf-8-sig')).documents()
        initial_properties=native_configuration_reader.reference_properties(initial_documents,root,platform)
        fields=plan['properties']
        values=dict(Version='9.12.3',Vendor='Example & "Team"',NamePrefix='CRS',
                    UpdateCatalogAddress='https://example.test/a?x=1&y=2',Comment='First "line" & text\nSecond line')
        self.assertEqual(set(fields),set(values))

        for invalid,error in (
            ({'UnknownSetting':dict(before='',after='x')},'Unknown Configuration text property'),
            ({'Version':dict(before='stale',after='9.12.3')},'Configuration text property changed since'),
            ({'Version':dict(before='',after=9)},'Configuration text property requires before and after strings'),
        ):
            partial_baseline.json_file(control,dict(schema=1,collections={},properties=invalid))
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,error):
                self.prepare_addressed(root,[control],set())

        prior={name:entry['before'] for name,entry in fields.items()}
        for name,value in values.items():
            fields[name]['after']=value
        plan['default_language']['after']=None
        partial_baseline.json_file(control,plan)

        def prepare(expected):
            addressed=self.prepare_addressed(root,[control],set())
            with self.hide_from_export({root}):
                dto,compiled=self.prepare()
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(set(sent),{root})
                self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
                self.assertEqual(sent[root][2],{})
                self.assertEqual(dto['version_code'],expected['Version'])
                self.assertEqual(addressed['version_code'],expected['Version'])
                documents=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
                actual=native_configuration_reader.text_property_fields(documents,root,platform)
                normalize=native_configuration_reader.normalize_text_property
                self.assertEqual({name:normalize(native.val(node)) for name,node in actual.items()},expected)
                packet_properties=native_configuration_reader.reference_properties(documents,root,platform)
                self.assertEqual(native.render(packet_properties[name_prefix_projection]),
                                 native.render(initial_properties[name_prefix_projection]))
                self.assertIsNone(native_configuration_reader.default_language_field(documents,root,platform)[0])
                self.assertIn(language,self.case.image)
                diff=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
                self.assertIn('"Version"',diff)
                self.assertEqual(dto['review']['root_properties']['Version']['after'],expected['Version'])
                self.advance(dto,compiled)
            self.assertFalse(self.prepare_addressed(root,[control],set())['has_changes'])
            self.assertFalse(self.fixture.compile(True)['has_changes'])

        self.assertTrue(any(prior[name]!=values[name] for name in values))
        prepare(values)
        cleared=dict.fromkeys(values,'')
        partial_baseline.json_file(control,dict(schema=1,collections={},properties={
            name:dict(before=value,after=cleared[name]) for name,value in values.items()}))
        prepare(cleared)

    def test_whole_configuration_xml_keeps_the_native_prefix_in_partial_and_addressed_packets(self):
        from crs_tools.exports import root_prefix_projection
        from test_settings_storage import set_property

        root=self.case.ids['Configuration']
        config=self.fixture.root
        _,_,original_slot=root_prefix_projection.fields(self.case.image[root],root,self.case.data['platform'])
        for prefix,version in (('CRS','9.1'),('CRS','9.2'),('','9.3')):
            with self.subTest(prefix=prefix,version=version):
                set_property(config,'NamePrefix',prefix)
                set_property(config,'Version',version)
                addressed=self.prepare_addressed(root,[config],set())
                dto,compiled=self.prepare()
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(set(sent),{root})
                for packet in (dto,addressed):
                    _,actual,compiler_slot=root_prefix_projection.fields(
                        packet_objects(packet)[root][1],root,self.case.data['platform'])
                    self.assertEqual(native.val(actual),prefix)
                    self.assertEqual(native.render(compiler_slot),native.render(original_slot))
                    self.assertEqual(packet['version_code'],version)
                self.advance(dto,compiled)

    def test_explicit_native_default_language_combines_assignments_and_registrations(self):
        from crs_tools.metadata import native_collections
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import partial_incoming
        from crs_tools.changes import root_registration_edits

        root=self.case.ids['Configuration']
        original_language=self.case.ids['Language']
        config=self.case.working/'Configuration.xml'
        role_name='NativeDefaultLanguageRole'
        role=set_default_roles(config,(),create=(role_name,))[role_name][0]
        self.advance(*self.prepare())

        hidden={root,original_language}
        self.initialize_opaque_root('explicit-default-language',hidden)
        self.assertIsNone(self.case.coverage['objects'][original_language]['definition'])
        state,source=self.case.cache.load_state()
        platform=state['platform']
        control=self.case.working/root_registration_edits.PLAN_FILE
        plan=root_registration_edits.template(self.case.coverage,source,platform)
        self.assertEqual(plan['default_language'],dict(before=original_language,after=original_language))

        for before,after,error in (
            (role,None,'DefaultLanguage changed since the plan'),
            (original_language,role,'DefaultLanguage is not a registered language'),
            (original_language,native.ZERO,'DefaultLanguage requires before and after language UUIDs or null'),
        ):
            partial_baseline.json_file(control,dict(schema=1,collections={},default_language=dict(before=before,after=after)))
            with self.subTest(after=after),self.assertRaisesRegex(ValueError,error):
                self.prepare_addressed(root,[control],set())

        replacement=str(uuid.uuid4())
        name='ReplacementDefaultLanguage'
        declaration=self.case.working/'Languages'/(name+'.xml')
        declaration.parent.mkdir(exist_ok=True)
        declaration.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
            f'<Language uuid="{replacement}"><Properties><Name>{name}</Name><Synonym/><Comment/>'
            '<LanguageCode>en</LanguageCode></Properties></Language></MetaDataObject>',encoding='utf-8')
        members=plan['collections']['Language']
        members['after']=[replacement if oid==original_language else oid for oid in members['before']]
        plan['default_language']['after']=replacement
        plan['default_roles']['after']=[role]
        partial_baseline.json_file(control,plan)

        addressed=self.prepare_addressed(root,[control,declaration],{original_language})
        with self.hide_from_export(hidden):
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root,replacement})
            self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
            self.assertEqual(dto['removed_ids'],[original_language])
            self.assertEqual(dto['new_ids'],[replacement])
            documents=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
            self.assertEqual(native_configuration_reader.default_language_field(documents,root,platform)[0],replacement)
            self.assertEqual(native_configuration_reader.default_roles(documents,root,platform),(role,))
            difference=(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8')
            self.assertIn('"DefaultLanguage"',difference)
            self.assertIn('"DefaultRoles"',difference)

            objects=metadata_context.context_objects(self.case.data['context'])
            objects.pop(original_language)
            objects.update({oid:source_docs(row[0]) for oid,row in sent.items()})
            incoming=dict(state,objects=repository_cache.inventory(context(objects))[1])
            source_root=self.case.image[root]
            proof=partial_incoming.verify_root_body(self.case.coverage,incoming,source_root,sent[root][1])
            self.assertEqual(proof['native_root_default_language'],dict(before=original_language,after=replacement))
            self.assertEqual(proof['native_root_default_roles'],dict(before=[],after=[role]))
            dangling,_=native_collections.edit_collections(source_root,sent[root][1],root,'Configuration',platform,
                root_registration_edits.children(self.case.coverage),
                root_registration_edits.replacements({'Language':members}),{},keep_source_body=True,reviewing=True)
            with self.assertRaisesRegex(ValueError,'DefaultLanguage is not a registered language'):
                partial_incoming.verify_root_body(self.case.coverage,incoming,source_root,dangling)
            self.advance(dto,compiled)

        self.assertFalse(self.fixture.compile(True)['has_changes'])
        self.initialize_opaque_root('explicit-retained-default-language',{root,replacement})
        control=self.case.working/root_registration_edits.PLAN_FILE
        for before,after in ((replacement,None),(None,replacement)):
            partial_baseline.json_file(control,dict(schema=1,collections={},default_language=dict(before=before,after=after)))
            addressed=self.prepare_addressed(root,[control],{replacement} if after else set())
            with self.hide_from_export({root,replacement}):
                dto,compiled=self.prepare()
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(set(sent),{root})
                self.assertEqual(sent[root][1],packet_objects(addressed)[root][1])
                documents=native.Parser(sent[root][1].decode('utf-8-sig')).documents()
                self.assertEqual(native_configuration_reader.default_language_field(documents,root,platform)[0],after)
                self.assertEqual(native_configuration_reader.default_roles(documents,root,platform),(role,))
                self.advance(dto,compiled)
            self.assertFalse(self.prepare_addressed(root,[control],set())['has_changes'])
            self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_incoming_opaque_root_verifies_default_roles_and_receipt(self):
        from crs_tools.metadata import native_collections
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import partial_incoming

        root=self.case.ids['Configuration']
        config=self.case.working/'Configuration.xml'
        names=('IncomingFirstRole','IncomingSecondRole')
        roles=set_default_roles(config,names,create=names)
        self.advance(*self.prepare())
        role_ids=[roles[name][0] for name in names]
        state,source=self.case.cache.load_state()
        original=self.case.image[root]

        set_default_roles(config,(names[1],))
        addressed=self.prepare_addressed(root,[config],set())
        target=packet_objects(addressed)[root][1]
        image=dict(self.case.image)
        image[root]=target
        final=self.case.work/'incoming-default-roles.cf'
        cf_records.write_cf(final,image)
        received=dict(state,entries={**state['entries'],root:repository_cache.digest(target)})
        self.initialize_opaque_root('incoming-default-roles-opaque',{root})
        reference=self.case.coverage
        receipt=dict(source_objects=state['objects'],expected_entries=state['entries'],expected_objects={})
        self.assertEqual(partial_incoming.verify_root_changes(reference,receipt,received,source,final),
            dict(native_root_default_roles=dict(before=role_ids,after=role_ids[1:])))
        with self.assertRaisesRegex(ValueError,'Root submission changed'):
            partial_incoming.verify_root_changes(reference,
                dict(receipt,expected_objects={root:state['objects'][root]}),received,source,final)

        text=target.decode('utf-8-sig')
        _,scalar,group=native_configuration_reader.default_role_fields(
            native.Parser(text).documents(),root,state['platform'])
        unknown=self.case.ids['Catalog']
        foreign=splice(target,text,[(scalar.start,scalar.end,unknown),
            (group.start,group.end,text[group.start:group.end].replace(role_ids[1],unknown))])
        with self.assertRaisesRegex(ValueError,'DefaultRoles includes an unregistered role'):
            partial_incoming.verify_root_body(reference,received,original,foreign)
        with self.assertRaisesRegex(ValueError,'outside verified registrations and root properties'):
            partial_incoming.verify_root_body(reference,received,original,target.replace(b'{',b'{ ',1))

    def check_partial_form_constants_set(self, *, opaque_root=False):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.metadata import compiled_graph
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

    def test_frozen_form_rebinds_non_main_constants_data_path_and_use_always(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import partial_form_files
        from test_form_reference_types import constants_set_form

        name='ReplacementFormConstant'
        previous,declaration=self.fixture.clone('Constant',name)
        form=self.case.ids['CommonForm']
        layout=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        raw=layout.read_text(encoding='utf-8-sig')
        xml=constants_set_form(raw,main=False,constant=name)
        always=('<Attribute name="AlwaysConstants" id="301">'
                '<Type><v8:Type>cfg:ConstantsSet</v8:Type></Type>'
                '<UseAlways><Field>AlwaysConstants.'+name+'</Field></UseAlways></Attribute>')
        layout.write_text(xml.replace('</Attributes>',always+'</Attributes>',1),encoding='utf-8')
        self.advance(*self.prepare())
        attributes={'FormConstants':'0','AlwaysConstants':'0'}
        stream=form+'.0'
        before=partial_form_files.attribute_chains(native_form_reader.bundle(self.case.image[stream]),attributes)
        self.assertEqual(before.keys(),attributes.keys())
        self.assertTrue(all(any(previous in part for chain in chains for part in chain) for chains in before.values()))
        frozen=Path(self.case.basis['baseline_directory'])
        originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if row['owner_ids']==[form]}
        for path in originals:
            (self.case.working/path).unlink(missing_ok=True)
        replacement,replacement_path=self.fixture.clone('Constant',name,register=False)
        self.assertEqual(replacement_path,declaration)
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[previous])
        self.assertEqual(compiled['form_path_retargets'][stream]['attribute_paths'],
                         {name:{previous:replacement} for name in attributes})
        native_after=sent[form][2][stream]
        after=partial_form_files.attribute_chains(native_form_reader.bundle(native_after),attributes)
        self.assertEqual(after,{name:{tuple(part.replace(previous,replacement) for part in chain) for chain in chains}
                                for name,chains in before.items()})
        damaged=native_after.replace(replacement.encode(),previous.encode(),1)
        with self.assertRaisesRegex(ValueError,'Compiled form did not bind its replacement DataPath'):
            partial_form_files.verify_retargets({},compiled['form_path_retargets'],self.case.image,{stream:damaged},{})
        relations=native.metadata_relations(sent[form][0][0][14])
        self.assertEqual(relations.get(replacement),1)
        self.assertNotIn(previous,relations)
        self.assertFalse(layout.exists())
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_rebinding_uses_working_module_with_a_frozen_form_layout(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import partial_form_files
        from test_form_reference_types import constants_set_form

        name='ReplacementFormConstant'
        previous,_=self.fixture.clone('Constant',name)
        form=self.case.ids['CommonForm']
        layout=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        module=layout.parent/'Form/Module.bsl'
        module_path=module.relative_to(self.case.working).as_posix()
        layout_path=layout.relative_to(self.case.working).as_posix()
        layout.write_text(constants_set_form(layout.read_text(encoding='utf-8-sig'),main=False,constant=name),encoding='utf-8')
        self.advance(*self.prepare())
        stream=form+'.0'
        frozen_layout=(Path(self.case.basis['baseline_directory'])/layout_path).read_bytes()
        for existing in (False,True):
            with self.subTest(existing_module=existing):
                self.assertEqual(module_path in self.case.coverage['files'],existing)
                for path,row in self.case.coverage['files'].items():
                    if row['owner_ids']==[form]:
                        (self.case.working/path).unlink(missing_ok=True)
                source=b'// Updated module\r\n' if existing else b'// New module\r\n'
                module.parent.mkdir(parents=True,exist_ok=True)
                module.write_bytes(source)
                replacement,_=self.fixture.clone('Constant',name,register=False)
                dto,compiled=self.prepare()
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(dto['new_ids'],[replacement])
                self.assertEqual(dto['removed_ids'],[previous])
                proof=compiled['form_path_retargets'][stream]
                self.assertEqual(proof['references'],{previous:replacement})
                self.assertEqual(proof['module_path'],module_path)
                self.assertIn(module_path,compiled['changed_files'])
                raw=sent[form][2][stream]
                self.assertTrue(xml_compare.file_equal(module_path,source,native.val(native_form_reader.bundle(raw)[2]).encode()))
                with self.assertRaisesRegex(ValueError,'differs from the submitted form module'):
                    partial_form_files.verify_retargets({},compiled['form_path_retargets'],self.case.image,{stream:raw},
                                                        {module_path:b'// Different module'})
                self.advance(dto,compiled)
                frozen=Path(self.case.basis['baseline_directory'])
                self.assertEqual((frozen/layout_path).read_bytes(),frozen_layout)
                self.assertTrue(xml_compare.file_equal(module_path,(frozen/module_path).read_bytes(),source))
                self.assertFalse(layout.exists() or self.fixture.compile(True)['has_changes'])
                previous=replacement

    def test_sparse_form_module_can_join_an_unrelated_stored_creation(self):
        from crs_tools.metadata.forms import native_form_reader

        form=self.case.ids['CommonForm']
        definition=self.case.materialize('CommonForm')
        layout=definition.with_suffix('')/'Ext/Form.xml'
        original_layout=layout.read_bytes()
        definition.unlink();layout.unlink()
        module=layout.parent/'Form/Module.bsl'
        source=b'// Module with unrelated registration\r\n'
        module.parent.mkdir(parents=True,exist_ok=True);module.write_bytes(source)
        catalog,_=self.fixture.clone('Catalog','AddedAlongsideSparseModule')
        plan=self.fixture.compile(True)
        relative=module.relative_to(self.case.working).as_posix()
        self.assertIn(form,plan['external_snapshot_ids'])
        self.assertIn(dict(name=form+'.0',owner_id=form,path=relative,option='bootstrap-resource'),plan['routed_records'])
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[catalog])
        sent=self.verify_packet(dto,compiled)
        stream=sent[form][2][form+'.0']
        self.assertTrue(xml_compare.file_equal(relative,source,native.val(native_form_reader.bundle(stream)[2]).encode()))
        self.assertIn(relative,compiled['changed_files'])
        layout_path=layout.relative_to(self.case.working).as_posix()
        self.assertNotIn(layout_path,compiled['changed_files'])
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual((frozen/layout_path).read_bytes(),original_layout)
        self.assertFalse(layout.exists() or definition.exists() or self.fixture.compile(True)['has_changes'])

        module.unlink()
        layout.write_bytes(original_layout.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        catalog,_=self.fixture.clone('Catalog','AddedAlongsideSparseLayout')
        dto,compiled=self.prepare()
        self.assertEqual(dto['new_ids'],[catalog])
        self.assertIn(layout_path,compiled['changed_files'])
        self.assertNotIn(relative,compiled['changed_files'])
        sent=self.verify_packet(dto,compiled)
        stream=sent[form][2][form+'.0']
        self.assertTrue(xml_compare.file_equal(relative,source,native.val(native_form_reader.bundle(stream)[2]).encode()))
        self.advance(dto,compiled)
        self.assertFalse(module.exists() or definition.exists() or self.fixture.compile(True)['has_changes'])

    def test_first_native_module_uses_a_frozen_catalog_and_preserves_its_files(self):
        from crs_tools.exports.export_coverage import _module

        owner=self.case.ids['Catalog']
        definition=self.case.materialize('Catalog')
        frozen=Path(self.case.basis['baseline_directory'])
        originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if row['owner_ids']==[owner]}
        for name in originals:
            (self.case.working/name).unlink(missing_ok=True)
        module=definition.with_suffix('')/'Ext/ObjectModule.bsl'
        relative=module.relative_to(self.case.working).as_posix()
        module.parent.mkdir(parents=True,exist_ok=True)
        module.write_bytes(b'')
        plan=self.fixture.compile(True)
        self.assertFalse(plan['has_changes'])
        self.assertIn(relative,plan['ignored_empty_files'])
        unmapped=module.with_name('UnmappedModule.bsl')
        unmapped.write_bytes(b'// Unmapped file\r\n')
        with self.assertRaisesRegex(ValueError,'New partial files require explicit creation support'):
            self.fixture.compile(True)
        unmapped.unlink()
        source=b'// First object module\r\n'
        module.write_bytes(source)
        plan=self.fixture.compile(True)
        self.assertIn(dict(name=owner+'.0',owner_id=owner,path=relative,option='bootstrap-resource'),plan['routed_records'])
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertEqual(compiled['added_records'],[owner+'.0'])
        self.assertEqual(compiled['changed_records'],[])
        sent=self.verify_packet(dto,compiled)
        self.assertTrue(xml_compare.file_equal(relative,source,_module(sent[owner][2][owner+'.0']).encode()))
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(any((self.case.working/name).exists() for name in originals))
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_metadata_only_edit_preserves_sparse_native_modules_in_both_paths(self):
        owner=self.case.ids['Catalog']
        declaration=self.case.materialize('Catalog')
        relative=declaration.relative_to(self.case.working).as_posix()
        frozen=Path(self.case.basis['baseline_directory'])
        siblings={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                  if row['owner_ids']==[owner] and name!=relative}
        streams={key for key,row in self.case.coverage['entries'].items() if row['owner_id']==owner and key!=owner}
        self.assertTrue(siblings and streams)
        for name in siblings:
            (self.case.working/name).unlink(missing_ok=True)
        q=configuration_export.Q
        for stored in (False,True):
            with self.subTest(stored=stored):
                text=declaration.read_text(encoding='utf-8-sig')
                tree,scopes=xml_namespaces.parse(text)
                tree[0].find(q+'Properties/'+q+'Comment').text='Second sparse edit' if stored else 'First sparse edit'
                declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
                if stored:
                    created,_=self.fixture.clone('Catalog','AddedAlongsideSparseMetadata')
                _,source=self.case.cache.load_state()
                before,service=cf_records.record_fingerprints(source)
                plan=self.fixture.compile(True)
                self.assertNotIn(owner,plan['external_snapshot_ids'])
                dto,compiled=self.prepare()
                self.assertEqual(dto['new_ids'],[created] if stored else [])
                self.assertIn(owner,dto['changed_ids'])
                self.assertFalse(streams&set(compiled['changed_records']))
                self.assertFalse(set(siblings)&set(compiled['changed_files']))
                if not stored:
                    self.assertEqual(compiled['changed_records'],[owner])
                after,compiled_service=cf_records.record_fingerprints(compiled['compiled_cf'])
                self.assertEqual({key:after[key] for key in streams},{key:before[key] for key in streams})
                versions=repository_cache.versions(service['versions'])
                updated=repository_cache.versions(compiled_service['versions'])
                self.assertEqual({key:updated[key] for key in streams},{key:versions[key] for key in streams})
                self.verify_packet(dto,compiled)
                self.advance(dto,compiled)
                frozen=Path(self.case.basis['baseline_directory'])
                self.assertEqual({name:(frozen/name).read_bytes() for name in siblings},siblings)
                self.assertFalse(any((self.case.working/name).exists() for name in siblings))
                self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_partial_form_dynamic_list_and_any_reference_with_an_opaque_root(self):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.metadata import metadata_type_sets as types
        from crs_tools.metadata import native_configuration_reader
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
        with self.hide_from_export({root}), mock.patch('crs_tools.metadata.forms.native_form_reader.object_paths',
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

    def test_frozen_form_rebinds_dynamic_list_main_table_after_replacement(self):
        self.assert_dynamic_list_rebinding()

    def test_opaque_form_rebinds_dynamic_list_main_table_with_a_homepage_reference(self):
        self.assert_dynamic_list_rebinding(hide_declaration=True)

    def assert_dynamic_list_rebinding(self,*,hide_declaration=False):
        from contextlib import nullcontext
        from crs_tools.metadata import metadata_type_sets
        from crs_tools.metadata.forms import native_form_reader
        from test_form_reference_types import platform_form

        name='DynamicListReplacementTarget'
        previous,declaration=self.fixture.clone('Catalog',name)
        form=self.case.ids['CommonForm']
        layout=self.case.materialize('CommonForm').with_suffix('')/'Ext/Form.xml'
        raw=layout.read_text(encoding='utf-8-sig')
        layout.write_text(platform_form(raw,metadata_type_sets.DYNAMIC_LIST,main=False,table='Catalog.'+name),encoding='utf-8')
        self.advance(*self.prepare())
        layout_name=layout.relative_to(self.case.working)
        declaration_name=declaration.relative_to(self.case.working)
        stream=form+'.0'
        before=native_form_reader.dynamic_list_tables(native_form_reader.bundle(self.case.image[stream]))
        self.assertEqual(before,{'PlatformValue':('0',previous)})
        with self.hide_from_export({form}) if hide_declaration else nullcontext():
            if hide_declaration:
                self.initialize_sparse_copy()
                self.assertIsNone(self.case.coverage['objects'][form]['definition'])
            frozen=Path(self.case.basis['baseline_directory'])
            originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                       if row['owner_ids']==[form]}
            for path in originals:
                (self.case.working/path).unlink(missing_ok=True)
            replacement,replacement_path=self.fixture.clone('Catalog',name,register=False)
            self.assertEqual(replacement_path,self.case.working/declaration_name)
            dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(dto['new_ids'],[replacement])
            self.assertEqual(dto['removed_ids'],[previous])
            self.assertIn(form,dto['changed_ids'])
            proof=compiled['form_path_retargets'][stream]
            self.assertEqual(proof['dynamic_tables'],{'PlatformValue':previous})
            self.assertEqual(proof['references'],{previous:replacement})
            after=native_form_reader.dynamic_list_tables(native_form_reader.bundle(sent[form][2][stream]))
            self.assertEqual(after,{'PlatformValue':('0',replacement)})
            self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{self.case.ids['Configuration']:1,replacement:1})
            self.assertFalse((self.case.working/layout_name).exists())
            self.advance(dto,compiled)
            frozen=Path(self.case.basis['baseline_directory'])
            self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
            self.assertFalse(self.fixture.compile(True)['has_changes'])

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

    def test_frozen_document_and_form_rebind_a_same_named_movement_register_replacement(self):
        from crs_tools.metadata.forms import form_register_records
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,previous,form,layout,_=document_movement_form(self.fixture.root,document,self.add_owned_form)
        self.advance(*self.prepare())
        stream=form+'.0'
        original=native_form_reader.bundle(self.case.image[stream])
        type_id,=metadata_type_references.type_ids(original)
        self.assertEqual(form_register_records.native_links(original,type_id),{previous})
        frozen=Path(self.case.basis['baseline_directory'])
        originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if row['owner_ids']==[form] or row['owner_ids']==[owner]}
        for name in originals:
            (self.case.working/name).unlink(missing_ok=True)
        register=self.case.working/self.case.coverage['objects'][previous]['definition']['path']
        raw=register.read_bytes()
        readable='{'+xml_namespaces.READABLE+'}'
        replacements={value:str(uuid.uuid4()) for node in ET.fromstring(raw).iter()
                      for value in (node.get('uuid'),node.text if node.tag in (readable+'TypeId',readable+'ValueId') else None)
                      if value}
        replacement=replacements[previous]
        for old,new in replacements.items():
            raw=raw.replace(old.encode(),new.encode())
        register.write_bytes(raw)
        plan=self.fixture.compile(True)
        self.assertIn(owner,plan['snapshot_ids'])
        self.assertIn(form,plan['external_snapshot_ids'])
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[previous])
        self.assertTrue({owner,form}<=set(dto['changed_ids']))
        self.assertEqual(compiled['stationary_content_retargets'],{owner:{previous:replacement}})
        self.assertEqual(compiled['form_path_retargets'][stream]['references'],{previous:replacement})
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1,replacement:1})
        document_links=native.metadata_relations(sent[owner][0][0][14])
        self.assertEqual(document_links[replacement],0)
        self.assertNotIn(previous,document_links)
        compiled_form=native_form_reader.bundle(sent[form][2][stream])
        self.assertEqual(form_register_records.native_links(compiled_form,type_id),{replacement})
        self.assertFalse(document.exists() or layout.exists())
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_partial_document_form_reconciles_a_reference_crossing(self):
        from crs_tools.changes import form_reference_paths

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        catalog=self.case.ids['Catalog']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        document=self.case.materialize('Document')
        owner,form,path,binding=document_tabular_form(document,self.add_owned_form,catalog_name=name,direct_reference=True)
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
        root=self.case.ids['Configuration']
        for target in (field_path,binding+'.Code','PlatformValue.InlineA.Code','PlatformValue.InlineA'):
            common_path.write_text(xml.replace(field_path,target),encoding='utf-8')
            addressed=self.prepare_addressed(common,[common_path],set())
            verify=form_reference_paths.verify_foreign_paths
            with mock.patch.object(form_reference_paths,'verify_foreign_paths',wraps=verify) as checked:
                dto,compiled=self.prepare()
            sent=self.verify_packet(dto,compiled)
            expected={root:1,owner:1}
            if target.endswith('.Code'):
                expected[catalog]=1
                self.assertIn(catalog,dto['review']['dependency_ids'])
            for packet in (sent,packet_objects(addressed)):
                self.assertEqual(set(packet),{common})
                self.assertEqual(native.metadata_relations(packet[common][0][0][14]),expected)
                self.assertEqual(packet[common][1:],sent[common][1:])
            if target==binding+'.Code':
                text,actual,index=checked.call_args.args
                with self.assertRaisesRegex(ValueError,'missing a native reference path'):
                    verify(text.replace(binding+'.Code',binding+'.Description'),actual,index)
            self.advance(dto,compiled)

    def test_partial_rebinds_unchanged_form_after_tabular_columns_swap_names(self):
        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,layout,first,second,swapped=document_tabular_name_swap(document,self.add_owned_form)
        self.advance(*self.prepare())
        stream=form+'.0'
        original=layout.read_bytes()
        self.assertIn(first.encode(),self.case.image[stream])
        self.assertNotIn(second.encode(),self.case.image[stream])
        document.write_text(swapped,encoding='utf-8')
        declaration=self.case.working/self.case.coverage['objects'][form]['definition']['path']
        relative=layout.relative_to(self.case.working).as_posix()
        note='Native record changed: '+relative+' ['+stream+']'
        addressed=self.prepare_addressed(owner,[document,declaration,layout],{self.case.ids['Configuration']})
        self.assertEqual(addressed['review']['retargeted_streams'],{stream:[first]})
        self.assertIn(note,addressed['review']['diff'])
        self.assertIn(second.encode(),packet_objects(addressed)[form][2][stream])

        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['changed_ids']),{owner,form})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(compiled['retargeted_streams'],{stream:[first]})
        self.assertEqual(dto['review']['retargeted_streams'],compiled['retargeted_streams'])
        self.assertIn(relative,compiled['changed_files'])
        self.assertIn(note,(Path(compiled['review_file']).parent/'changes.diff').read_text(encoding='utf-8'))
        self.assertIn(second.encode(),sent[form][2][stream])
        self.assertNotIn(first.encode(),sent[form][2][stream])
        self.assertTrue({first,second}<={native.val(value) for value in sent[owner][0][0][13][1:]})
        self.advance(dto,compiled)
        self.assertEqual(layout.read_bytes(),original)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_frozen_form_rebinds_direct_indexed_and_aggregate_paths_after_replacing_column(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import metadata_type_references

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,layout,previous,unused,_=document_tabular_name_swap(document,self.add_owned_form)
        raw=layout.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        namespace=tree.tag.partition('}')[0]+'}'
        controls=tree.find(namespace+'ChildItems')
        aggregate=controls.find(namespace+'InputField')
        prefix,_,leaf=aggregate.findtext(namespace+'DataPath').rpartition('.')
        for offset,path in enumerate((prefix+'.'+leaf.removeprefix('Total'),prefix+'[0].'+leaf.removeprefix('Total'))):
            field=copy.deepcopy(aggregate)
            name='ColumnBinding'+str(offset)
            field.set('name',name);field.set('id',str(201+3*offset))
            field.find(namespace+'DataPath').text=path
            for index,tag in enumerate(('ContextMenu','ExtendedTooltip'),1):
                element=field.find(namespace+tag)
                element.set('name',name+tag);element.set('id',str(201+3*offset+index))
            controls.append(field)
        layout.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.advance(*self.prepare())
        stream=form+'.0'
        original=self.case.image[stream]
        nodes=native_form_reader.bundle(original)
        types=metadata_type_references.type_ids(nodes)
        before=native_form_reader.bound_chains(nodes,types)
        self.assertGreaterEqual(sum(any(previous in part for part in chain) for chain in before),3)
        self.assertFalse(any(unused in part for chain in before for part in chain))
        source=Path(self.case.basis['baseline_directory'])
        frozen={path:(source/path).read_bytes() for path,row in self.case.coverage['files'].items()
                if row['owner_ids']==[form]}
        for path in frozen:
            (self.case.working/path).unlink(missing_ok=True)
        replacement=str(uuid.uuid4())
        raw=document.read_bytes()
        self.assertIn(previous.encode(),raw)
        document.write_bytes(raw.replace(previous.encode(),replacement.encode()))
        path=layout.relative_to(self.case.working).as_posix()
        proof={stream:dict(owner_id=form,path=path,main_attribute='PlatformValue',references={previous:replacement})}
        selection=self.fixture.compile(True)
        self.assertEqual(selection['form_path_retargets'],proof)
        self.assertIn(form,selection['external_snapshot_ids'])
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(compiled['form_path_retargets'],proof)
        self.assertEqual(set(dto['changed_ids']),{owner,form})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        after=native_form_reader.bound_chains(native_form_reader.bundle(sent[form][2][stream]),types)
        self.assertEqual(after,{tuple(part.replace(previous,replacement) for part in chain) for chain in before})
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertIn(path+' [native references]',diff)
        self.assertIn('-'+previous,diff)
        self.assertIn('+'+replacement,diff)
        self.assertFalse(layout.exists())
        review_file=Path(compiled['review_file'])
        saved=review_file.read_bytes()
        review=json.loads(saved)
        review.pop('form_path_retargets')
        partial_baseline.json_file(review_file,review)
        try:
            request=dict(self.request(compiled),review_sha256=repository_cache.digest(review_file.read_bytes()))
            with self.assertRaisesRegex(ValueError,'Stored lifecycle review differs'):
                partial_preparation.prepare(request)
        finally:
            review_file.write_bytes(saved)
        self.advance(dto,compiled)
        source=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(source/name).read_bytes() for name in frozen},frozen)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

        for path in frozen:
            (self.case.working/path).unlink(missing_ok=True)
        raw=document.read_bytes()
        document_xml=ET.fromstring(raw)
        q=configuration_export.Q
        section=next(node for node in document_xml.iter(q+'TabularSection')
                     if any(field.get('uuid')==replacement for field in node.iter(q+'Attribute')))
        xr='{'+xml_namespaces.READABLE+'}'
        replacements={value:str(uuid.uuid4()) for node in section.iter()
                      for value in (node.get('uuid'),node.text if node.tag in (xr+'TypeId',xr+'ValueId') else None) if value}
        for old,new in replacements.items():
            raw=raw.replace(old.encode(),new.encode())
        document.write_bytes(raw)
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['changed_ids']),{owner,form})
        self.assertEqual(compiled['form_path_retargets'][stream]['references'],
                         {uid:replacements[uid] for uid in (section.get('uuid'),replacement)})
        expected={tuple(re.sub(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}',
                              lambda match:replacements.get(match[0],match[0]),part) for part in chain) for chain in after}
        final=native_form_reader.bound_chains(native_form_reader.bundle(sent[form][2][stream]),types)
        self.assertEqual(final,expected)
        self.advance(dto,compiled)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_frozen_form_rebinds_column_used_only_by_use_always(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import metadata_type_references

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,layout,_,previous,_=document_tabular_name_swap(document,self.add_owned_form)
        raw=layout.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        q=native_form_reader.Q
        fields=tree.findall('.//'+q+'DataPath')
        table=fields[0].text.rpartition('.')[0]
        main=next(entry for entry in tree.findall(q+'Attributes/'+q+'Attribute')
                  if entry.findtext(q+'MainAttribute')=='true')
        required=ET.SubElement(main,q+'UseAlways')
        ET.SubElement(required,q+'Field').text=table+'.SecondSwapValue'
        self.assertTrue(all('SecondSwapValue' not in node.text for node in fields))
        layout.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.advance(*self.prepare())
        stream=form+'.0'
        original=native_form_reader.bundle(self.case.image[stream])
        types=metadata_type_references.type_ids(original)
        before=native_form_reader.bound_chains(original,types)
        self.assertEqual(sum(any(previous in part for part in chain) for chain in before),1)
        for path,row in self.case.coverage['files'].items():
            if row['owner_ids']==[form]:
                (self.case.working/path).unlink(missing_ok=True)
        replacement=str(uuid.uuid4())
        document.write_bytes(document.read_bytes().replace(previous.encode(),replacement.encode()))
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['changed_ids']),{owner,form})
        self.assertEqual(compiled['form_path_retargets'][stream]['references'],{previous:replacement})
        after=native_form_reader.bound_chains(native_form_reader.bundle(sent[form][2][stream]),types)
        self.assertEqual(after,{tuple(part.replace(previous,replacement) for part in chain) for chain in before})
        self.advance(dto,compiled)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_frozen_form_rebinds_table_used_only_by_additional_columns(self):
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import partial_form_files

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,layout,binding=document_tabular_form(document,self.add_owned_form)
        table_path=binding.rpartition('.')[0]
        xml=layout.read_text(encoding='utf-8-sig')
        start=xml.index('<ChildItems>')
        end=xml.index('</ChildItems>',start)+len('</ChildItems>')
        xml=xml[:start]+xml[end:]
        columns=('<Columns><AdditionalColumns table="'+table_path+'"><Column name="LocalExtra" id="7">'
                 '<Type><v8:Type>xs:boolean</v8:Type></Type></Column></AdditionalColumns></Columns>')
        self.assertNotIn('<DataPath>',xml)
        layout.write_text(xml.replace('</Attribute>',columns+'</Attribute>',1),encoding='utf-8')
        self.advance(*self.prepare())
        stream=form+'.0'
        raw=document.read_bytes()
        q=configuration_export.Q
        table=next(element for element in ET.fromstring(raw).iter(q+'TabularSection')
                   if element.findtext(q+'Properties/'+q+'Name')==table_path.rsplit('.',1)[-1])
        previous=table.get('uuid')
        attributes={'PlatformValue':'1'}
        original_chains=partial_form_files.attribute_chains(native_form_reader.bundle(self.case.image[stream]),attributes)
        self.assertTrue(any(previous in part for chain in original_chains['PlatformValue'] for part in chain))
        frozen=Path(self.case.basis['baseline_directory'])
        originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if row['owner_ids']==[form]}
        for path in originals:
            (self.case.working/path).unlink(missing_ok=True)
        xr='{'+xml_namespaces.READABLE+'}'
        replacements={value:str(uuid.uuid4()) for node in table.iter()
                      for value in (node.get('uuid'),node.text if node.tag in (xr+'TypeId',xr+'ValueId') else None) if value}
        for old,new in replacements.items():
            raw=raw.replace(old.encode(),new.encode())
        document.write_bytes(raw)
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['changed_ids']),{owner,form})
        self.assertEqual(compiled['form_path_retargets'][stream]['references'],{previous:replacements[previous]})
        after=partial_form_files.attribute_chains(native_form_reader.bundle(sent[form][2][stream]),attributes)
        expected={tuple(part.replace(previous,replacements[previous]) for part in chain)
                  for chain in original_chains['PlatformValue']}
        self.assertEqual(after,{'PlatformValue':expected})
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(layout.exists() or self.fixture.compile(True)['has_changes'])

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
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
                                          baseline_id=self.case.basis['baseline_id'],object_ids=[form]))
        (self.case.working/relative).write_text(original,encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(dto['changed_ids'],[form])
        self.assertTrue({root,attribute}<=set(dto['review']['dependency_ids']))
        self.assertEqual(native.metadata_relations(self.verify_packet(dto,compiled)[form][0][0][14]),{owner:1,attribute:1})

    def test_frozen_form_rebinds_a_same_named_common_attribute_replacement(self):
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader

        self.case.ids['Document']=next(oid for oid,row in self.case.coverage['objects'].items()
                                       if row['definition'] and row['definition']['kind']=='Document')
        document=self.case.materialize('Document')
        owner,form,attribute,layout,declaration=common_attribute_form(self.case.working,document,self.add_owned_form)
        self.advance(*self.prepare())
        stream=form+'.0'
        original=native_form_reader.bundle(self.case.image[stream])
        types=metadata_type_references.type_ids(original)
        before=native_form_reader.bound_chains(original,types)
        self.assertTrue(any(attribute in part for chain in before for part in chain))
        frozen=Path(self.case.basis['baseline_directory'])
        originals={name:(frozen/name).read_bytes() for name,row in self.case.coverage['files'].items()
                   if row['owner_ids']==[form]}
        for name in originals:
            (self.case.working/name).unlink(missing_ok=True)

        replacement=str(uuid.uuid4())
        declaration.write_bytes(declaration.read_bytes().replace(attribute.encode(),replacement.encode()))
        dto,compiled=self.prepare()
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[attribute])
        self.assertIn(form,dto['changed_ids'])
        self.assertEqual(native.metadata_relations(sent[form][0][0][14]),{owner:1,replacement:1})
        self.assertEqual(compiled['form_path_retargets'][stream]['references'],{attribute:replacement})
        after=native_form_reader.bound_chains(native_form_reader.bundle(sent[form][2][stream]),types)
        self.assertEqual(after,{tuple(part.replace(attribute,replacement) for part in chain) for chain in before})
        self.assertFalse(layout.exists())
        self.advance(dto,compiled)
        frozen=Path(self.case.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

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
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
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
        old,_=cf_records.record_fingerprints(source)
        new,service=cf_records.record_fingerprints(compiled['compiled_cf'])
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
        old,old_service=cf_records.record_fingerprints(source)
        new,service=cf_records.record_fingerprints(compiled['compiled_cf'])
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
        from crs_tools.build import partial_structure_preparation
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

    def prepare_addressed(self,owner,paths,native_only,*,preloaded=False,**options):
        from crs_tools.build import object_commit
        from crs_tools.exports import object_xml_changes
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
                     sources=sources,executable=self.case.compiler,directory=str(working),**options)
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
        if native_only:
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
                    old,service=cf_records.record_fingerprints(source)
                    before=repository_cache.versions(service['versions'])
                    latest,service=cf_records.record_fingerprints(compiled['compiled_cf'])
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
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata import metadata_type_sets
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.metadata.forms import native_form_reader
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
        from crs_tools.changes import root_registration_edits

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

    def test_opaque_root_logo_uses_only_the_working_picture_in_both_paths(self):
        from test_object_resources import ObjectResourceTests

        root=self.case.ids['Configuration']
        self.initialize_opaque_root('opaque-root-sparse-logo',{root})
        primary=self.case.working/'Ext/Logo.xml'
        picture=primary.with_suffix('')/'Picture.png'
        picture.parent.mkdir(parents=True)
        source=(b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
                b'version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent>'
                b'</Picture></ExtPicture>')
        primary.write_bytes(source)
        picture.write_bytes(ObjectResourceTests.png((200,0,0)))
        with self.hide_from_export({root}):
            dto,compiled=self.prepare()
            key,=compiled['added_records']
            self.advance(dto,compiled)
            primary.unlink()
            root_body=self.case.image[root]
            path=picture.relative_to(self.case.working).as_posix()
            for stored,color in ((False,(0,200,0)),(True,(0,0,200))):
                with self.subTest(stored=stored):
                    payload=ObjectResourceTests.png(color)
                    picture.write_bytes(payload)
                    if stored:
                        form=self.add_owned_form(self.case.materialize('Catalog'),'FormAlongsideRootLogo')
                    plan=self.fixture.compile(True)
                    self.assertIn(root,plan['external_snapshot_ids'])
                    if stored:
                        self.assertEqual(plan['opaque_root_streams'],[key])
                    dto,compiled=self.prepare()
                    self.assertEqual(dto['new_ids'],[form] if stored else [])
                    self.assertNotIn(root,compiled['changed_records'])
                    self.assertIn(key,compiled['changed_records'])
                    sent=self.verify_packet(dto,compiled)
                    self.assertEqual(sent[root][1],root_body)
                    self.assertEqual(set(sent[root][2]),{key})
                    self.advance(dto,compiled)
                    frozen=Path(self.case.basis['baseline_directory'])
                    self.assertEqual((frozen/path).read_bytes(),payload)
                    self.assertFalse(primary.exists() or self.fixture.compile(True)['has_changes'])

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
        from crs_tools.changes import partial_resource_files

        root=self.case.ids['Configuration']
        page='Ext/HomePageWorkArea.xml';interface='Ext/MainSectionCommandInterface.xml'
        self.initialize_opaque_root('opaque-resource-lifecycle',{root})
        frozen=Path(self.case.basis['baseline_directory']);page_xml=(frozen/page).read_bytes()
        key=next(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[page])
        version=self.case.coverage['entries'][key]['version'];source=self.case.image.copy()
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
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

    def test_home_page_edit_and_structural_packet_with_no_form_declarations(self):
        self.assert_home_page_uses_native_form_context(opaque_root=False)

    def test_home_page_edit_without_root_or_form_declarations(self):
        self.assert_home_page_uses_native_form_context(opaque_root=True)

    def assert_home_page_uses_native_form_context(self,*,opaque_root):
        from crs_tools.metadata.native_resource_references import home_page_forms
        from crs_tools.changes.partial_home_page import PATH

        root=self.case.ids['Configuration'];form=self.case.ids['CommonForm']
        original_name=self.case.coverage['objects'][form]['definition']['name']
        alternative_name='NativePageAlternative'
        alternative,_=self.fixture.clone('CommonForm',alternative_name)
        self.advance(*self.prepare())
        records={key:self.case.image[key] for oid in (form,alternative) for key in (oid,oid+'.0')}
        omitted={form,alternative}|({root} if opaque_root else set())
        with self.hide_from_export(omitted):
            if opaque_root:self.initialize_opaque_root('native-page-opaque-root',omitted)
            else:self.initialize_sparse_copy()
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in omitted))
            key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[PATH])
            page=self.case.working/PATH
            page.parent.mkdir(parents=True,exist_ok=True)
            frozen=Path(self.case.basis['baseline_directory'])/PATH
            original=frozen.read_bytes()
            page.write_bytes(original.replace(original_name.encode(),b'MissingNativePageForm'))
            with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference.*MissingNativePageForm'):
                self.fixture.compile()

            resized=original.replace(b'<Height>10</Height>',b'<Height>17</Height>')
            self.assertNotEqual(resized,original)
            page.write_bytes(resized)
            if not opaque_root:self.assertIn(form,self.fixture.compile(plan=True)['snapshot_ids'])
            compiled=self.fixture.compile();request=self.request(compiled)
            stale=copy.deepcopy(metadata_context.context_objects(request['context']))
            stale[form][0][9]=native.atom('UnrelatedFormName',True)
            form_streams={native.val(atom):self.case.image[native.val(atom)] for atom in stale[form][0][11][1::2]}
            stale_snapshot=snapshot(form,stale[form],self.case.image[form],form_streams)
            with self.assertRaisesRegex(ValueError,'Native HomePage CommonForm differs from current repository context'):
                partial_preparation.prepare(dict(request,context=context(stale),snapshots={**request['snapshots'],form:stale_snapshot}))
            dto=partial_preparation.prepare(request);sent=self.verify_packet(dto,compiled)
            self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(home_page_forms(sent[root][2][key]),{form})
            self.assertEqual(sent[root][1],self.case.image[root])
            self.assertNotIn('CommonForms/'+original_name+'.xml',compiled['submitted_files'])
            self.advance(dto,compiled)
            self.assertTrue(xml_compare.file_equal(PATH,resized,(Path(self.case.basis['baseline_directory'])/PATH).read_bytes()))

            page.write_bytes(resized.replace(original_name.encode(),alternative_name.encode()))
            if not opaque_root:created,_=self.fixture.clone('Constant','AlongsideNativePage')
            dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
            self.assertEqual(dto['new_ids'],[] if opaque_root else [created])
            self.assertEqual(home_page_forms(sent[root][2][key]),{alternative})
            graph=native.metadata_relations(sent[root][0][0][14])
            self.assertEqual({oid:graph[oid] for oid in (form,alternative)},{form:1,alternative:1})
            self.assertFalse(records.keys()&(set(compiled['changed_records'])|set(compiled.get('added_records',()))))
            self.advance(dto,compiled)
            self.assertEqual({key:self.case.image[key] for key in records},records)

    def test_form_and_the_home_page_referencing_it_can_be_removed_together(self):
        from crs_tools.metadata.native_resource_references import home_page
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN

        root=self.case.ids['Configuration'];form=self.case.ids['CommonForm']
        path=self.fixture.root;name=self.case.coverage['objects'][form]['definition']['name']
        page='Ext/HomePageWorkArea.xml'
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[page])
        before=self.case.image.copy()
        self.assertIn(form,home_page(before[key]))
        original=path.read_text(encoding='utf-8-sig')
        registration='<CommonForm>'+name+'</CommonForm>'
        self.assertIn(registration,original)
        path.write_text(original.replace(registration,'',1),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'HomePageWorkArea'):
            self.fixture.compile()
        partial_baseline.json_file(self.case.working/ROOT_RESOURCE_PLAN,
            dict(schema=1,remove={page:self.case.coverage['entries'][key]['version']}))
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        self.assertEqual(dto['removed_ids'],[form])
        self.assertEqual(set(compiled['removed_records']),{form,form+'.0',key})
        self.assertNotIn(key,{native.val(item) for item in sent[root][0][0][11][1::2]})
        self.advance(dto,compiled)
        self.assertFalse((self.case.working/page).exists())
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        self.assertEqual({name for name,raw in before.items() if self.case.image.get(name)!=raw},
                         {root,form,form+'.0',key,'versions'})

    def test_represented_root_removes_home_page_and_module_with_current_snapshots(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.standalone_exchange import PATH as standalone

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

    def test_sparse_workspace_retires_root_resource_and_object_module_in_one_receipt(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.serialization_context import external_versions

        work = self.case.working
        root, owner = (self.case.ids[kind] for kind in ('Configuration', 'Catalog'))
        owner_xml = self.case.materialize('Catalog')
        module = owner_xml.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Initial module for partial workspace removal\r\n')
        module_path = module.relative_to(work).as_posix()
        dto, compiled = self.prepare()
        self.advance(dto, compiled)

        coverage = self.case.coverage
        for name, row in coverage['files'].items():
            if row['owner_ids']==[owner] and name!=module_path:
                (work/name).unlink(missing_ok=True)
        self.assertFalse(owner_xml.exists())
        page = 'Ext/HomePageWorkArea.xml'
        home, = [name for name, row in coverage['entries'].items() if row['outputs']==[page]]
        stream = owner+'.0'
        remove = {page: coverage['entries'][home]['version'], module_path: coverage['entries'][stream]['version']}
        control = work/ROOT_RESOURCE_PLAN
        partial_baseline.json_file(control, dict(schema=1, remove=remove))

        initial = self.fixture.compile(True)
        self.assertEqual(set(initial['external_snapshot_ids']), {root, owner})
        self.assertEqual(set(initial['removed_records']), {home, stream})
        self.assertEqual(initial['module_removals'], {module_path: remove[module_path]})
        for path in remove:
            with self.subTest(path=path):
                partial_baseline.json_file(control, dict(schema=1, remove={**remove, path: str(uuid.UUID(int=301))}))
                with self.assertRaisesRegex(ValueError, 'version changed since removal'):
                    self.fixture.compile(True)
        partial_baseline.json_file(control, dict(schema=1, remove=remove))
        original_bsl = module.read_bytes()
        module.write_bytes(original_bsl+b'// competing replacement\r\n')
        with self.assertRaisesRegex(ValueError, 'competing local changes'):
            self.fixture.compile(True)
        module.write_bytes(original_bsl)

        definition = work/'Configuration.xml'
        before = definition.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(before)
        tree[0].find(configuration_export.Q+'Properties/'+configuration_export.Q+'Version').text = '9.3.2'
        definition.write_text(xml_namespaces.render(tree, before, scopes), encoding='utf-8')
        source = self.case.image.copy()
        objects = metadata_context.context_objects(self.case.data['context'])
        dto, compiled = self.prepare()
        sent = self.verify_packet(dto, compiled)
        self.assertEqual(dto['version_code'], '9.3.2')
        self.assertEqual(set(sent), {root, owner})
        self.assertEqual(sent[owner][1], source[owner])
        self.assertFalse(sent[owner][2] or sent[root][2])
        for oid, removed in ((root, home), (owner, stream)):
            versions = external_versions(objects[oid][0][11])
            self.assertEqual(external_versions(source_docs(sent[oid][0])[0][11]),
                             {key: ver for key, ver in versions.items() if key != removed})
        request = self.request(compiled)
        neighbors = {key: source[key] for key in external_versions(objects[owner][0][11]) if key != stream}
        request['snapshots'] = dict(request['snapshots'], **{owner: snapshot(owner, objects[owner], source[owner], neighbors)})
        with self.assertRaisesRegex(ValueError, 'matching current payloads'):
            partial_preparation.prepare(request)

        self.advance(dto, compiled)
        self.assertFalse(module.exists() or (work/page).exists() or owner_xml.exists())
        self.assertTrue(control.is_file())
        self.assertFalse(self.fixture.compile(True)['has_changes'])
        self.assertFalse({home, stream} & self.case.coverage['entries'].keys())
        self.assertEqual({key for key, raw in source.items() if self.case.image.get(key)!=raw}, {root, home, stream, 'versions'})

    def test_redundant_module_removal_retires_control_when_the_owner_is_deleted(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN

        owner, owner_xml = self.fixture.clone('Catalog', 'DisposableModuleOwner')
        module = owner_xml.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Module on a disposable owner\r\n')
        dto, compiled = self.prepare()
        self.advance(dto, compiled)
        stream = owner+'.0'
        path = module.relative_to(self.case.working).as_posix()
        control = self.case.working/ROOT_RESOURCE_PLAN
        partial_baseline.json_file(control, dict(schema=1, remove={
            path: self.case.coverage['entries'][stream]['version']}))
        declaration = self.case.working/'Configuration.xml'
        text = declaration.read_text(encoding='utf-8-sig')
        tag = '<Catalog>DisposableModuleOwner</Catalog>'
        self.assertIn(tag,text)
        declaration.write_text(text.replace(tag,''),encoding='utf-8')
        dto, compiled = self.prepare()
        self.assertEqual(dto['removed_ids'],[owner])
        self.assertIn(stream,compiled['removed_records'])
        self.assertNotIn(stream,compiled['resource_lifecycle']['removed_streams'])
        self.assertNotIn(owner,dto['changed_ids'])
        self.advance(dto,compiled)
        self.assertFalse(control.exists() or module.exists())
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_explicit_module_removal_retires_control_at_the_renamed_owner_path(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN

        before, after = 'ModuleOwnerBefore', 'ModuleOwnerAfter'
        owner, owner_xml = self.fixture.clone('Catalog', before)
        module = owner_xml.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Module before renaming the owner\r\n')
        dto, compiled = self.prepare()
        self.advance(dto, compiled)
        stream = owner+'.0'
        control = self.case.working/ROOT_RESOURCE_PLAN
        path = module.relative_to(self.case.working).as_posix()
        partial_baseline.json_file(control, dict(schema=1, remove={
            path: self.case.coverage['entries'][stream]['version']}))
        target_xml = owner_xml.with_name(after+'.xml')
        target_xml.write_text(owner_xml.read_text(encoding='utf-8-sig').replace(before,after),encoding='utf-8')
        owner_xml.unlink()
        root = self.case.working/'Configuration.xml'
        root.write_text(root.read_text(encoding='utf-8-sig').replace(
            '<Catalog>'+before+'</Catalog>','<Catalog>'+after+'</Catalog>'),encoding='utf-8')
        target_module = target_xml.with_suffix('')/'Ext/ObjectModule.bsl'
        target_module.parent.mkdir(parents=True, exist_ok=True)
        target_module.write_bytes(b'// Competing new BSL at the renamed path\r\n')
        with self.assertRaisesRegex(ValueError,'competing local changes'):
            self.fixture.compile(True)
        target_module.unlink()
        dto, compiled = self.prepare()
        self.assertIn(owner,dto['review']['relocated_ids'])
        self.assertIn(stream,compiled['removed_records'])
        self.advance(dto,compiled)
        self.assertFalse(control.exists() or module.exists() or target_module.exists())
        self.assertTrue(target_xml.is_file())
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_explicit_module_removal_reuses_native_owner_without_exported_xml(self):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from crs_tools.changes.serialization_context import external_versions

        root, owner = (self.case.ids[kind] for kind in ('Configuration', 'Catalog'))
        owner_xml = self.case.materialize('Catalog')
        module = owner_xml.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Initial module on a native-only owner\r\n')
        path = module.relative_to(self.case.working).as_posix()
        dto, compiled = self.prepare()
        self.advance(dto, compiled)
        stream = owner+'.0'
        hidden = {root, owner, stream}
        self.initialize_opaque_root('explicit-opaque-module', hidden)
        self.assertIsNone(self.case.coverage['objects'][owner]['definition'])
        self.assertEqual(self.case.coverage['entries'][stream]['outputs'], [])
        version = self.case.coverage['entries'][stream]['version']
        control = self.case.working/ROOT_RESOURCE_PLAN
        partial_baseline.json_file(control, dict(schema=1, remove={path: version}))
        before = self.case.image.copy()
        objects = metadata_context.context_objects(self.case.data['context'])
        with self.hide_from_export(hidden):
            dto, compiled = self.prepare()
            sent = self.verify_packet(dto, compiled)
            self.assertEqual(set(sent), {owner})
            self.assertEqual(sent[owner][1], before[owner])
            self.assertNotIn(stream, external_versions(source_docs(sent[owner][0])[0][11]))
            self.assertEqual(set(external_versions(objects[owner][0][11]))-{stream},
                             external_versions(source_docs(sent[owner][0])[0][11]).keys())
            self.advance(dto, compiled)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_opaque_standalone_creates_without_a_sibling_module_and_updates(self):
        from crs_tools.metadata import native_resource_references as refs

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

            from crs_tools.metadata import metadata_identifiers
            from crs_tools.changes import standalone_exchange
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

            from crs_tools.changes import root_registration_edits as registrations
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
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import partial_resource_files
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.metadata.native_resource_references import standalone_layout

        root=self.case.ids['Configuration']
        state,_=self.case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
            cache_directory=str(self.case.cache.directory),generation=state['generation'],
            working_directory=str(self.case.work/'represented-standalone')))
        self.case.basis=basis;self.case.working=work=Path(basis['working_directory'])
        self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis,all_files=True)
        self.assertIsNotNone(self.case.coverage['objects'][root]['definition'])
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=basis['baseline_id'],object_ids=[root]))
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
        from crs_tools.changes.standalone_exchange import PATH as standalone

        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[standalone])
        with self.hide_from_export({key}):self.initialize_sparse_copy()
        self.assertNotIn(standalone,self.case.coverage['files'])
        oid=self.case.ids['Catalog'];name=self.case.coverage['objects'][oid]['definition']['name'];path=self.fixture.root
        path.write_text(path.read_text(encoding='utf-8-sig').replace('<Catalog>'+name+'</Catalog>',''),encoding='utf-8')
        exchange=next(oid for oid,row in self.case.coverage['objects'].items() if row['definition'] and row['definition']['kind']=='ExchangePlan')
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],object_ids=[exchange]))
        declaration=self.case.coverage['objects'][exchange]['definition']['path'];content=self.case.working/(declaration[:-4]+'/Ext/Content.xml')
        content.write_text(re.sub(r'<Item>\s*<Metadata>Catalog\.'+re.escape(name)+r'</Metadata>.*?</Item>','',content.read_text(encoding='utf-8-sig'),flags=re.S),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'native content references deleted'):self.prepare()

    def test_deletion_retains_unchanged_standalone_with_missing_member_declaration(self):
        self.assert_deletion_retains_unchanged_standalone(with_decoder=False)

    def test_deletion_retains_unchanged_standalone_with_native_decoder(self):
        self.assert_deletion_retains_unchanged_standalone(with_decoder=True)

    def assert_deletion_retains_unchanged_standalone(self,*,with_decoder):
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.metadata.native_resource_references import standalone_content

        referenced=self.case.ids['Catalog']
        catalog_name=self.case.coverage['objects'][referenced]['definition']['name']
        removed,_=self.fixture.clone('Catalog','UnrelatedStandaloneCatalog')
        if with_decoder:
            module=self.case.working/'Ext/ManagedApplicationModule.bsl'
            module.parent.mkdir(parents=True,exist_ok=True)
            module.write_bytes(b'Procedure DecodeFixture()\nEndProcedure\n')
        self.advance(*self.prepare())
        key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[exchange.PATH])
        raw=self.case.image[key]
        version=self.case.coverage['entries'][key]['version']
        links=standalone_content(raw)
        self.assertIn(referenced,links);self.assertNotIn(removed,links)

        with self.hide_from_export({referenced}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][referenced]['definition'])
            root=self.fixture.root
            previous=root.read_bytes()
            original_config=previous.replace(('<Catalog>'+catalog_name+'</Catalog>').encode(),b'')
            self.assertNotEqual(original_config,previous)
            root.write_bytes(original_config)
            plan=self.fixture.compile(plan=True)
            self.assertNotIn('retained_reference_ids',plan.get('standalone_exchange',{}))
            with self.assertRaisesRegex(ValueError,'Unresolved compilation-context reference|references deleted metadata'):
                self.prepare()

            root.write_bytes(previous.replace(b'<Catalog>UnrelatedStandaloneCatalog</Catalog>',b''))
            frozen=Path(self.case.basis['baseline_directory'])/exchange.PATH
            xml=frozen.read_bytes()
            dto,compiled=self.prepare()
            self.assertEqual(dto['removed_ids'],[removed])
            proof=compiled['standalone_exchange']
            self.assertEqual(proof['retained_reference_ids'],sorted(links))
            self.assertEqual(proof['retained_version'],version)
            self.assertEqual(proof.get('without_export',False),not with_decoder)
            self.assertNotIn(key,compiled['changed_records'])
            sent=self.verify_packet(dto,compiled)
            self.assertNotIn(key,sent[self.case.ids['Configuration']][2])
            self.advance(dto,compiled)
            self.assertNotIn(removed,self.case.coverage['objects'])
            self.assertEqual(self.case.image[key],raw)
            self.assertEqual(self.case.coverage['entries'][key]['version'],version)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/exchange.PATH).read_bytes(),xml)

    def test_deletion_preserves_root_resources_when_declarations_and_outputs_are_omitted(self):
        from crs_tools.metadata import metadata_structure

        removed,_=self.fixture.clone('Catalog','UnrelatedRootResourceCatalog')
        form=self.case.ids['CommonForm']
        root_id=self.case.ids['Configuration']
        subsystem=str(uuid.uuid4());name='RootResourceSubsystem'
        q=configuration_export.Q
        definition=self.case.working/('Subsystems/'+name+'.xml')
        definition.parent.mkdir()
        definition.write_bytes((f'<MetaDataObject xmlns="{q[1:-1]}" version="2.21"><Subsystem uuid="{subsystem}">'
            f'<Properties><Name>{name}</Name><Synonym/><Comment/><IncludeHelpInContents>false</IncludeHelpInContents>'
            '<IncludeInCommandInterface>true</IncludeInCommandInterface><UseOneCommand>false</UseOneCommand>'
            '<Explanation/><Picture/><Content/></Properties></Subsystem></MetaDataObject>').encode())
        root=self.fixture.root
        text=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        children=tree[0].find(q+'ChildObjects')
        ET.SubElement(children,q+'Subsystem').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        page='Ext/HomePageWorkArea.xml';interface='Ext/MainSectionCommandInterface.xml'
        (self.case.working/interface).write_bytes((
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
            '<SubsystemsOrder><Subsystem>Subsystem.'+name+'</Subsystem></SubsystemsOrder></CommandInterface>').encode())
        self.advance(*self.prepare())

        with self.hide_from_export({form,subsystem}):
            self.initialize_sparse_copy()
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in (form,subsystem)))
            assets={row['outputs'][0]:key for key,row in self.case.coverage['entries'].items()
                    if row['outputs'] in ([page],[interface])}
            self.assertEqual(set(assets),{page,interface})
            paths=Path(self.case.basis['baseline_directory'])
            originals={path:(paths/path).read_bytes() for path in assets}
            streams={key:self.case.image[key] for key in assets.values()}
            versions={key:self.case.coverage['entries'][key]['version'] for key in streams}
            root=self.fixture.root
            root.write_bytes(root.read_bytes().replace(b'<Catalog>UnrelatedRootResourceCatalog</Catalog>',b''))

            with self.hide_from_export(set(streams)):
                dto,compiled=self.prepare()
                self.assertEqual(dto['removed_ids'],[removed])
                proofs=compiled['retained_root_resources']
                self.assertEqual(proofs[assets[page]]['references'],[form])
                self.assertEqual(proofs[assets[interface]]['references'],[subsystem])
                self.assertEqual({key:row['version'] for key,row in proofs.items()},versions)
                self.assertTrue(set(streams).isdisjoint(compiled['changed_records']))
                sent=self.verify_packet(dto,compiled)
                self.assertTrue(set(streams).isdisjoint(sent[root_id][2]))
                self.advance(dto,compiled)
            paths=Path(self.case.basis['baseline_directory'])
            self.assertEqual({path:(paths/path).read_bytes() for path in assets},originals)
            self.assertEqual({key:self.case.image[key] for key in streams},streams)
            self.assertEqual({key:self.case.coverage['entries'][key]['version'] for key in streams},versions)

    def test_edit_root_interface_with_inline_commands_of_unexported_owner(self):
        from crs_tools.metadata import native_resource_references

        owner=self.case.ids['Catalog'];q=configuration_export.Q
        catalog=ET.fromstring(self.case.materialize('Catalog').read_bytes())[0]
        owner_name=catalog.findtext(q+'Properties/'+q+'Name')
        commands={node.findtext(q+'Properties/'+q+'Name'):node.get('uuid')
                  for node in catalog.findall(q+'ChildObjects/'+q+'Command')}
        first='CRSAPI_EmbeddedCommand';second='CRSAPI_NeighborCommand'
        path='Ext/MainSectionCommandInterface.xml'
        interface=(
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
            f'<CommandsVisibility><Command name="Catalog.{owner_name}.Command.{first}">'
            '<Visibility><xr:Common>true</xr:Common></Visibility></Command></CommandsVisibility></CommandInterface>').encode()
        (self.case.working/path).write_bytes(interface)
        self.advance(*self.prepare())
        with self.hide_from_export({owner}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][owner]['definition'])
            key,=(key for key,row in self.case.coverage['entries'].items() if row['outputs']==[path])
            target=self.case.working/path
            initial=target.read_bytes()
            visible=initial.replace(b'<xr:Common>true</xr:Common>',b'<xr:Common>false</xr:Common>',1)
            self.assertNotEqual(initial,visible)
            target.write_bytes(visible)
            plan=self.fixture.compile(plan=True)
            self.assertIn(dict(name=key,owner_id=self.case.ids['Configuration'],path=path,option='bootstrap-command-interface'),
                          plan['routed_records'])
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            for side in ('before','after'):
                proof,=compiled['command_interface_context'][key][side].values()
                self.assertEqual((proof['codes'],proof['reference_id']),([0],commands[first]))
            self.verify_packet(dto,compiled)
            self.assertNotIn(owner,packet_objects(dto))
            self.advance(dto,compiled)

            target=self.case.working/path
            updated=target.read_bytes()
            self.assertIn(b'<xr:Common>false</xr:Common>',updated)
            target.write_bytes(updated.replace(first.encode(),second.encode()))
            created,_=self.fixture.clone('Constant','RootCommandOverlayConstant')
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[created])
            proof,=compiled['command_interface_context'][key]['after'].values()
            self.assertEqual(proof['reference_id'],commands[second])
            image=cf_records.read_cf(Path(compiled['compiled_cf']))
            self.assertEqual(native_resource_references.command_interface_references(image[key])[1],{commands[second]})
            self.assertEqual(image[owner],self.case.image[owner])
            self.assertNotIn(owner,packet_objects(dto))
            self.verify_packet(dto,compiled)
            self.advance(dto,compiled)

            target=self.case.working/path
            target.write_bytes(target.read_bytes().replace(second.encode(),b'MissingInlineCommand'))
            with self.assertRaisesRegex(ValueError,'(?i)command|reference'):
                self.prepare()

    def test_add_root_interface_when_root_and_command_owner_xml_are_unavailable(self):
        from crs_tools.metadata import native_resource_references

        root=self.case.ids['Configuration'];owner=self.case.ids['Catalog'];q=configuration_export.Q
        catalog=ET.fromstring(self.case.materialize('Catalog').read_bytes())[0]
        owner_name=catalog.findtext(q+'Properties/'+q+'Name')
        command=catalog.find(q+'ChildObjects/'+q+'Command')
        name=command.findtext(q+'Properties/'+q+'Name');command_id=command.get('uuid')
        self.initialize_opaque_root('opaque-root-command-interface',{root,owner})
        self.assertIsNone(self.case.coverage['objects'][owner]['definition'])
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                         object_ids=[root]))
        path='Ext/CommandInterface.xml'
        selector=f'Catalog.{owner_name}.Command.{name}'
        (self.case.working/path).write_bytes((
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
            f'<CommandsVisibility><Command name="{selector}">'
            '<Visibility><xr:Common>true</xr:Common></Visibility></Command></CommandsVisibility>'
            f'<CommandsPlacement><Command name="{selector}"><CommandGroup>NavigationPanelOrdinary</CommandGroup>'
            '<Placement>Manual</Placement></Command></CommandsPlacement>'
            f'<CommandsOrder><Command name="{selector}"><CommandGroup>NavigationPanelOrdinary</CommandGroup>'
            '</Command></CommandsOrder></CommandInterface>').encode())
        with self.hide_from_export({root,owner}):
            dto,compiled=self.prepare()
            key,=compiled['added_records']
            self.assertEqual(compiled['command_interface_context'][key]['before'],{})
            proof,=compiled['command_interface_context'][key]['after'].values()
            self.assertEqual(proof['reference_id'],command_id)
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root})
            self.assertEqual(sent[root][1],self.case.image[root])
            self.assertEqual(set(sent[root][2]),{key})
            self.assertEqual(native_resource_references.command_interface_references(sent[root][2][key])[1],{command_id})
            self.assertIn(owner,native.metadata_relations(sent[root][0][0][14]))
            self.advance(dto,compiled)
            self.assertEqual(self.case.coverage['entries'][key]['outputs'],[path])

    def test_root_interface_resolves_standard_and_common_commands_from_native_owners(self):
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import partial_command_interfaces

        root=self.case.ids['Configuration'];catalog=self.case.ids['Catalog'];common=str(uuid.uuid4())
        form=self.case.ids['CommonForm']
        name=self.case.coverage['objects'][catalog]['definition']['name']
        form_name=self.case.coverage['objects'][form]['definition']['name']
        declaration=self.case.working/'CommonCommands/NativeCommonCommand.xml'
        declaration.parent.mkdir(exist_ok=True)
        declaration.write_text(
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" version="2.21">'
            f'<CommonCommand uuid="{common}"><Properties><Name>NativeCommonCommand</Name>'
            '<Synonym/><Comment/><Group>FormCommandBarImportant</Group><Representation>Auto</Representation>'
            '<ToolTip/><Picture/><Shortcut/><IncludeHelpInContents>false</IncludeHelpInContents>'
            '<CommandParameterType/><ParameterUseMode>Single</ParameterUseMode><ModifiesData>false</ModifiesData>'
            '<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior></Properties>'
            '</CommonCommand></MetaDataObject>',encoding='utf-8')
        config=self.fixture.root
        config.write_bytes(config.read_bytes().replace(b'</ChildObjects>',
            b'<CommonCommand>NativeCommonCommand</CommonCommand></ChildObjects>',1))
        self.advance(*self.prepare())

        with self.hide_from_export({catalog,common,form}):
            self.initialize_sparse_copy()
            for oid in (catalog,common,form):
                self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            path='Ext/MainSectionCommandInterface.xml'
            target=self.case.working/path
            prefix=f'Catalog.{name}.StandardCommand.'
            open_list=prefix+'OpenList';create=prefix+'Create';common_selector='CommonCommand.NativeCommonCommand'
            open_form=f'CommonForm.{form_name}.StandardCommand.Open'

            def put(*selectors):
                visibility=''.join(f'<Command name="{selector}"><Visibility><xr:Common>true</xr:Common></Visibility></Command>'
                                   for selector in selectors)
                target.write_text(
                    '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
                    '<CommandsVisibility>'+visibility+'</CommandsVisibility></CommandInterface>',encoding='utf-8')

            put(open_list,create,common_selector,open_form)
            dto,compiled=self.prepare();key,=compiled['added_records']
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root})
            self.assertEqual(native_resource_references.command_interface_selectors(sent[root][2][key])[1],
                             {(0,catalog),(1,catalog),(0,common),(100,form)})
            self.assertTrue({catalog,common,form}<=native.metadata_relations(sent[root][0][0][14]).keys())
            wrong=copy.deepcopy(compiled['command_interface_context'])
            wrong[key]['after'][create]['codes']=[2]
            _,source=self.case.cache.load_state()
            objects=metadata_context.context_objects(self.case.data['context'])
            with self.assertRaisesRegex(ValueError,'omitted its verified command selector'):
                partial_command_interfaces.verify_bindings(self.case.coverage,self.case.coverage,source,Path(compiled['compiled_cf']),
                    self.case.basis['platform'],wrong,objects,objects)
            self.advance(dto,compiled)

            put(create)
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(set(compiled['command_interface_context'][key]['before']),{open_list,create,common_selector,open_form})
            self.assertEqual(set(compiled['command_interface_context'][key]['after']),{create})
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(native_resource_references.command_interface_selectors(sent[root][2][key])[1],{(1,catalog)})
            relations=native.metadata_relations(sent[root][0][0][14])
            self.assertIn(catalog,relations)
            self.assertEqual(relations[common],1)
            self.advance(dto,compiled)
            put(prefix+'MissingCommand')
            with self.assertRaisesRegex(ValueError,'(?i)command|reference'):
                self.prepare()

    def test_root_interface_resolves_nested_subsystems_roles_and_groups_without_xml(self):
        from crs_tools.metadata import metadata_structure
        from crs_tools.metadata import native_resource_references
        from crs_tools.changes import partial_command_interfaces

        q=configuration_export.Q;root=self.case.ids['Configuration']
        parents=('NativeFirstSection','NativeSecondSection')
        children={name:str(uuid.uuid4()) for name in parents}
        role='NativeVisibilityRole';group='NativeNavigationGroup'
        role_id=str(uuid.uuid4());group_id=str(uuid.uuid4())
        hidden={*children.values(),role_id,group_id}
        submitted=self.case.working

        def declaration(kind,oid,name,path,properties='',nested=''):
            file=submitted/path;file.parent.mkdir(parents=True,exist_ok=True)
            file.write_text(
                f'<MetaDataObject xmlns="{q[1:-1]}" version="2.21"><{kind} uuid="{oid}"><Properties><Name>{name}</Name>'
                f'<Synonym/><Comment/>{properties}</Properties>{nested}</{kind}></MetaDataObject>',encoding='utf-8')

        config=self.fixture.root;text=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text);registered=tree[0].find(q+'ChildObjects')
        props=('<IncludeHelpInContents>false</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
               '<UseOneCommand>false</UseOneCommand><Explanation/><Picture/><Content/>')
        for parent in parents:
            oid=str(uuid.uuid4());hidden.add(oid)
            declaration('Subsystem',oid,parent,f'Subsystems/{parent}.xml',props,
                        '<ChildObjects><Subsystem>NestedSection</Subsystem></ChildObjects>')
            declaration('Subsystem',children[parent],'NestedSection',f'Subsystems/{parent}/Subsystems/NestedSection.xml',props)
            ET.SubElement(registered,q+'Subsystem').text=parent
        declaration('Role',role_id,role,f'Roles/{role}.xml')
        declaration('CommandGroup',group_id,group,f'CommandGroups/{group}.xml',
                    '<Representation>Auto</Representation><ToolTip/><Picture/><Category>NavigationPanel</Category>')
        ET.SubElement(registered,q+'Role').text=role
        ET.SubElement(registered,q+'CommandGroup').text=group
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registered[:]=sorted(registered,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.advance(*self.prepare())

        with self.hide_from_export(hidden):
            self.initialize_sparse_copy()
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in hidden))
            catalog_name=self.case.coverage['objects'][self.case.ids['Catalog']]['definition']['name']
            path='Ext/MainSectionCommandInterface.xml';target=self.case.working/path
            command=f'Catalog.{catalog_name}.StandardCommand.OpenList'
            group_selector='CommandGroup.'+group;role_selector='Role.'+role
            first,second=(f'Subsystem.{parent}.Subsystem.NestedSection' for parent in parents)

            def put(visible,ordered,flag):
                order_xml=''.join(f'<Subsystem>{selector}</Subsystem>' for selector in ordered)
                target.write_text(
                    '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
                    f'<CommandsVisibility><Command name="{command}"><Visibility><xr:Common>true</xr:Common>'
                    f'<xr:Value name="{role_selector}">false</xr:Value></Visibility></Command></CommandsVisibility>'
                    f'<CommandsPlacement><Command name="{command}"><CommandGroup>{group_selector}</CommandGroup>'
                    '<Placement>Manual</Placement></Command></CommandsPlacement>'
                    f'<SubsystemsVisibility><Subsystem name="{visible}"><Visibility><xr:Common>{flag}</xr:Common>'
                    f'<xr:Value name="{role_selector}">true</xr:Value></Visibility></Subsystem></SubsystemsVisibility>'
                    f'<SubsystemsOrder>{order_xml}</SubsystemsOrder><GroupsOrder><Group>{group_selector}</Group></GroupsOrder>'
                    '</CommandInterface>',encoding='utf-8')

            put(first,(first,second),'true')
            dto,compiled=self.prepare();key,=compiled['added_records']
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(set(sent),{root})
            links,_=native_resource_references.command_interface_slots(sent[root][2][key])
            self.assertEqual(links,{'Role':{role_id},'CommandGroup':{group_id},'Subsystem':set(children.values())})
            self.assertTrue(({role_id,group_id}|set(children.values()))<=native.metadata_relations(sent[root][0][0][14]).keys())
            expected={first:children[parents[0]],second:children[parents[1]],group_selector:group_id,role_selector:role_id}
            proofs=compiled['command_interface_context'][key]['after']
            self.assertEqual({name:row['reference_id'] for name,row in proofs.items()},expected)
            self.assertEqual(proofs[first]['path'],f'Subsystems/{parents[0]}/Subsystems/NestedSection.xml')
            wrong=copy.deepcopy(compiled['command_interface_context'])
            wrong[key]['after'][role_selector]['slot']='Subsystem'
            _,source=self.case.cache.load_state()
            objects=metadata_context.context_objects(self.case.data['context'])
            with self.assertRaisesRegex(ValueError,'omitted its verified Subsystem reference'):
                partial_command_interfaces.verify_bindings(self.case.coverage,self.case.coverage,source,Path(compiled['compiled_cf']),
                    self.case.basis['platform'],wrong,objects,objects)
            self.advance(dto,compiled)

            put(second,(second,first),'false')
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(set(self.verify_packet(dto,compiled)),{root})
            self.advance(dto,compiled)
            put('Subsystem.Missing.Subsystem.NestedSection',(first,second),'true')
            with self.assertRaisesRegex(ValueError,'(?i)subsystem|reference'):
                self.prepare()

    def test_owned_interfaces_compile_with_hidden_catalog_and_keep_subsystem_content(self):
        self.check_owned_interfaces_with_hidden_catalog()

    def test_subsystem_content_resolves_hidden_targets_and_keeps_interface_dependency(self):
        from crs_tools.metadata import metadata_structure
        from crs_tools.metadata import native_object_reader
        from crs_tools.changes import partial_subsystem_content

        q=configuration_export.Q;first=self.case.ids['Catalog']
        first_name=self.case.coverage['objects'][first]['definition']['name']
        second_name='NativeSubsystemContentCatalog'
        second,_=self.fixture.clone('Catalog',second_name)
        name='SubsystemContentNativeContext';oid=str(uuid.uuid4())
        definition_path=f'Subsystems/{name}.xml'
        interface_path=f'Subsystems/{name}/Ext/CommandInterface.xml'
        definition=self.case.working/definition_path
        definition.parent.mkdir(exist_ok=True)

        def item(catalog):
            return f'<xr:Item xsi:type="xr:MDObjectRef">Catalog.{catalog}</xr:Item>'

        definition.write_text(
            f'<MetaDataObject xmlns="{q[1:-1]}" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
            f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21"><Subsystem uuid="{oid}">'
            f'<Properties><Name>{name}</Name><Synonym/><Comment/><IncludeHelpInContents>false</IncludeHelpInContents>'
            '<IncludeInCommandInterface>true</IncludeInCommandInterface><UseOneCommand>false</UseOneCommand>'
            f'<Explanation/><Picture/><Content>{item(first_name)}</Content></Properties></Subsystem></MetaDataObject>',
            encoding='utf-8')
        config=self.fixture.root;text=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text);registered=tree[0].find(q+'ChildObjects')
        ET.SubElement(registered,q+'Subsystem').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registered[:]=sorted(registered,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        interface=self.case.working/interface_path;interface.parent.mkdir(parents=True)
        interface.write_text(
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
            f'<CommandsVisibility><Command name="Catalog.{first_name}.StandardCommand.OpenList">'
            '<Visibility><xr:Common>true</xr:Common></Visibility></Command></CommandsVisibility></CommandInterface>',encoding='utf-8')
        self.advance(*self.prepare())
        interface_key=oid+'.1';immutable_interface=self.case.image[interface_key]

        with self.hide_from_export({first,second}):
            self.initialize_sparse_copy()
            partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                             object_ids=[oid]))
            definition=self.case.working/definition_path
            previous=definition.read_bytes()
            edited=previous.replace(b'<Comment/>',b'<Comment>Prepared with native Content</Comment>')
            self.assertNotEqual(previous,edited)
            definition.write_bytes(edited)
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[oid])
            self.assertNotIn('command_interface_context',compiled)
            before,after=(compiled['subsystem_content_context'][oid][side] for side in ('before','after'))
            self.assertEqual(before,after)
            self.assertEqual(before['Catalog.'+first_name]['owner_id'],first)
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(native_object_reader.subsystem_content(sent[oid][1]),(first,))
            self.assertIn(first,native.metadata_relations(sent[oid][0][0][14]))
            self.advance(dto,compiled)

            edited=definition.read_bytes()
            start=edited.index(b'<Content>');end=edited.index(b'</Content>',start)+len(b'</Content>')
            definition.write_bytes(edited[:start]+f'<Content>{item(second_name)}{item(first_name)}</Content>'.encode()+edited[end:])
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[oid])
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(native_object_reader.subsystem_content(sent[oid][1]),(second,first))
            proof=copy.deepcopy(compiled['subsystem_content_context'][oid]['after'])
            proof['Catalog.'+second_name]['positions']=[1]
            with self.assertRaisesRegex(ValueError,'registered position'):
                partial_subsystem_content.verify_positions(sent[oid][1],proof)
            self.advance(dto,compiled)

            edited=definition.read_bytes()
            definition.write_bytes(edited.replace(item(first_name).encode(),b''))
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[oid])
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(native_object_reader.subsystem_content(sent[oid][1]),(second,))
            self.assertTrue({first,second}<=native.metadata_relations(sent[oid][0][0][14]).keys())
            self.assertEqual(cf_records.read_records(Path(compiled['compiled_cf']),{interface_key})[interface_key],immutable_interface)
            self.advance(dto,compiled)

            created,_=self.fixture.clone('Subsystem','SecondSubsystemWithNativeContent')
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[created])
            sent=self.verify_packet(dto,compiled)
            self.assertEqual(native_object_reader.subsystem_content(sent[created][1]),(second,))
            self.assertTrue({first,second}<=native.metadata_relations(sent[created][0][0][14]).keys())
            self.advance(dto,compiled)

            definition.write_bytes(definition.read_bytes().replace(second_name.encode(),b'MissingNativeCatalog'))
            with self.assertRaisesRegex(ValueError,'(?i)reference|catalog'):
                self.prepare()

    def test_owned_interfaces_compile_without_owner_declarations(self):
        self.check_owned_interfaces_with_hidden_catalog(hide_owners=True)

    def check_owned_interfaces_with_hidden_catalog(self,*,hide_owners=False):
        from crs_tools.metadata import metadata_structure
        from crs_tools.metadata import native_resource_references

        q=configuration_export.Q
        catalog=self.case.ids['Catalog']
        catalog_name=self.case.coverage['objects'][catalog]['definition']['name']
        subsystem,common=(str(uuid.uuid4()) for _ in range(2))
        subsystem_name='NativeInterfaceSubsystem';common_name='NativeInterfaceCommand'
        owner_files={subsystem:f'Subsystems/{subsystem_name}.xml',common:f'CommonCommands/{common_name}.xml'}
        parent=None
        if hide_owners:
            parent=str(uuid.uuid4());parent_name='NativeInterfaceParent'
            owner_files[subsystem]=f'Subsystems/{parent_name}/Subsystems/{subsystem_name}.xml'
        interface_files={oid:path[:-4]+'/Ext/CommandInterface.xml' for oid,path in owner_files.items()}
        key_by_owner={subsystem:subsystem+'.1',common:common+'.0'}
        payloads=(
            (subsystem,'Subsystem',subsystem_name,
             '<IncludeHelpInContents>false</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
             '<UseOneCommand>false</UseOneCommand><Explanation/><Picture/><Content>'
             f'<xr:Item xsi:type="xr:MDObjectRef">Catalog.{catalog_name}</xr:Item></Content>'),
            (common,'CommonCommand',common_name,
             '<Group>FormCommandBarImportant</Group><Representation>Auto</Representation>'
             '<ToolTip/><Picture/><Shortcut/><IncludeHelpInContents>false</IncludeHelpInContents>'
             '<CommandParameterType/><ParameterUseMode>Single</ParameterUseMode><ModifiesData>false</ModifiesData>'
             '<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior>'))
        config=self.fixture.root;text=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text);registered=tree[0].find(q+'ChildObjects')
        for oid,kind,name,properties in payloads:
            path=self.case.working/owner_files[oid];path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(
                f'<MetaDataObject xmlns="{q[1:-1]}" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
                f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21"><{kind} uuid="{oid}">'
                f'<Properties><Name>{name}</Name><Synonym/><Comment/>{properties}</Properties></{kind}></MetaDataObject>',
                encoding='utf-8')
            if not (parent and oid==subsystem):ET.SubElement(registered,q+kind).text=name
        if parent:
            (self.case.working/f'Subsystems/{parent_name}.xml').write_text(
                f'<MetaDataObject xmlns="{q[1:-1]}" version="2.21"><Subsystem uuid="{parent}">'
                f'<Properties><Name>{parent_name}</Name><Synonym/><Comment/>'
                '<IncludeHelpInContents>false</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>'
                '<UseOneCommand>false</UseOneCommand><Explanation/><Picture/><Content/></Properties>'
                f'<ChildObjects><Subsystem>{subsystem_name}</Subsystem></ChildObjects></Subsystem></MetaDataObject>',
                encoding='utf-8')
            ET.SubElement(registered,q+'Subsystem').text=parent_name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registered[:]=sorted(registered,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        self.advance(*self.prepare())
        original_bodies={oid:self.case.image[oid] for oid in owner_files}
        self.assertIn(catalog.encode(),original_bodies[subsystem])

        hidden={catalog}|(set(owner_files) if hide_owners else set())
        if parent:hidden.add(parent)
        with self.hide_from_export(hidden):
            self.initialize_sparse_copy()
            self.assertTrue(all(self.case.coverage['objects'][oid]['definition'] is None for oid in hidden))
            if not hide_owners:
                partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
                                                 object_ids=[subsystem,common]))
            else:
                target=self.case.working/interface_files[subsystem];target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(b'<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
                self.assertFalse(self.fixture.compile(plan=True)['has_changes'])
            for command,code in (('OpenList',0),('Create',1),(None,None)):
                for path in interface_files.values():
                    target=self.case.working/path;target.parent.mkdir(parents=True,exist_ok=True)
                    visibility=(
                        '<CommandsVisibility>'
                        f'<Command name="Catalog.{catalog_name}.StandardCommand.{command}">'
                        '<Visibility><xr:Common>true</xr:Common></Visibility></Command></CommandsVisibility>') if command else ''
                    target.write_text(
                        '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '
                        'xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
                        +visibility+'</CommandInterface>',encoding='utf-8')
                plan=self.fixture.compile(plan=True)
                self.assertEqual(set(plan['command_interface_context']),set(key_by_owner.values()))
                self.assertEqual(set(plan['object_ids']),set(owner_files))
                if hide_owners:
                    self.assertEqual(set(plan['external_snapshot_ids']),set(owner_files))
                    self.assertTrue(all(row['opaque'] for row in plan['command_interface_context'].values()))
                dto,compiled=self.prepare()
                records=compiled['added_records'] if command=='OpenList' else compiled['changed_records']
                self.assertEqual(set(records),set(key_by_owner.values()))
                sent=self.verify_packet(dto,compiled)
                self.assertEqual(set(sent),set(owner_files))
                for oid,key in key_by_owner.items():
                    docs,body,streams=sent[oid]
                    self.assertEqual(body,original_bodies[oid])
                    self.assertEqual(set(streams),{key})
                    selectors=native_resource_references.command_interface_selectors(streams[key])[1]
                    self.assertEqual(selectors,{(code,catalog)} if command else set())
                    self.assertEqual(catalog in native.metadata_relations(docs[0][14]),bool(command or oid==subsystem))
                self.advance(dto,compiled)

    def test_retained_root_interface_finds_inline_command_without_xml_owner(self):
        self.assert_retained_inline_command(with_module=True)

    def test_retained_root_interface_finds_inline_command_without_module(self):
        self.assert_retained_inline_command(with_module=False)

    def assert_retained_inline_command(self,*,with_module):
        from crs_tools.changes import partial_resource_files

        owner=self.case.ids['Catalog'];q=configuration_export.Q
        catalog=ET.fromstring(self.case.materialize('Catalog').read_bytes())[0]
        command=catalog.find(q+'ChildObjects/'+q+'Command')
        command_id=command.get('uuid')
        owner_name=catalog.findtext(q+'Properties/'+q+'Name')
        name=command.findtext(q+'Properties/'+q+'Name')
        removed,_=self.fixture.clone('Catalog','UnrelatedInlineCommandCatalog')
        path='Ext/MainSectionCommandInterface.xml'
        (self.case.working/path).write_bytes((
            '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
            f'<CommandsVisibility><Command name="Catalog.{owner_name}.Command.{name}">'
            '<Visibility><xr:Common>true</xr:Common></Visibility></Command></CommandsVisibility></CommandInterface>').encode())
        self.advance(*self.prepare())
        module=command_id+'.2'
        self.assertIn(module,self.case.image)
        if not with_module:
            objects=metadata_context.context_objects(self.case.data['context'])
            externals=objects[owner][0][11]
            retained=[atom for index in range(1,len(externals),2) if native.val(externals[index])!=module
                      for atom in externals[index:index+2]]
            objects[owner][0][11]=[native.atom(len(retained)//2),*retained]
            modified=context(objects);state,_=self.case.cache.load_state()
            state=dict(state,objects=repository_cache.inventory(modified)[1],repository_version=str(uuid.uuid4()))
            self.case.image.pop(module)
            self.case.image['versions']=repository_cache.service_versions(self.case.image,state['objects'])
            self.case.cache.publish(self.case.image,state)
            self.case.data.update(context=modified,repository_version=state['repository_version'])
            self.case.data['snapshots'][owner]=snapshot(owner,objects[owner],self.case.image[owner],
                {native.val(atom):self.case.image[native.val(atom)] for atom in retained[::2]})

        with self.hide_from_export({owner}):
            self.initialize_sparse_copy()
            data=self.case.coverage
            self.assertIsNone(data['objects'][owner]['definition'])
            self.assertEqual(module in data['entries'],with_module)
            key,=(key for key,row in data['entries'].items() if row['outputs']==[path])
            version=data['entries'][key]['version'];raw=self.case.image[key]
            original=(Path(self.case.basis['baseline_directory'])/path).read_bytes()
            root=self.fixture.root;full=root.read_bytes()
            root.write_bytes(full.replace(('<Catalog>'+owner_name+'</Catalog>').encode(),b''))
            plan=self.fixture.compile(plan=True)
            self.assertNotIn(key,plan.get('retained_root_resources',{}))
            root.write_bytes(full.replace(b'<Catalog>UnrelatedInlineCommandCatalog</Catalog>',b''))
            with self.hide_from_export({key}):
                dto,compiled=self.prepare()
                self.assertEqual(dto['removed_ids'],[removed])
                proof=compiled['retained_root_resources'][key]
                self.assertEqual(proof['inline_commands'],{command_id:dict(owner_id=owner,kind='Catalog',owner_name=owner_name,name=name)})
                altered=self.case.image[owner].replace(('"'+name+'"').encode(),b'"DifferentInlineCommand"',1)
                self.assertNotEqual(altered,self.case.image[owner])
                corrupt={owner:altered,key:raw}
                with self.assertRaisesRegex(ValueError,'inline command identity changed'):
                    partial_resource_files.verify_retained_root_resources({key:proof},
                        lambda keys:{selected:corrupt[selected] for selected in keys},{key:version},self.case.data['platform'])
                self.assertNotIn(key,compiled['changed_records'])
                self.advance(dto,compiled)
            self.assertEqual(self.case.coverage['entries'][key]['version'],version)
            self.assertEqual(self.case.image[key],raw)
            self.assertEqual((Path(self.case.basis['baseline_directory'])/path).read_bytes(),original)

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
        execute=Driver.execute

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
        return mock.patch.object(Driver,'execute',omit_entries)

    def initialize_sparse_copy(self,working_name='opaque-catalog'):
        state,_=self.case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',allow_partial=True,executable=self.case.compiler,
            cache_directory=str(self.case.cache.directory),generation=state['generation'],
            working_directory=str(self.case.work/working_name)))
        self.case.basis=basis;self.case.working=Path(basis['working_directory'])
        self.case.coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis)
        self.fixture.root=self.case.materialize('Configuration')

    def create_help_sources(self,*kinds):
        created={}
        for kind in kinds:
            declaration=self.case.materialize(kind)
            primary=declaration.with_suffix('')/'Ext/Help.xml'
            page=primary.with_suffix('')/'ru.html'
            page.parent.mkdir(parents=True)
            primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
            page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Verified source help</body></html>')
            attachment=page.parent/'_files/example.bin'
            attachment.parent.mkdir()
            attachment.write_bytes(b'\x00\xffunchanged help attachment')
            created[self.case.ids[kind]]=page.relative_to(self.case.working).as_posix()
        self.advance(*self.prepare())
        return created

    def test_existing_help_preserves_opaque_owner_bodies_and_routes(self):
        exchange=next(oid for oid,row in self.case.coverage['objects'].items()
                      if row['definition'] and row['definition']['kind']=='ExchangePlan')
        self.case.ids['ExchangePlan']=exchange
        pages=self.create_help_sources('CommonForm','Catalog','ExchangePlan')
        streams={oid+('.0' if oid==exchange else '.1') for oid in pages}
        with self.hide_from_export(pages):
            self.initialize_sparse_copy()
            old=self.case.image.copy()
            versions=repository_cache.versions(old['versions'])
            for oid,name in pages.items():
                self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
                frozen=Path(self.case.basis['baseline_directory'])/name
                page=self.case.working/name
                page.parent.mkdir(parents=True)
                page.write_bytes(frozen.read_bytes().replace(b'Verified source help',b'Edited standalone help'))
            help_directory=(self.case.working/pages[exchange]).parent
            primary=help_directory.with_suffix('.xml')
            primary.write_bytes((Path(self.case.basis['baseline_directory'])/primary.relative_to(self.case.working)).read_bytes())
            attachment=help_directory/'_files/replacement.bin'
            attachment.parent.mkdir()
            attachment.write_bytes(b'\x11\xffreplacement help attachment')
            plan=self.fixture.compile(plan=True)
            self.assertEqual(plan['snapshot_ids'],sorted(pages))
            self.assertEqual(plan['external_snapshot_ids'],sorted(pages))
            compiled=self.fixture.compile()
            request=self.request(compiled)
            request['snapshots']={oid:request['snapshots'][oid] for oid in plan['snapshot_ids']}
            dto=partial_preparation.prepare(request)
            self.assertEqual(set(compiled['changed_records']),streams)
            self.assertEqual({row['name'] for row in dto['externals'] if row['action']==1},streams)
            self.assertEqual(set(dto['changed_ids']),set(pages))
            image=cf_records.read_cf(Path(compiled['compiled_cf']))
            self.assertEqual({name for name in old if image[name]!=old[name]}-{'versions'},streams)
            new_versions=repository_cache.versions(image['versions'])
            self.assertEqual({name for name in versions if new_versions[name]!=versions[name]},streams)
            for oid,(_,body,contents) in packet_objects(dto).items():
                self.assertEqual(body,old[oid])
                self.assertEqual(set(contents),{key for key in streams if key.startswith(oid+'.')})
            self.advance(dto,compiled)
            attachment_path=attachment.relative_to(self.case.working).as_posix()
            self.assertIn(attachment_path,self.case.coverage['entries'][exchange+'.0']['outputs'])
            self.assertNotIn(attachment_path.replace('replacement.bin','example.bin'),self.case.coverage['files'])
            for oid,name in pages.items():
                self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
                self.assertEqual(self.case.coverage['files'][name]['owner_ids'],[oid])
                key=next(key for key in streams if key.startswith(oid+'.'))
                self.assertEqual(len(self.case.coverage['entries'][key]['outputs']),3)

    def test_opaque_help_combines_with_an_independent_declaration_change(self):
        pages=self.create_help_sources('CommonForm')
        oid,name=next(iter(pages.items()))
        with self.hide_from_export(pages):
            self.initialize_sparse_copy()
            page=self.case.working/name
            page.parent.mkdir(parents=True)
            frozen=Path(self.case.basis['baseline_directory'])/name
            page.write_bytes(frozen.read_bytes().replace(b'Verified source help',b'Edited standalone help'))
            catalog=self.case.materialize('Catalog')
            raw=catalog.read_bytes()
            revised=raw.replace(b'<Comment/>',b'<Comment>Independent edit</Comment>',1)
            self.assertNotEqual(raw,revised)
            catalog.write_bytes(revised)
            dto,compiled=self.prepare()
            self.assertEqual(set(compiled['changed_records']),{oid+'.1',self.case.ids['Catalog']})
            self.assertEqual(set(dto['changed_ids']),{oid,self.case.ids['Catalog']})

    def test_opaque_help_combines_with_stored_creation_and_deletion(self):
        pages=self.create_help_sources('CommonForm')
        oid,name=next(iter(pages.items()))
        stream=oid+'.1'
        root_id=self.case.ids['Configuration']
        with self.hide_from_export(pages):
            self.initialize_sparse_copy()
            page=self.case.working/name
            page.parent.mkdir(parents=True)
            frozen=Path(self.case.basis['baseline_directory'])/name
            page.write_bytes(frozen.read_bytes().replace(b'Verified source help',b'Edited standalone help'))
            new,catalog=self.fixture.clone('Catalog','NewSibling')
            plan=self.fixture.compile(plan=True)
            self.assertIn(oid,plan['snapshot_ids'])
            self.assertIn(oid,plan['external_snapshot_ids'])
            self.assertIn(dict(name=stream,owner_id=oid,path=name,option='bootstrap-opaque-help'),plan['routed_records'])
            compiled=self.fixture.compile()
            request=self.request(compiled)
            self.assertNotIn(name.split('/Ext/',1)[0]+'.xml',compiled['submitted_files'])
            docs=metadata_context.context_objects(self.case.data['context'])[oid]
            bad_snapshot=snapshot(oid,docs,self.case.image[oid],{})
            with self.assertRaisesRegex(ValueError,'matching current payload'):
                partial_preparation.prepare(dict(request,snapshots={**request['snapshots'],oid:bad_snapshot}))
            wrong_snapshot=snapshot(oid,docs,self.case.image[oid],{stream:b'other native help'})
            with self.assertRaisesRegex(ValueError,'matching current payload'):
                partial_preparation.prepare(dict(request,snapshots={**request['snapshots'],oid:wrong_snapshot}))
            original=self.case.image.copy()
            original_refs=native.metadata_relations(docs[0][14])
            dto=partial_preparation.prepare(request)
            self.assertEqual(dto['new_ids'],[new])
            self.assertEqual(set(compiled['changed_records']),{root_id,stream})
            previous,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(native.metadata_relations(previous[0][14]),original_refs)
            self.assertEqual(set(streams),{stream})
            built=cf_records.read_cf(Path(compiled['compiled_cf']))
            old_versions=repository_cache.versions(original['versions'])
            new_versions=repository_cache.versions(built['versions'])
            self.assertEqual({key for key,version in old_versions.items() if new_versions[key]!=version},{root_id,stream})
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            self.assertIn(new,self.case.coverage['objects'])

            catalog.unlink()
            root=self.fixture.root
            root.write_bytes(root.read_bytes().replace(b'<Catalog>NewSibling</Catalog>',b''))
            page.write_bytes(page.read_bytes().replace(b'Edited standalone help',b'Final standalone help'))
            primary=page.parent.with_suffix('.xml')
            primary.write_bytes((Path(self.case.basis['baseline_directory'])/primary.relative_to(self.case.working)).read_bytes())
            replacement=page.parent/'_files/replacement.bin'
            replacement.parent.mkdir()
            replacement.write_bytes(b'\x11\xffreplacement help attachment')
            dto,compiled=self.prepare()
            self.assertEqual(dto['removed_ids'],[new])
            self.assertEqual(set(compiled['changed_records']),{root_id,stream})
            self.assertEqual(set(packet_objects(dto)[oid][2]),{stream})
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            self.assertNotIn(new,self.case.coverage['objects'])
            name=replacement.relative_to(self.case.working).as_posix()
            self.assertIn(name,self.case.coverage['entries'][stream]['outputs'])
            self.assertNotIn(name.replace('replacement.bin','example.bin'),self.case.coverage['files'])

    def test_opaque_help_combines_with_native_root_registration(self):
        from crs_tools.changes import root_registration_edits

        pages=self.create_help_sources('CommonForm')
        oid,name=next(iter(pages.items()))
        root=self.case.ids['Configuration']
        with self.hide_from_export({oid,root}):
            self.initialize_opaque_root('opaque-root-and-help-owner',{oid,root})
            page=self.case.working/name
            page.parent.mkdir(parents=True)
            frozen=Path(self.case.basis['baseline_directory'])/name
            page.write_bytes(frozen.read_bytes().replace(b'Verified source help',b'Edited standalone help'))
            new,_=self.fixture.clone('Catalog','NewSibling',register=False)
            _,source=self.case.cache.load_state()
            registrations=root_registration_edits.template(self.case.coverage,source,self.case.data['platform'])
            catalogs=registrations['collections']['Catalog']
            catalogs['after'].append(new)
            partial_baseline.json_file(self.case.working/root_registration_edits.PLAN_FILE,
                dict(schema=1,collections=dict(Catalog=catalogs)))
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[new])
            self.assertEqual(set(compiled['changed_records']),{root,oid+'.1'})
            self.assertEqual(set(packet_objects(dto)[oid][2]),{oid+'.1'})
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_opaque_help_stream_can_be_created_cleared_and_recreated(self):
        oid=self.case.ids['CommonForm']
        stream=oid+'.1'
        definition=self.case.coverage['objects'][oid]['definition']['path']
        with self.hide_from_export({oid}):
            self.initialize_sparse_copy()
            self.assertNotIn(stream,self.case.coverage['entries'])
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            primary=(self.case.working/definition).with_suffix('')/'Ext/Help.xml'
            page=primary.with_suffix('')/'ru.html'
            page.parent.mkdir(parents=True)
            primary_xml=b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>'
            empty_xml=primary_xml.replace(b'><Page>ru</Page></Help>',b'/>')
            page_html=xml_compare.HELP_DOCTYPE+b'<html><body>New opaque help</body></html>'
            original=self.case.image.copy()

            primary.write_bytes(empty_xml)
            self.assertFalse(self.fixture.compile(plan=True)['has_changes'])
            page.write_bytes(page_html)
            with self.assertRaisesRegex(ValueError,'Empty resource has supplied companion files'):
                self.fixture.compile(plan=True)
            primary.unlink()
            with self.assertRaisesRegex(ValueError,'explicit creation|no native owner|Unknown'):
                self.fixture.compile(plan=True)
            primary.write_bytes(primary_xml)
            plan=self.fixture.compile(plan=True)
            self.assertIn(oid,plan['snapshot_ids'])
            self.assertIn(dict(name=stream,owner_id=oid,path=primary.relative_to(self.case.working).as_posix(),
                option='bootstrap-opaque-help'),plan['routed_records'])
            dto,compiled=self.prepare()
            self.assertEqual(compiled['added_records'],[stream])
            self.assertFalse(compiled['changed_records'])
            self.assertEqual(dto['changed_ids'],[oid])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{stream})
            self.advance(dto,compiled)
            self.assertIn(stream,self.case.coverage['entries'])

            primary.unlink()
            page.unlink()
            self.assertFalse(self.fixture.compile(plan=True)['has_changes'])
            page.write_bytes(page_html)
            primary.write_bytes(empty_xml)
            with self.assertRaisesRegex(ValueError,'Empty resource has supplied companion files'):
                self.fixture.compile(plan=True)
            page.unlink()
            dto,compiled=self.prepare()
            self.assertEqual(compiled['removed_records'],[stream])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertFalse(streams)
            self.assertNotIn(stream,{row['name'] for row in dto['externals']})
            self.advance(dto,compiled)
            self.assertNotIn(stream,self.case.coverage['entries'])
            self.assertEqual((Path(self.case.basis['baseline_directory'])/primary.relative_to(self.case.working)).read_bytes(),empty_xml)
            self.assertFalse(self.fixture.compile(plan=True)['has_changes'])

            primary.write_bytes(primary_xml)
            page.write_bytes(page_html)
            catalog,_=self.fixture.clone('Catalog','AddedAlongsideHelp')
            dto,compiled=self.prepare()
            self.assertIn(catalog,compiled['added_records'])
            self.assertEqual({key for key,row in compiled['new_entries'].items() if row['owner_id']!=catalog},{stream})
            self.assertEqual(dto['new_ids'],[catalog])
            self.advance(dto,compiled)
            self.assertIn(stream,self.case.coverage['entries'])
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_opaque_help_lifecycle_with_no_root_xml_and_an_unrelated_opaque_form(self):
        root=self.case.ids['Configuration']
        form=self.case.ids['CommonForm']
        oid,definition=next((key,row['definition']['path']) for key,row in self.case.coverage['objects'].items()
                            if row['definition'] and row['definition']['kind']=='ExchangePlan')
        stream=oid+'.0'
        with self.hide_from_export({root,form,oid}):
            self.initialize_opaque_root('opaque-root-and-exchange-help',{root,form,oid})
            primary=(self.case.working/definition).with_suffix('')/'Ext/Help.xml'
            page=primary.with_suffix('')/'ru.html'
            page.parent.mkdir(parents=True)
            primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
            page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Exchange plan help</body></html>')
            plan=self.fixture.compile(plan=True)
            self.assertEqual(set(plan['snapshot_ids']),{root,oid})
            dto,compiled=self.prepare()
            self.assertEqual(compiled['added_records'],[stream])
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(set(packet_objects(dto)[oid][2]),{stream})
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][root]['definition'])
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

            with self.hide_from_export({stream}):
                relative=primary.relative_to(self.case.working)
                self.initialize_opaque_root('opaque-existing-help-stream',{root,form,oid,stream})
                primary=self.case.working/relative
                page=primary.with_suffix('')/'ru.html'
                page.parent.mkdir(parents=True)
                primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
                page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Would overwrite opaque help</body></html>')
                with self.assertRaisesRegex(ValueError,'Canonical Help slot already has a native stream'):
                    self.fixture.compile(plan=True)

    def test_opaque_form_module_can_fill_edit_and_clear_the_native_slot(self):
        from crs_tools.exports import export_coverage

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        oid=self.add_owned_form(catalog,'OpaqueModuleForm')
        key=oid+'.0';help_key=oid+'.1'
        base=catalog.with_suffix('')/'Forms/OpaqueModuleForm'
        primary=base/'Ext/Help.xml'
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=primary.with_suffix('')/'ru.html';page.parent.mkdir()
        page_html=xml_compare.HELP_DOCTYPE+b'<html><body>Owned form help</body></html>'
        page.write_bytes(page_html)
        relative=base.relative_to(self.case.working).as_posix()
        module=relative+'/Ext/Form/Module.bsl'
        layout=relative+'/Ext/Form.xml'
        self.advance(*self.prepare())
        original=self.case.image.copy()
        self.assertEqual(export_coverage._form_module(original[key]),'')
        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            self.assertNotIn(module,self.case.coverage['files'])
            bsl=self.case.working/module
            bsl.parent.mkdir(parents=True)
            bsl.write_bytes(b'// Initial BSL\r\n')
            plan=self.fixture.compile(plan=True)
            self.assertEqual(plan['routed_records'],[dict(name=key,owner_id=oid,option='cf-load-opaque-form-module',path=module)])
            compiled=self.fixture.compile()
            request=self.request(compiled)
            objects=metadata_context.context_objects(self.case.data['context'])
            objects[parent][0][9]=native.atom('RenamedCatalog',True)
            with self.assertRaisesRegex(ValueError,'Current Form module ancestor differs'):
                partial_preparation.prepare(dict(request,context=context(objects)))
            dto=partial_preparation.prepare(request)
            self.assertTrue(dto['review']['reference_graph_unchanged'])
            self.assertEqual(compiled['changed_records'],[key])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{key})
            self.advance(dto,compiled)
            self.assertFalse((self.case.working/layout).exists())
            self.assertIn(module,self.case.coverage['entries'][key]['outputs'])

            layout_file=self.case.working/layout
            raw=(Path(self.case.basis['baseline_directory'])/layout).read_bytes()
            from test_form_reference_types import platform_form
            layout_file.write_bytes(platform_form(raw.decode('utf-8-sig').replace('\r\n','\n'),'cfg:CatalogRef.'+catalog.stem).encode('utf-8'))
            self.assertNotEqual(layout_file.read_bytes(),raw)
            with self.assertRaisesRegex(ValueError,'Changed metadata dependencies require a verified complete form build'):
                self.fixture.compile()
            layout_file.unlink()

            bsl.write_bytes(b'// Edited BSL\r\n')
            execute=ibcmd_backend.Compiler.execute

            def damage_layout(compiler,*args,**options):
                result=execute(compiler,*args,**options)
                if args[:2]==('cf','load'):
                    output=Path(args[3]);image=cf_records.read_fragment(output)
                    image[key]=image[key].replace(b'{',b'{ ',1)
                    cf_records.write_fragment(output,image)
                return result

            with mock.patch.object(ibcmd_backend.Compiler,'execute',damage_layout):
                with self.assertRaisesRegex(ValueError,'changed native layout or service fields'):
                    self.fixture.compile()

            page=self.case.working/(relative+'/Ext/Help/ru.html')
            page.parent.mkdir(exist_ok=True)
            page.write_bytes(page_html.replace(b'Owned form help',b'Edited form help'))
            dto,compiled=self.prepare()
            self.assertEqual(set(compiled['changed_records']),{key,help_key})
            self.assertTrue(dto['review']['reference_graph_unchanged'])
            self.advance(dto,compiled)

            bsl.write_bytes(b'')
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertEqual(export_coverage._form_module(packet_objects(dto)[oid][2][key]),'')
            self.advance(dto,compiled)
            empty=Path(self.case.basis['baseline_directory'])/module
            self.assertEqual(empty.read_bytes(),b'')
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

            bsl.write_bytes(b'// Filled with a new constant\r\n')
            created,_=self.fixture.clone('Constant','AddedAlongsideModule')
            dto,compiled=self.prepare()
            self.assertEqual(compiled['kind'],'partial-structure-compilation')
            self.assertIn(key,compiled['changed_records'])
            self.assertEqual(dto['new_ids'],[created])
            self.assertEqual(set(packet_objects(dto)[oid][2]),{key})
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_opaque_form_layout_compiles_whole_local_attributes_and_combines_with_bsl(self):
        from crs_tools.exports import export_coverage
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        oid=self.add_owned_form(catalog,'OpaqueLayoutForm')
        key=oid+'.0'
        base=catalog.with_suffix('')/'Forms/OpaqueLayoutForm'
        module=base/'Ext/Form/Module.bsl'
        module.parent.mkdir()
        original_bsl=b'// Original BSL\r\n'
        module.write_bytes(original_bsl)
        relative=base.relative_to(self.case.working).as_posix()
        layout_name=relative+'/Ext/Form.xml'
        self.advance(*self.prepare())
        original=self.case.image.copy()
        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            layout=self.case.working/layout_name
            layout.parent.mkdir(parents=True)
            source=(Path(self.case.basis['baseline_directory'])/layout_name).read_text(encoding='utf-8-sig')
            local=platform_form(source,'xs:string')
            layout.write_bytes(local.encode('utf-8'))
            with self.assertRaisesRegex(ValueError,'differs from whole target file'):
                self.fixture.compile()
            qualified=local.replace('</v8:Type>','</v8:Type><v8:StringQualifiers><v8:Length>0</v8:Length>'
                '<v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers>',1)
            layout.write_bytes(qualified.encode('utf-8'))
            plan=self.fixture.compile(plan=True)
            self.assertEqual(plan['routed_records'],[dict(name=key,owner_id=oid,option='cf-overlay-opaque-form-layout',path=layout_name)])
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertTrue(dto['review']['reference_graph_unchanged'])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(export_coverage._form_module(streams[key]).encode(),original_bsl)
            self.advance(dto,compiled)

            layout.write_bytes(qualified.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar',1).encode('utf-8'))
            module=(self.case.working/relative)/'Ext/Form/Module.bsl'
            module.parent.mkdir()
            module.write_bytes(b'// Updated BSL\r\n')
            created,_=self.fixture.clone('Constant','AddedAlongsideLayout')
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[created])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{key})
            self.assertEqual(export_coverage._form_module(streams[key]).encode(),module.read_bytes())
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_opaque_form_layout_preserves_existing_reference(self):
        from crs_tools.changes import external_dependencies
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        oid=self.add_owned_form(catalog,'OpaqueReferenceForm')
        key=oid+'.0'
        layout=catalog.with_suffix('')/'Forms/OpaqueReferenceForm/Ext/Form.xml'
        relative=layout.relative_to(self.case.working)
        type_name='cfg:CatalogRef.'+catalog.stem
        layout.write_bytes(platform_form(layout.read_text(encoding='utf-8-sig'),type_name).encode('utf-8'))
        self.advance(*self.prepare())
        before=self.case.image[key]
        references=external_dependencies.stream_ids('Form',b'',before)
        self.assertTrue(references)

        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            source=(Path(self.case.basis['baseline_directory'])/relative).read_text(encoding='utf-8-sig')
            self.assertIn(type_name,source)
            target=self.case.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(source.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar',1).encode('utf-8'))
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertTrue(dto['review']['reference_graph_unchanged'])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,self.case.image[oid])
            self.assertNotEqual(streams[key],before)
            self.assertEqual(external_dependencies.stream_ids('Form',b'',streams[key]),references)
            self.advance(dto,compiled)

    def test_prefixed_form_attribute_rebuild_with_opaque_declarations(self):
        from test_partial_form_modules import prefixed_form_with_boolean_attribute

        catalog=self.case.materialize('Catalog')
        oid=self.add_owned_form(catalog,'OpaquePrefixProbe')
        key=oid+'.0'
        path=catalog.with_suffix('')/'Forms/OpaquePrefixProbe/Ext/Form.xml'
        relative=path.relative_to(self.case.working)
        self.advance(*self.prepare())
        before=self.case.image[oid]

        with self.hide_from_export({oid,self.case.ids['Catalog']}):
            self.initialize_sparse_copy()
            target=self.case.working/relative
            target.parent.mkdir(parents=True)
            frozen=Path(self.case.basis['baseline_directory'])/relative
            authored=prefixed_form_with_boolean_attribute(frozen.read_bytes())
            target.write_bytes(authored)

            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,before)
            self.assertEqual(set(streams),{key})
            self.assertIn(b'SparseFlag',streams[key])
            self.assertEqual(target.read_bytes(),authored)
            self.advance(dto,compiled)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_opaque_form_layout_rebuilds_with_available_reference_context(self):
        from crs_tools.changes import external_dependencies
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        reference,_=self.fixture.clone('Catalog','ReferencedCatalog')
        oid=self.add_owned_form(catalog,'OpaqueContextForm')
        key=oid+'.0'
        layout=catalog.with_suffix('')/'Forms/OpaqueContextForm/Ext/Form.xml'
        relative=layout.relative_to(self.case.working)
        layout.write_bytes(platform_form(layout.read_text(encoding='utf-8-sig'),'cfg:CatalogRef.ReferencedCatalog').encode())
        self.advance(*self.prepare())
        original=self.case.image.copy()
        references=external_dependencies.stream_ids('Form',b'',original[key])
        self.assertTrue(references)

        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            self.assertIsNone(self.case.coverage['objects'][parent]['definition'])
            self.assertIsNotNone(self.case.coverage['objects'][reference]['definition'])
            source=(Path(self.case.basis['baseline_directory'])/relative).read_bytes()
            local=(b'<Attribute name="Extra" id="301"><Type><v8:Type>xs:string</v8:Type>'
                b'<v8:StringQualifiers><v8:Length>0</v8:Length><v8:AllowedLength>Variable</v8:AllowedLength>'
                b'</v8:StringQualifiers></Type></Attribute>')
            target=self.case.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(source.replace(b'</Attributes>',local+b'</Attributes>',1))
            dto,compiled=self.prepare()
            self.assertEqual(compiled['changed_records'],[key])
            self.assertTrue(dto['review']['reference_graph_unchanged'])
            self.assertEqual(set(packet_objects(dto)),{oid})
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{key})
            self.assertEqual(external_dependencies.stream_ids('Form',b'',streams[key]),references)
            self.advance(dto,compiled)
            self.assertEqual(self.case.image[reference],original[reference])

    def test_opaque_form_layout_adds_and_removes_verified_reference(self):
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        reference,_=self.fixture.clone('Catalog','ReferencedCatalog')
        oid=self.add_owned_form(catalog,'OpaqueLinkedForm')
        layout=catalog.with_suffix('')/'Forms/OpaqueLinkedForm/Ext/Form.xml'
        relative=layout.relative_to(self.case.working)
        self.advance(*self.prepare())
        initial_body=self.case.image[oid]
        initial_graph=native.metadata_relations(metadata_context.context_objects(self.case.data['context'])[oid][0][14])
        self.assertEqual(initial_graph[parent],1)

        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            original=(Path(self.case.basis['baseline_directory'])/relative).read_bytes()
            target=self.case.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            typed=platform_form(original.decode('utf-8-sig').replace('\r\n','\n'),'cfg:CatalogRef.ReferencedCatalog')
            target.write_bytes(typed.encode())
            compiled=self.fixture.compile()
            request=self.request(compiled)
            stale=copy.deepcopy(metadata_context.context_objects(request['context']))
            stale[reference][0][8]=native.atom(str(uuid.uuid4()))
            with self.assertRaisesRegex(ValueError,'Referenced object version differs from partial source'):
                partial_preparation.prepare(dict(request,context=context(stale)))
            dto=partial_preparation.prepare(request)
            self.assertEqual(compiled['changed_records'],[oid+'.0'])
            self.assertIn(reference,dto['review']['dependency_ids'])
            self.assertFalse(dto['review']['reference_graph_unchanged'])
            docs,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,initial_body)
            self.assertEqual(set(streams),{oid+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),{**initial_graph,reference:1})
            self.advance(dto,compiled)

            target.write_bytes(original)
            created,_=self.fixture.clone('Constant','AddedAlongsideReferenceRemoval')
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[created])
            self.assertTrue(dto['review']['reference_graph_verified'])
            docs,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,initial_body)
            self.assertEqual(set(streams),{oid+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),initial_graph)
            self.advance(dto,compiled)

    def test_opaque_form_layout_references_a_target_created_or_deleted_in_the_same_packet(self):
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        oid=self.add_owned_form(catalog,'OpaqueLifecycleForm')
        layout=catalog.with_suffix('')/'Forms/OpaqueLifecycleForm/Ext/Form.xml'
        relative=layout.relative_to(self.case.working)
        self.advance(*self.prepare())
        body=self.case.image[oid]
        graph=native.metadata_relations(metadata_context.context_objects(self.case.data['context'])[oid][0][14])

        with self.hide_from_export({oid}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            target=self.case.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            original=(Path(self.case.basis['baseline_directory'])/relative).read_bytes()
            created,_=self.fixture.clone('Catalog','CreatedFormTarget')
            self.assertNotIn(created,self.case.coverage['objects'])
            typed=platform_form(original.decode('utf-8-sig').replace('\r\n','\n'),'cfg:CatalogRef.CreatedFormTarget')
            target.write_bytes(typed.encode())
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[created])
            docs,form_body,streams=self.verify_packet(dto,compiled)[oid]
            self.assertEqual(form_body,body)
            self.assertEqual(set(streams),{oid+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),{**graph,created:1})
            self.advance(dto,compiled)

            root=self.case.materialize('Configuration')
            replaced,_=self.fixture.clone('Catalog','ReplacementFormTarget')
            registration='<Catalog>CreatedFormTarget</Catalog>'
            root.write_text(root.read_text(encoding='utf-8-sig').replace(registration,''),encoding='utf-8')
            target.write_bytes(typed.replace('CreatedFormTarget','ReplacementFormTarget').encode())
            dto,compiled=self.prepare()
            self.assertEqual(dto['new_ids'],[replaced]);self.assertEqual(dto['removed_ids'],[created])
            docs,form_body,streams=self.verify_packet(dto,compiled)[oid]
            self.assertEqual(form_body,body)
            self.assertEqual(set(streams),{oid+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),{**graph,replaced:1})
            self.advance(dto,compiled)

            root=self.case.materialize('Configuration')
            old_root=root.read_text(encoding='utf-8-sig')
            registration='<Catalog>ReplacementFormTarget</Catalog>'
            self.assertIn(registration,old_root)
            root.write_text(old_root.replace(registration,''),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Final partial graph references deleted metadata'):
                self.prepare()

            target.write_bytes(original)
            dto,compiled=self.prepare()
            self.assertEqual(dto['removed_ids'],[replaced])
            docs,form_body,streams=self.verify_packet(dto,compiled)[oid]
            self.assertEqual(form_body,body)
            self.assertEqual(set(streams),{oid+'.0'})
            self.assertEqual(native.metadata_relations(docs[0][14]),graph)
            self.advance(dto,compiled)
            self.assertNotIn(replaced,self.case.coverage['objects'])

    def test_opaque_form_rebinds_without_xml_edit_when_same_named_target_is_replaced(self):
        from crs_tools.exports import export_coverage
        from crs_tools.changes import metadata_type_references
        from crs_tools.metadata.forms import native_form_reader
        from test_form_reference_types import platform_form

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        oid=self.add_owned_form(catalog,'OpaqueReplacementForm')
        previous,_=self.fixture.clone('Catalog','ReplaceFormTarget')
        layout=catalog.with_suffix('')/'Forms/OpaqueReplacementForm/Ext/Form.xml'
        relative=layout.relative_to(self.case.working).as_posix()
        layout.write_bytes(platform_form(layout.read_text(encoding='utf-8-sig'),'cfg:CatalogRef.ReplaceFormTarget').encode())
        module=layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir()
        bsl=b'// Form module\r\n'
        module.write_bytes(bsl)
        key=oid+'.0'
        self.advance(*self.prepare())
        original=self.case.image.copy()

        with self.hide_from_export({oid}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            self.assertFalse((self.case.working/relative).exists())
            frozen=Path(self.case.basis['baseline_directory'])/relative
            original_layout=frozen.read_bytes()
            replacement,_=self.fixture.clone('Catalog','ReplaceFormTarget',register=False)
            plan=self.fixture.compile(plan=True)
            self.assertEqual(plan['removed_ids'],[previous]);self.assertEqual(plan['new_ids'],[replacement])
            self.assertEqual(plan['opaque_form_modules'][key]['owner_id'],oid)
            proof=plan['form_type_retargets'][key]
            self.assertEqual(len(proof['types']),1)
            (old_type,new_type),=proof['types'].items()

            execute=ibcmd_backend.Compiler.execute
            def keep_old_type(driver,*args,**options):
                result=execute(driver,*args,**options)
                if args[:2]==('cf','bootstrap') and Path(args[2]).name=='target-source':
                    output=Path(args[3]);stream=cf_records.read_records(output,{key})[key]
                    self.assertIn(new_type.encode(),stream)
                    altered=output.with_suffix('.old-type.cf')
                    cf_records.replace_records(output,altered,{key:stream.replace(new_type.encode(),old_type.encode())})
                    output.unlink();altered.rename(output)
                return result

            with mock.patch.object(ibcmd_backend.Compiler,'execute',keep_old_type):
                with self.assertRaisesRegex(ValueError,'Changed metadata dependencies require a verified complete form build'):
                    self.fixture.compile()

            dto,compiled=self.prepare()
            docs,body,streams=self.verify_packet(dto,compiled)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{key})
            self.assertEqual(export_coverage._form_module(streams[key]).encode(),bsl)
            types=metadata_type_references.type_ids(native_form_reader.bundle(streams[key]))
            self.assertIn(new_type,types);self.assertNotIn(old_type,types)
            self.assertEqual(native.metadata_relations(docs[0][14]),{parent:1,replacement:1})
            self.assertIn(relative+' [native types]',Path(compiled['diff_file']).read_text(encoding='utf-8'))
            self.advance(dto,compiled)
            final_layout=Path(self.case.basis['baseline_directory'])/relative
            self.assertEqual(final_layout.read_bytes(),original_layout)

    def test_opaque_owned_form_help_uses_native_ancestor_and_preserves_layout(self):
        from crs_tools.changes import opaque_help

        catalog=self.case.materialize('Catalog')
        parent=self.case.ids['Catalog']
        oid=self.add_owned_form(catalog,'OpaqueHelpForm')
        stream=oid+'.1'
        primary=catalog.with_suffix('')/'Forms/OpaqueHelpForm/Ext/Help.xml'
        rel=primary.relative_to(self.case.working).as_posix()
        primary_xml=b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>'
        page_html=xml_compare.HELP_DOCTYPE+b'<html><body>Owned form help</body></html>'
        primary.write_bytes(primary_xml)
        page=primary.with_suffix('')/'ru.html'
        page.parent.mkdir()
        page.write_bytes(page_html)
        self.advance(*self.prepare())
        original=self.case.image.copy()
        layout_version=repository_cache.versions(original['versions'])[oid+'.0']

        with self.hide_from_export({oid,parent}):
            self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][parent]['definition'])
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            primary=self.case.working/rel
            page=primary.with_suffix('')/'ru.html'
            page.parent.mkdir(parents=True)
            page.write_bytes(page_html.replace(b'Owned form help',b'Edited owned help'))
            compiled=self.fixture.compile()
            request=self.request(compiled)
            current=metadata_context.context_objects(self.case.data['context'])
            current[parent][0][9]=native.atom('UnrelatedCatalog',True)
            with self.assertRaisesRegex(ValueError,'Current Help ancestor differs'):
                partial_preparation.prepare(dict(request,context=context(current)))
            fake=rel.replace(catalog.stem,'UnrelatedCatalog')
            key,route=opaque_help.route_for_path(self.case.coverage,oid,fake)
            _,source=self.case.cache.load_state()
            with self.assertRaisesRegex(ValueError,'Help path differs from native owner identity'):
                opaque_help.source_owners(self.case.coverage,self.case.data['platform'],source,{key:route})

            dto=partial_preparation.prepare(request)
            self.assertEqual(compiled['changed_records'],[stream])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,original[oid])
            self.assertEqual(set(streams),{stream})
            built=cf_records.read_cf(Path(compiled['compiled_cf']))
            self.assertEqual(built[oid+'.0'],original[oid+'.0'])
            self.assertEqual(repository_cache.versions(built['versions'])[oid+'.0'],layout_version)
            self.advance(dto,compiled)

            page.unlink()
            primary.write_bytes(primary_xml.replace(b'><Page>ru</Page></Help>',b'/>'))
            dto,compiled=self.prepare()
            self.assertEqual(compiled['removed_records'],[stream])
            self.advance(dto,compiled)
            self.assertNotIn(stream,self.case.coverage['entries'])

            primary.write_bytes(primary_xml)
            page.write_bytes(page_html)
            created,_=self.fixture.clone('Constant','MadeWithOwnedHelp')
            dto,compiled=self.prepare()
            self.assertIn(stream,compiled['added_records'])
            self.assertEqual(dto['new_ids'],[created])
            self.advance(dto,compiled)
            self.assertEqual(self.case.coverage['entries'][stream]['owner_id'],oid)
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])

    def test_opaque_help_rejects_an_incomplete_frozen_export(self):
        pages=self.create_help_sources('CommonForm')
        oid,name=next(iter(pages.items()))
        with self.hide_from_export(pages):
            execute=ibcmd_backend.Compiler.execute

            def damage_export(compiler,*args,**options):
                result=execute(compiler,*args,**options)
                if args[:2]==('cf','export'):
                    page=Path(args[3])/name
                    page.write_bytes(page.read_bytes().replace(b'Verified source help',b'Different source help'))
                return result

            with mock.patch.object(ibcmd_backend.Compiler,'execute',damage_export):
                self.initialize_sparse_copy()
            self.assertIsNone(self.case.coverage['objects'][oid]['definition'])
            page=self.case.working/name
            page.parent.mkdir(parents=True)
            frozen=Path(self.case.basis['baseline_directory'])/name
            page.write_bytes(frozen.read_bytes().replace(b'Different source help',b'Edited standalone help'))
            with self.assertRaisesRegex(ValueError,'Frozen XML does not reproduce the native Help stream'):
                self.fixture.compile()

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
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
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

    def check_form_move_to_retired_destination(self,edit,*,keep_page_xml=False):
        from crs_tools.metadata.native_resource_references import home_page

        kept=self.case.ids['CommonForm']
        original=self.case.coverage['objects'][kept]['definition']
        source=self.case.working/original['path']
        source_layout=source.with_suffix('')/'Ext/Form.xml'
        before=source_layout.read_bytes()
        removed,target=self.fixture.clone('CommonForm','RetiredForm')
        layout=target.with_suffix('')/'Ext/Form.xml'
        changed=before.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1)
        self.assertNotEqual(before,changed)
        layout.write_bytes(changed)
        page=self.case.working/'Ext/HomePageWorkArea.xml'
        if keep_page_xml:
            page.write_bytes(page.read_bytes().replace(original['name'].encode(),target.stem.encode()))
        shared_page=page.read_bytes()
        self.advance(*self.prepare())
        self.assertNotEqual(self.case.image[kept+'.0'],self.case.image[removed+'.0'])
        root_id=self.case.ids['Configuration']
        page_key,=(key for key in self.case.coverage['objects'][root_id]['entries'] if key.endswith('.8'))
        self.assertEqual(home_page(self.case.image[page_key]),{removed if keep_page_xml else kept})
        target.write_bytes(source.read_bytes().replace(original['name'].encode(),target.stem.encode()))
        source.unlink();source_layout.unlink()
        if not edit:layout.write_bytes(before)
        root=self.fixture.root
        root.write_bytes(root.read_bytes().replace(('<CommonForm>'+original['name']+'</CommonForm>').encode(),b''))
        page.write_bytes(shared_page.replace(original['name'].encode(),target.stem.encode()))
        dto,compiled=self.prepare();sent=self.verify_packet(dto,compiled)
        if keep_page_xml:
            self.assertEqual(page.read_bytes(),shared_page)
            self.assertEqual(home_page(sent[root_id][2][page_key]),{kept})
        self.assertEqual(dto['removed_ids'],[removed])
        self.assertFalse(dto['new_ids'])
        self.assertEqual(set(sent[kept][2]),{kept+'.0'} if edit else set())
        path=layout.relative_to(self.case.working).as_posix()
        self.assertIn(path,compiled['reoccupied_paths'])
        self.assertNotIn(path,compiled['deleted_files'])
        self.assertEqual(compiled['file_moves'][path],dict(
            previous_path=source_layout.relative_to(self.case.working).as_posix(),content_changed=edit))
        self.advance(dto,compiled)
        self.assertEqual(self.case.coverage['files'][path]['owner_ids'],[kept])
        self.assertNotIn(removed+'.0',self.case.image)
        self.assertEqual(home_page(self.case.image[page_key]),{kept})
        self.assertEqual(layout.read_bytes(),changed if edit else before)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_move_to_retired_form_keeps_original_layout(self):
        self.check_form_move_to_retired_destination(False)

    def test_move_to_retired_form_rebinds_unchanged_homepage(self):
        self.check_form_move_to_retired_destination(False,keep_page_xml=True)

    def test_move_to_retired_form_detects_edit_equal_to_retired_layout(self):
        self.check_form_move_to_retired_destination(True)

    def test_same_named_form_replacement_rebinds_the_unchanged_whole_homepage(self):
        from crs_tools.changes import standalone_exchange as exchange
        from crs_tools.metadata.native_resource_references import standalone_content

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
        declaration=self.case.coverage['objects'][old]['definition']['path']
        layout=declaration[:-4]+'/Ext/Form.xml'
        self.assertEqual(compiled['replaced_paths'],sorted([declaration,layout]))
        self.assertEqual(dto['review']['replaced_paths'],compiled['replaced_paths'])
        self.assertIn(layout,compiled['changed_files'])
        self.assertNotIn(layout,compiled['deleted_files'])
        diff=Path(compiled['diff_file']).read_text(encoding='utf-8')
        self.assertLess(diff.index('deleted file '+layout+'\n'),diff.index('added file '+layout+'\n'))
        review=Path(compiled['review_file']);saved=review.read_bytes()
        for field,message in (('replaced_paths','lifecycle review differs'),
                              ('retargeted_streams','resource reference proof changed')):
            with self.subTest(field=field):
                altered=json.loads(saved)
                if field=='replaced_paths':altered[field].remove(layout)
                else:altered.pop(field)
                partial_baseline.json_file(review,altered)
                request=dict(self.request(compiled),review_sha256=repository_cache.digest(review.read_bytes()))
                try:
                    with self.assertRaisesRegex(ValueError,message):partial_preparation.prepare(request)
                finally:review.write_bytes(saved)
        self.advance(dto,compiled);self.assertFalse(self.fixture.compile(True)['has_changes'])
        self.assertEqual(self.case.coverage['files'][layout]['owner_ids'],[new])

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
        from crs_tools.formats import xml_namespaces
        from xml.etree import ElementTree as E
        raw=catalog.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        children=tree[0].find(q+'ChildObjects')
        if children is None:children=E.SubElement(tree[0],q+'ChildObjects')
        E.SubElement(children,q+'Form').text='Main'
        from crs_tools.metadata import metadata_structure
        order=[row['xml_name'] for row in metadata_structure.profile('Catalog')['collections']]
        children[:]=sorted(children,key=lambda node:order.index(node.tag.removeprefix(q)))
        catalog.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,new,form

    def test_new_catalog_and_owned_form_are_allocated_and_promoted_together(self):
        oid,new,_=self.add_catalog_with_form()
        dto,compiled=self.prepare();self.assertEqual(set(dto['new_ids']),{oid,new});self.verify_packet(dto,compiled)
        key=new+'.0'
        supplied=cf_records.read_records(compiled['compiled_cf'],{key})
        compiled=self.fixture.compile(form_cf=compiled['compiled_cf'])
        self.assertEqual(compiled['supplied_form_records'],[key])
        dto=partial_preparation.prepare(self.request(compiled))
        sent=self.verify_packet(dto,compiled)
        self.assertEqual(set(dto['new_ids']),{oid,new})
        self.assertEqual(sent[new][2],supplied)
        self.advance(dto,compiled);self.assertEqual(self.case.coverage['objects'][new]['parent_id'],oid)
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_prefixed_new_owned_form_is_preserved_in_partial_preparation(self):
        from crs_tools.changes import xml_compare
        from xml.etree import ElementTree as E

        oid,new,declaration=self.add_catalog_with_form()
        path=declaration.with_suffix('')/'Ext/Form.xml'
        relative=path.relative_to(self.case.working).as_posix()
        original=path.read_bytes()
        root=E.fromstring(original)
        self.assertTrue(any(root.find(xml_compare.FORM+name) is None for name in ('WindowOpeningMode','Group')))
        authored=original.replace(b'<Form ',b'<crslayout:Form xmlns:crslayout="'+xml_compare.FORM[1:-1].encode()+b'" ',1)
        authored=authored.replace(b'</Form>',b'</crslayout:Form>',1)
        self.assertNotEqual(original,authored)
        self.assertTrue(xml_compare.file_equal(relative,original,authored))
        path.write_bytes(authored)

        dto,compiled=self.prepare()
        self.assertEqual(set(dto['new_ids']),{oid,new})
        self.assertIn(new+'.0',packet_objects(dto)[new][2])
        self.verify_packet(dto,compiled)
        self.assertEqual(path.read_bytes(),authored)
        self.advance(dto,compiled)
        stored=Path(self.case.basis['baseline_directory'])/relative
        self.assertTrue(xml_compare.file_equal(relative,authored,stored.read_bytes()))
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_new_form_explicit_empty_module_survives_export_and_promotion(self):
        _,_,form=self.add_catalog_with_form();module=form.with_suffix('')/'Ext/Form/Module.bsl';module.parent.mkdir(parents=True);module.write_bytes(b'')
        dto,compiled=self.prepare();self.verify_packet(dto,compiled);self.advance(dto,compiled)
        name=module.relative_to(self.case.working).as_posix()
        self.assertIn(name,self.case.coverage['files']);self.assertEqual(module.read_bytes(),b'')
        self.assertFalse(self.fixture.compile(True)['has_changes'])

    def test_readback_uses_verified_schema_kind_without_a_static_class_uuid_label(self):
        from unittest import mock
        from crs_tools.metadata import metadata_identifiers
        self.fixture.clone('Catalog','NewStoredCatalog');dto,compiled=self.prepare();sent=packet_objects(dto)
        root=self.case.ids['Configuration'];docs,body,_=sent[root];saved=source_docs(docs);saved[0][12]=[native.atom(0)]
        proof=next(row for row in dto['verification'] if row['id']==root);image=cf_records.read_cf(Path(compiled['compiled_cf']))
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
        proof=next(row for row in dto['verification'] if row['id']==root);image=cf_records.read_cf(Path(compiled['compiled_cf']))
        streams={native.val(key):image[native.val(key)] for key in saved[0][11][1::2]}
        with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
            commit_artifacts.verify_contents(native.decode_storage(snapshot(root,saved,body,streams)),root,proof)

    def test_common_agent_entry_seals_a_creation_packet_without_requesting_new_source_snapshots(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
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
        from crs_tools.metadata import metadata_identifiers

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
        from crs_tools.formats import xml_namespaces
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q='{'+xml_namespaces.MD+'}'
        children=tree[0].find(q+'ChildObjects');forms=[node for node in children if node.tag==q+'CommonForm'];self.assertEqual(len(forms),4)
        children[:]=[node for node in children if node.tag!=q+'CommonForm']+[forms[1],forms[0],*forms[2:]]
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        original=metadata_context.context_objects(self.case.data['context'])
        final_graph=packet_builder.final_graph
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

        with mock.patch.object(packet_builder,'final_graph',side_effect=compare_graph), \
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
        from crs_tools.changes import partial_refresh
        from crs_tools.workspace import workspace_recovery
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
