"""Verify Type additions and their controls in adopted CFE registrations."""
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET
from typing import NamedTuple, Optional

from crs_tools.metadata.native_object_profiles import generated_layout
from crs_tools.metadata.native_object_profiles import common_path
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.compiler import common_attribute_references
from crs_tools.changes import metadata_type_references
from crs_tools.changes.extension_registration import FAILED_PROPERTY
from crs_tools.metadata.native_configuration_reader import normalize_text_property
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_object_reader
from crs_tools.exports import owner_declaration_export as presentations
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


Q='{'+xml_namespaces.MD+'}'
XR='{'+xml_namespaces.READABLE+'}'
TYPE_PROPERTY='b1053250-abe6-11d4-9434-004095e12fc7'
TYPE_DESCRIPTION='f5c65050-3bbb-11d5-b988-0050bae0a95d'
TYPE_OWNERS={'DefinedType','CommonAttribute','ChartOfCharacteristicTypes'}
FIRST_TYPE_OWNERS={'CommonAttribute','ChartOfCharacteristicTypes'}
UNCHECKED_PATTERN='{"Pattern",{"S",10,1}}'
SEPARATION_PROPERTY='07d2661d-9884-4100-b9ac-f09cdebc1424'


class TypeRegistration(NamedTuple):
    binding: str
    checked: bool
    addition: Optional[list]
    header: list


def registration(common):
    """Read the checked flag and added Pattern separately from the retained header."""
    plain=native_object_reader.plain_token
    error='Invalid native adopted Type registration'
    if len(common)<9 or not plain(common[6]):
        raise ValueError(error)
    count=native.val(common[6])
    if not count.isascii() or not count.isdecimal() or len(count)>len(str(len(common))):
        raise ValueError(error)
    end=7+2*int(count)
    if end+2>len(common):
        raise ValueError(error)
    prefix=[*common[:end+1],native.atom(0)]
    binding=native_identity.extension_registration_target(prefix)
    if binding in (None,native.ZERO):
        raise ValueError(error)
    entries=list(zip(common[7:end:2],common[8:end:2]))
    states=[native.val(state) for key,state in entries if plain(key,TYPE_PROPERTY)]
    extra=common[end+1:]
    no_addition=len(extra)==1 and plain(extra[0],'0')
    if not states and no_addition:
        return TypeRegistration(binding,False,None,common)
    addition=None
    if not (states==['2'] and no_addition):
        if (states not in (['2'],['3']) or len(extra)!=4 or not all(plain(value,expected)
                for value,expected in zip(extra,('1',TYPE_PROPERTY,'3')))):
            raise ValueError(error)
        value=extra[-1]
        if (not isinstance(value,list) or len(value)!=3 or native.render(value[0])!='"#"'
                or not plain(value[1],TYPE_DESCRIPTION) or not isinstance(value[2],list)
                or not value[2] or native.render(value[2][0])!='"Pattern"'):
            raise ValueError(error)
        addition=value[2]
    kept=[value for key,state in entries if not plain(key,TYPE_PROPERTY) for value in (key,state)]
    header=[*common[:6],native.atom(len(kept)//2),*kept,common[end],native.atom(0)]
    return TypeRegistration(binding,states==['2'],addition,header)


def state_nodes(node):
    return [entry for entry in node.findall(Q+'InternalInfo/'+XR+'PropertyState')
            if entry.findtext(XR+'Property')=='Type']


def declaration(node,scopes):
    """Return the independently declared checked and added types."""
    states=state_nodes(node)
    types=node.findall(Q+'Properties/'+Q+'Type')
    if not states and not types:
        return None,None
    error='Invalid adopted Type declaration'
    if not states and len(types)==1 and not types[0].attrib:
        return types[0],None
    if len(states)!=1 or len(types)!=1:
        raise ValueError(error)
    state,=states
    field,=types
    if (state.attrib or [tag.tag for tag in state]!=[XR+'Property',XR+'State']
            or any(item.attrib or len(item) for item in state) or state[1].text!='MultiState'
            or [item.tag for item in field] not in ([XR+'ExtendValue'],[XR+'CheckValue',XR+'ExtendValue'])
            or set(field.attrib)!={xml_qnames.XSI+'type'}
            or xml_qnames.qname(field.get(xml_qnames.XSI+'type'),scopes[field])!=(xml_namespaces.READABLE,'ExtendedProperty')):
        raise ValueError(error)
    if any(set(value.attrib)!={xml_qnames.XSI+'type'}
           or xml_qnames.qname(value.get(xml_qnames.XSI+'type'),scopes[value])!=(xml_namespaces.CORE,'TypeDescription')
           for value in field):
        raise ValueError(error)
    return (field[0] if len(field)==2 else None),field[-1]


def pattern_declarations(oid,node,scopes):
    result={}
    for suffix,value in zip(('Check','Extend'),declaration(node,scopes)):
        if value is not None:
            field=ET.Element(Q+'Type')
            field.extend(value)
            result[oid+suffix]=field,scopes
    return result


def matches(record):
    return (record['kind'] in TYPE_OWNERS
            and record['node'].findtext(Q+'Properties/'+Q+'ObjectBelonging')=='Adopted')


def base_pattern(documents,oid,kind,platform):
    if kind!='ChartOfCharacteristicTypes':
        return native_object_reader.declaration_type_pattern(documents,oid,kind)
    from crs_tools.metadata import native_object_profiles

    body,=documents
    profile=generated_layout(body,native_object_profiles.layout('ChartOfCharacteristicType',platform))
    common=native_at(body,common_path(profile))
    pattern=native_at(body,profile['type_path'])
    if (native_identity.common_identity_uuid(common)!=oid or not isinstance(pattern,list)
            or not pattern or native.render(pattern[0])!='"Pattern"'):
        raise ValueError('Invalid native characteristic chart Type: '+oid)
    return pattern


def mask_xml(node,name):
    """Remove only the nodes already verified against the native body."""
    props=node.find(Q+'Properties')
    field=props.find(Q+name)
    if field is not None:
        props.remove(field)
        if name=='Type':
            states=state_nodes(node)
            if states:
                internal=node.find(Q+'InternalInfo')
                internal.remove(states[0])
                if not len(internal) and not (internal.text or '').strip():
                    internal.text=None


def separation_control(documents,common):
    """Read the controlled separation mode of a verified common attribute."""
    end=7+2*int(native.val(common[6]))
    states=[native.val(state) for key,state in zip(common[7:end:2],common[8:end:2])
            if native.val(key)==SEPARATION_PROPERTY]
    if not states:
        return None
    mode=common_attribute_references.descriptor(documents)[5]
    if states!=['2'] or not native_object_reader.plain_token(mode) or native.val(mode) not in ('0','1'):
        raise ValueError('Invalid native control of common attribute data separation')
    return {'0':'Separate','1':'DontUse'}[native.val(mode)]


def without_separation_control(common):
    end=7+2*int(native.val(common[6]))
    kept=[value for key,state in zip(common[7:end:2],common[8:end:2])
          if native.val(key)!=SEPARATION_PROPERTY for value in (key,state)]
    return [*common[:6],native.atom(len(kept)//2),*kept,*common[end:]]


def verified_separation(node,documents,common,extended):
    declared=declared_separation(node)
    mode=separation_control(documents,common)
    if declared!=mode:
        raise ValueError('Adopted common attribute DataSeparation control differs from its native descriptor')
    if extended and mode!='DontUse':
        raise ValueError('Extending an adopted common attribute Type requires controlled DataSeparation=DontUse')
    return mode


def declared_separation(node):
    props=node.find(Q+'Properties')
    fields=props.findall(Q+'DataSeparation')
    if len(fields)>1 or any(field.attrib or len(field) or field.text not in ('Separate','DontUse') for field in fields):
        raise ValueError('Invalid adopted common attribute DataSeparation control')
    return fields[0].text if fields else None


def rejected_property(key,row):
    match=FAILED_PROPERTY.fullmatch(row.get('message') or '')
    if not match:
        return None
    path,kind,owner,prop,state=match.groups()
    if (kind=='CommonAttribute' and owner==key and prop==SEPARATION_PROPERTY
            and state in (None,'2') and path.startswith('CommonAttributes/')
            and path.count('/')==1 and '\\' not in path):
        return path
    return None


def projection(key,path,raw):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    common=native_identity.common_identity(documents,key,PurePosixPath(path).stem)
    binding=registration(common).binding
    control=separation_control(documents,common)
    if control is None:
        return None
    common[:]=without_separation_control(common)
    return native.text_bytes(documents),path,binding,control


def restore_xml(files,rows,key,proof):
    _,path,binding,control=proof
    row=rows[key]
    if row['disposition']!='supported' or row['outputs']!=[path]:
        raise ValueError('Projected CFE export omitted the confirmed common attribute: '+path)
    raw=files[path]
    root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
    node=root.find(Q+'CommonAttribute')
    props=node.find(Q+'Properties') if node is not None else None
    if (props is None or node.get('uuid')!=key or props.findtext(Q+'ObjectBelonging')!='Adopted'
            or props.findtext(Q+'ExtendedConfigurationObject')!=binding or props.find(Q+'DataSeparation') is not None):
        raise ValueError('Projected CFE export changed the common attribute declaration: '+path)
    start,end=xml_compare.element_spans(raw,root,{props})[props]
    closing=raw.rfind(b'</',start,end)
    if closing<0:
        raise ValueError('Expected adopted common attribute properties: '+path)
    field=b'\t<DataSeparation>'+control.encode('ascii')+b'</DataSeparation>\r\n\t\t'
    return path,raw[:closing]+field+raw[closing:]


def project_separation_xml(raw,key,path,binding,control):
    root,_=xml_namespaces.parse(raw.decode('utf-8-sig'))
    node=root.find(Q+'CommonAttribute')
    if (node is None or node.get('uuid')!=key or node.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted'
            or node.findtext(Q+'Properties/'+Q+'ExtendedConfigurationObject')!=binding or declared_separation(node)!=control):
        raise ValueError('Adopted common attribute export differs from the native control: '+path)
    field=node.find(Q+'Properties/'+Q+'DataSeparation')
    start,end=xml_compare.element_spans(raw,root,{field})[field]
    return raw[:start]+raw[end:]


def changed(before,after,source_scopes,target_scopes):
    properties=Q+'Properties/'
    if (any(node.findtext(properties+Q+'ObjectBelonging')!='Adopted' for node in (before,after))
            or before.findtext(properties+Q+'ExtendedConfigurationObject')!=after.findtext(properties+Q+'ExtendedConfigurationObject')):
        return False
    left,right=(declaration(node,scopes) for node,scopes in ((before,source_scopes),(after,target_scopes)))
    if before.tag==Q+'CommonAttribute' and declared_separation(before)!=declared_separation(after):
        return True
    return any((None if prior is None else xml_compare.canonical(prior,source_scopes))!=
               (None if target is None else xml_compare.canonical(target,target_scopes)) for prior,target in zip(left,right))


def add_state(header,identity,state):
    header[6]=native.atom(int(native.val(header[6]))+1)
    header[-2:-2]=[native.atom(identity),native.atom(state)]


def add_type(header,pattern,checked):
    property_id,state=native.atom(TYPE_PROPERTY),native.atom(3)
    if not checked:
        add_state(header,TYPE_PROPERTY,3)
    header[-1:]=[native.atom(1),property_id,state,[native.atom('#',True),native.atom(TYPE_DESCRIPTION),pattern]]


def apply_patterns(original,header,base,checked,addition):
    if checked is not None:
        add_state(header,TYPE_PROPERTY,2)
        base[:]=checked
    elif original.checked:
        base[:]=native.Parser(UNCHECKED_PATTERN).documents()[0]
    if addition is not None:
        add_type(header,addition,checked is not None)
    return header


def verify_first_adoption(main,base,kind,checked,addition,node,platform):
    before=base_pattern(main,base,kind,platform)
    if checked is not None and sorted(map(native.render,before[1:]))!=sorted(map(native.render,checked[1:])):
        raise ValueError('Controlled Type differs from the original '+kind+' type: '+base)
    if kind=='CommonAttribute':
        if (addition is not None and metadata_type_references.type_ids(addition)
                and any(native.render(item)=='{"S"}' for item in before[1:])):
            raise ValueError('A common attribute with an unlimited string cannot add a reference type: '+base)
        mode=declared_separation(node)
        if mode is not None:
            expected={'Separate':'0','DontUse':'1'}[mode]
            actual=common_attribute_references.descriptor(main)[5]
            if not native_object_reader.plain_token(actual,expected):
                raise ValueError('Controlled DataSeparation differs from the original common attribute mode: '+base)


def install(source,record,node,checked,addition,platform):
    """Apply checked and added types without disturbing the rest of the adoption."""
    oid,kind,name=(record[key] for key in ('id','kind','name'))
    documents=native.Parser(source.decode('utf-8-sig')).documents()
    base=base_pattern(documents,oid,kind,platform)
    common=native_identity.common_identity(documents,oid,name)
    original=registration(common)
    props=node.find(Q+'Properties')
    if original.binding!=props.findtext(Q+'ExtendedConfigurationObject'):
        raise ValueError(f'Compiled {kind} changed the adoption binding: {oid}')
    header=list(original.header)
    if kind=='CommonAttribute':
        old_mode=separation_control(documents,common)
        mode=declared_separation(node)
        if addition is not None and mode!='DontUse':
            raise ValueError('Extending an adopted common attribute Type requires controlled DataSeparation=DontUse')
        if mode!=old_mode:
            header=without_separation_control(header)
            if mode is not None:
                code=common_attribute_references.descriptor(documents)[5]
                if not native_object_reader.plain_token(code,{'Separate':'0','DontUse':'1'}[mode]):
                    raise ValueError('Controlled DataSeparation differs from the original common attribute mode: '+oid)
                add_state(header,SEPARATION_PROPERTY,2)
    header=apply_patterns(original,header,base,checked,addition)
    synonym=props.find(Q+'Synonym')
    comment=props.find(Q+'Comment')
    if synonym is not None:
        values=presentations.xml_pairs(synonym)
        if values!=presentations.pairs(common[3]):
            header[3]=[native.atom(len(values)),*(native.atom(value,True) for pair in values for value in pair)]
    if comment is not None and not comment.attrib and not len(comment):
        value=comment.text or ''
        if normalize_text_property(value)!=normalize_text_property(native.val(common[4])):
            header[4]=native.atom(value,True)
    common[:]=header
    return native.text_bytes(documents)


def is_own(record):
    return record['node'].findtext(Q+'Properties/'+Q+'ObjectBelonging') in (None,'Own')
