"""Verify native member identities and supply temporary XML for the rights compiler."""
from xml.etree import ElementTree as ET

from crs_tools.formats.xml_qnames import MD, XR
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_inline
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_tabular


FIELD_WRAPPERS={
    'Catalog':{'Attribute':('6','8')},
    'Document':{'Attribute':('6','8')},
    'InformationRegister':{'Attribute':('5',),'Dimension':('10',),'Resource':('8',)},
    'AccumulationRegister':{'Attribute':('4',),'Dimension':('8',),'Resource':('5',)},
    'AccountingRegister':{'Attribute':('3',),'Dimension':('6',),'Resource':('2',)},
    'CalculationRegister':{'Attribute':('3',),'Dimension':('5',),'Resource':('4',)},
}
TABULAR_OWNERS=frozenset(('Catalog','Document'))
REGISTERS_WITHOUT_FILLING=frozenset(('AccumulationRegister','AccountingRegister','CalculationRegister'))
OWNER_KINDS=frozenset(FIELD_WRAPPERS)


def owner_path(name):
    parts=name.split('.')
    if len(parts)<4 or parts[0] not in OWNER_KINDS or not all(parts):return None
    kind,category=parts[0],parts[2]
    direct=len(parts)==4 and category in FIELD_WRAPPERS[kind]
    section=kind in TABULAR_OWNERS and category=='TabularSection'
    if direct or section and (len(parts)==4 or len(parts)==6 and parts[4]=='Attribute'):
        return '.'.join(parts[:2]),tuple(parts[2:])
    return None


def restriction_fields(name):
    parts=name.split('.')
    if len(parts)==2:return FIELD_WRAPPERS.get(parts[0],())
    if len(parts)==4 and parts[0] in TABULAR_OWNERS and parts[2]=='TabularSection':return ('Attribute',)
    return ()


def identity(common,kind):
    value=native_identity.common_identity_uuid(common)
    if (value is None or value==native.ZERO or not isinstance(common[2],native.Atom)
            or not common[2].quoted or not native.val(common[2])):
        raise ValueError('Invalid native role rights '+kind+' identity')
    return dict(kind=kind,name=native.val(common[2]),id=native_identity.identifier(value))


def field_identity(entry,kind,wrappers):
    try:
        wrapper,payload=entry[0],entry[0][1]
        typed=payload[1]
        if (native.val(wrapper[0]) not in wrappers or native.val(payload[0])!='27'
                or not isinstance(typed,list) or len(typed)!=3 or native.val(typed[0])!='2'):
            raise ValueError('Unsupported native role rights '+kind+' envelope')
        return identity(typed[1],kind)
    except (IndexError,TypeError,AttributeError):
        raise ValueError('Unsupported native role rights '+kind+' layout') from None


def read_members(raw,owner,*,field_wrappers=None,field_collections=None,tabular_wrappers=None):
    kind=owner['kind']
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(documents)!=1:raise ValueError('Invalid native '+kind+' documents')
    native_identity.common_identity(documents,owner['owner_id'],owner['name'])
    body=documents[0]
    profiles={row['xml_name']:row['native'] for row in metadata_structure.profile(kind)['collections']}
    if field_collections is not None:
        profiles.update(field_collections)
    result={};seen=set()

    def add(chain,member):
        path=(*chain,member['kind'],member['name'])
        if path in result or member['id'] in seen:
            raise ValueError('Duplicate member in role rights context: '+'.'.join(path))
        result[path]=member;seen.add(member['id'])
        return path

    fields=FIELD_WRAPPERS[kind] if field_wrappers is None else field_wrappers
    for field_kind,wrappers in fields.items():
        for row in native_inline.entries(body,profiles[field_kind]):
            add((),field_identity(row,field_kind,wrappers))
    if tabular_wrappers is None:
        tabular_wrappers=('6','8') if kind in TABULAR_OWNERS else ()
    if not tabular_wrappers:return result
    runtime=metadata_structure.profile(kind)['runtime_name']
    for row in native_tabular.collection(body,runtime):
        table=identity(native_tabular.common(row),'TabularSection')
        values=[native_identity.identifier(native.val(value)) for value in row[0][1][1:5]]
        if len(set(values))!=4 or native.ZERO in values or table['id'] in values:
            raise ValueError('Invalid native '+kind+' TabularSection generated identities')
        table['generated']=values
        path=add((),table)
        for field in native_tabular.attributes(row):
            add(path,field_identity(field,'Attribute',tabular_wrappers))
    return result


def member_chain(members,path):
    if path not in members:return None
    return [members[path[:end]] for end in range(2,len(path)+1,2)]


def write_members(node,owner_kind,owner_name,chains,owner_layout):
    """Write compiler context only, including native identities for nested fields."""
    if not chains:return
    # Typed register fields share the usual XML field properties.
    layout=native_tabular.layout(owner_kind if owner_kind in TABULAR_OWNERS else 'Catalog')
    defaults=layout['attribute_defaults']
    required=('PasswordMode','MarkNegatives','Mask','MultiLine','ExtendedEdit','FillChecking',
              'ChoiceFoldersAndItems','QuickChoice','CreateOnInput','ChoiceHistoryOnInput',
              'ChoiceForm','Indexing','FullTextSearch')
    if owner_kind not in REGISTERS_WITHOUT_FILLING:required+=('DataHistory',)
    core='{http://v8.1c.ru/8.1/data/core}'
    elements={}
    for chain in chains:
        parent=node
        for depth,row in enumerate(chain):
            if row['id'] in elements:
                parent=elements[row['id']]
                continue
            children=parent.find(MD+'ChildObjects')
            if children is None:children=ET.SubElement(parent,MD+'ChildObjects')
            kind=row['kind'];name=row['name']
            member=ET.SubElement(children,MD+kind,uuid=row['id'])
            if kind=='TabularSection':
                info=ET.SubElement(member,MD+'InternalInfo')
                for position,category in enumerate(('TabularSection','TabularSectionRow')):
                    entry=ET.SubElement(info,XR+'GeneratedType',category=category,
                        name=native_object_profiles.generated_name(owner_kind,category,owner_name+'.'+name))
                    ET.SubElement(entry,XR+'TypeId').text=row['generated'][position*2]
                    ET.SubElement(entry,XR+'ValueId').text=row['generated'][position*2+1]
            props=ET.SubElement(member,MD+'Properties')
            ET.SubElement(props,MD+'Name').text=name
            ET.SubElement(props,MD+'Synonym');ET.SubElement(props,MD+'Comment')
            if kind!='TabularSection':
                rule=owner_layout.get('inline_collections',{}).get(kind,{}) if not depth else {}
                # The type is compiler scaffolding. The native field and
                # its real type remain in the original CF body.
                types=ET.SubElement(props,MD+'Type',{'xmlns:xs':'http://www.w3.org/2001/XMLSchema'})
                numeric=rule.get('allowed_type_codes')==['N']
                ET.SubElement(types,core+'Type').text='xs:decimal' if numeric else 'xs:string'
                if numeric:
                    qualifiers=ET.SubElement(types,core+'NumberQualifiers')
                    for tag,value in (('Digits','15'),('FractionDigits','2'),('AllowedSign','Any')):
                        ET.SubElement(qualifiers,core+tag).text=value
                allowed=rule.get('properties',required)
                for prop in required:
                    if prop in allowed:ET.SubElement(props,MD+prop).text=defaults[prop][2]
                if not depth:
                    if rule.get('filling',owner_kind not in REGISTERS_WITHOUT_FILLING):
                        ET.SubElement(props,MD+'FillFromFillingValue').text='false'
                    if owner_kind=='Catalog':ET.SubElement(props,MD+'Use').text='ForItem'
                    for prop,value in rule.get('defaults',{}).items():ET.SubElement(props,MD+prop).text=value[2]
            else:
                for prop in ('FillChecking','Use','LineNumberLength'):
                    if prop=='Use' and owner_kind=='Document':continue
                    ET.SubElement(props,MD+prop).text=layout['defaults'][prop][2]
            elements[row['id']]=member
            parent=member
