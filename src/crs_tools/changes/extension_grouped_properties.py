"""Recover adopted declarations with measured complete native property groups."""
from pathlib import PurePosixPath
from typing import NamedTuple, Optional
from uuid import NAMESPACE_OID, uuid5
from xml.etree import ElementTree as ET

from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.changes import extension_registration as states
from crs_tools.metadata import native_features
from crs_tools.metadata import native_inline
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_object_reader
from crs_tools.exports import owner_declaration_export as presentations
from crs_tools.formats import xml_namespaces


OWN_REGISTRATION=('0','0',native.ZERO,'0')
FIELD_PRESENTATIONS=('Comment',*presentations.ATTRIBUTE_FIELDS)


def confirmed_states(checked,extended):
    return {states.BASE_OBJECT_STATE:'2',states.FORM_OWNER_ADOPTION_STATE:'3',
            **dict.fromkeys(checked.split(),'2'),**dict.fromkeys(extended.split(),'3')}


# Designer exports these ordered fields for the corresponding complete state groups.
PROFILES={
    'Table':(confirmed_states('''e17188af-805e-4eb5-8a77-b5b296a79007 4b8645b1-82ab-4b77-bdd2-47705b455eca
        80d8c15a-41c3-4ce7-bfb3-4f1aede2649b 14c0a585-f30b-428b-8ed3-9c6563826997
        9a526d8b-ceb4-41b6-89cd-83ae835d870b b5937463-8629-4b26-b4ee-7914d9ac1d82
        a57d5e9c-3d4d-4824-a8e0-168f2137385f''','''b69601f3-4cf6-11d4-9415-008048da11f9
        eb69bd85-1628-4846-8279-fade997cbcde b69601f5-4cf6-11d4-9415-008048da11f9
        b69601f6-4cf6-11d4-9415-008048da11f9 d79e10d1-ebb6-46c3-a053-55c3b7248b7e
        3613fe2b-442b-4723-a0dd-4bad030dcfa5 b2f35c4e-8ffd-4e78-bb87-f7a7f14916e3
        efb47759-ee9f-4a50-b774-e4722073df6e b894dce6-9f10-45d6-958f-45993525a044
        97f5ad64-29e4-410f-8ead-ec0dd5c5e58d 719346a1-02d5-4311-a141-4d22470a7ac3'''),
        '''TableType NameInDataSource ExpressionInDataSource TableDataType KeyFields PresentationField
        DefaultObjectForm DefaultRecordForm DefaultListForm DefaultChoiceForm ObjectPresentation
        ExtendedObjectPresentation RecordPresentation ExtendedRecordPresentation ListPresentation
        ExtendedListPresentation Explanation ReadOnly'''),
    'Field':(confirmed_states('''9ca892ac-d677-4705-b723-51e8fc422545 11490fb7-6ac9-4045-bb2f-0d32ba506d9e
        32ed47af-caf6-46db-b4a1-f2654a02bf52 b1053250-abe6-11d4-9434-004095e12fc7''',
        '''6c4f7074-e7d4-48eb-b31b-132873666262 4690ff70-e3fa-4914-9127-6a9acc5fc949
        580c29e2-8af4-4258-882a-7cf8073e61c8 88149a78-9448-4767-867b-0e650d165d2e'''),
        'Type Format EditFormat ToolTip ChoiceForm NameInDataSource ReadOnly AllowNull'),
}


class Registration(NamedTuple):
    oid: str
    name: str
    binding: Optional[str]


class Projection(NamedTuple):
    body: bytes
    path: str
    table: Registration
    fields: tuple


def rejected_property(key,row):
    match=states.FAILED_PROPERTY.fullmatch(row.get('message') or '')
    if not match or row.get('part_count')!=1 or row.get('outputs'):
        return None
    path,kind,oid,property_id,state=match.groups()
    parts=path.split('/')
    if (len(parts)!=4 or parts[::2]!=['ExternalDataSources','Tables'] or '\\' in path
            or any(part in ('','.','..') for part in parts) or kind not in PROFILES
            or kind=='Table' and oid!=key or property_id not in PROFILES[kind][0]
            or state is not None and state!=PROFILES[kind][0][property_id]):
        return None
    return path,kind,oid


def project_registration(common,oid,kind):
    name=native.val(common[2])
    tail=common[5:]
    if len(tail)==len(OWN_REGISTRATION) and all(native_object_reader.plain_token(actual,expected)
                                               for actual,expected in zip(tail,OWN_REGISTRATION)):
        return Registration(oid,name,None)
    binding=confirmed_binding(common,oid,kind)
    if binding is None:
        raise ValueError('Unverified adopted external '+kind+': '+oid)
    common[5:]=[native.atom(value) for value in OWN_REGISTRATION]
    return Registration(oid,name,binding)


def confirmed_binding(common,oid,kind):
    binding=native_identity.extension_registration_target(common)
    if binding not in (None,native.ZERO,oid) and states.registration_flags(common)==PROFILES[kind][0]:
        return binding
    return None


def registrations(documents,key,name,platform='8.5.1.1529'):
    body,=documents
    yield 'Table',key,native_identity.common_identity(documents,key,name)
    layout=native_object_profiles.layout('Table',platform)
    for row in native_inline.entries(body,layout['inline_collections']['Field']):
        oid=native_identity.identifier(native_features.attribute_id(row))
        yield 'Field',oid,native_identity.common_identity(row,oid)


def projection(key,rejection,raw):
    path,kind,failed=rejection
    projected=project_table(key,path,raw)
    if projected is None:
        return None
    selected=[projected.table] if kind=='Table' else projected.fields
    return projected if any(row.oid==failed and row.binding for row in selected) else None


def project_table(key,path,raw):
    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    try:
        table,*fields=(project_registration(common,oid,group)
                       for group,oid,common in registrations(docs,key,PurePosixPath(path).stem))
    except ValueError:
        return None
    ids={row.oid for row in (table,*fields)}
    bindings=[row.binding for row in (table,*fields) if row.binding]
    if table.binding is None or len(ids)!=len(fields)+1 or len(set(bindings))!=len(bindings) or ids.intersection(bindings):
        return None
    return Projection(native.native_body_bytes(docs),path,table,tuple(fields))


def adopted_field_properties(root):
    table=root[0]
    if table.findtext(Q+'Properties/'+Q+'ObjectBelonging')!='Adopted':
        return {}
    fields={}
    for field in table.findall(Q+'ChildObjects/'+Q+'Field'):
        properties=field.find(Q+'Properties')
        if properties is None or properties.findtext(Q+'ObjectBelonging')!='Adopted':
            continue
        key=native_identity.identifier(field.get('uuid'))
        if key in fields:
            raise ValueError('Duplicate adopted external field: '+key)
        fields[key]=properties
    return fields


def xml_field_value(name,node):
    if any(element.attrib for element in node.iter()) or (name=='Comment' and len(node)):
        raise ValueError('Unexpected XML structure of an external field '+name)
    return (node.text or '') if name=='Comment' else presentations.xml_pairs(node)


def field_edits(before,after):
    """Mask only the edited presentation values of retained adopted fields."""
    texts=tuple(raw.decode('utf-8-sig') for raw in (before,after))
    trees=tuple(xml_namespaces.parse(text) for text in texts)
    old,new=(adopted_field_properties(tree) for tree,_ in trees)
    edits={}
    for key in old.keys()&new.keys():
        for name in FIELD_PRESENTATIONS:
            previous,current=(fields[key].findall(Q+name) for fields in (old,new))
            if len(previous)==len(current)==1 and xml_field_value(name,previous[0])!=xml_field_value(name,current[0]):
                edits.setdefault(key,{})[name]=previous[0],current[0]
                old[key].remove(previous[0])
                new[key].remove(current[0])
    if not edits:
        return before,after,edits
    left,right=(xml_namespaces.render(tree,text,scopes).encode('utf-8') for text,(tree,scopes) in zip(texts,trees))
    return left,right,edits


def field_slots(documents,selected,platform):
    body,=documents
    layout=native_object_profiles.layout('Table',platform)
    result={}
    for row in native_inline.entries(body,layout['inline_collections']['Field']):
        key=native_identity.identifier(native_features.attribute_id(row))
        if key not in selected:
            continue
        wrapped,tail=row
        payload=wrapped[1]
        detail=payload[1]
        common=detail[1]
        if ((len(wrapped),len(payload),len(detail))!=(5,23,3)
                or not all(native_object_reader.plain_token(atom,value)
                           for atom,value in ((wrapped[0],'1'),(payload[0],'27'),(detail[0],'2'),(tail,'0')))
                or native_identity.common_identity_uuid(common)!=key):
            raise ValueError('Unverified external field presentation layout: '+key)
        binding=confirmed_binding(common,key,'Field')
        if binding is None or key in result:
            raise ValueError('Unverified external field registration: '+key)
        slots=presentations.attribute_presentation_slots(common,payload)
        result[key]=binding,{'Comment':(common,4),**slots}
    if result.keys()!=selected:
        raise ValueError('Native external table omitted an edited field')
    return result


def native_field_value(name,node):
    if name=='Comment':
        if not isinstance(node,native.Atom) or not node.quoted:
            raise ValueError('Invalid native external field comment')
        return native.val(node)
    return presentations.pairs(node)


def verify_field_value(key,name,original,compiled,previous,desired):
    if (native_field_value(name,original),native_field_value(name,compiled))!=(
            xml_field_value(name,previous),xml_field_value(name,desired)):
        raise ValueError('Compiled external field differs from declared '+name+': '+key)


def verify_field_edits(before,after,edits,platform):
    old,new=(field_slots(documents,edits.keys(),platform) for documents in (before,after))
    for key,properties in edits.items():
        original,source=old[key]
        current,target=new[key]
        if original!=current:
            raise ValueError('External field changed its adoption binding: '+key)
        for name,(previous,desired) in properties.items():
            row,slot=source[name]
            compiled,index=target[name]
            verify_field_value(key,name,row[slot],compiled[index],previous,desired)
            compiled[index]=row[slot]


def install_field_edits(raw,edits,compiled,platform):
    from crs_tools.formats.native_metadata import splice

    text=raw.decode('utf-8-sig')
    slots=field_slots(native.Parser(text).documents(),edits.keys(),platform)
    patches=[]
    for key,properties in edits.items():
        for name,(previous,desired) in properties.items():
            row,slot=slots[key][1][name]
            source,updated=row[slot],compiled[key][name]
            verify_field_value(key,name,source,updated,previous,desired)
            patches.append((source.start,source.end,native.render(updated)))
    return splice(raw,text,patches)


def transfer_field_presentations(retained,compiled,before_xml,after_xml,platform):
    """Keep the verified field presentations when reconstructing an adopted table."""
    _,_,edits=field_edits(before_xml,after_xml)
    if not edits:
        return retained
    native_fields=field_slots(native.Parser(compiled.decode('utf-8-sig')).documents(),edits.keys(),platform)
    values={key:{name:row[slot] for name,(row,slot) in slots.items()} for key,(_,slots) in native_fields.items()}
    return install_field_edits(retained,edits,values,platform)


def compile_presentations(compiler,platform,image,records,original,target,tables):
    """Project stable tables and compile their edited presentation properties."""
    from crs_tools.changes import compiler_type_context
    from crs_tools.changes import external_owner_headers
    from crs_tools.repository import cf_versions
    from crs_tools.changes import xml_compare

    projections={}
    settings={}
    by_table={}
    field_sources={}
    for key,path in tables.items():
        if path not in target:
            continue
        prior,new,edits=field_edits(original[path],target[path])
        before,old_forms,old_headers=external_owner_headers.owner_xml(prior)
        after,new_forms,new_headers=external_owner_headers.owner_xml(new)
        if (old_forms!=new_forms or old_headers.keys()!=new_headers.keys()
                or not xml_compare.file_equal(path,before,after)):
            continue
        proof=project_table(key,path,records[key])
        if proof is None:
            raise ValueError('Missing verified adopted external table projection: '+key)
        projections[key]=proof
        properties={name:value for name,value in new_headers.items() if old_headers[name]!=value}
        if properties:
            settings[key]=dict(path=path,properties=properties)
        if edits:
            if field_sources.keys()&edits.keys():
                raise ValueError('Edited external field belongs to more than one table')
            by_table[key]=edits
            field_sources.update((field,{name:nodes[1] for name,nodes in values.items()}) for field,values in edits.items())
    bodies={}
    if settings:
        versions={key:str(uuid5(NAMESPACE_OID,image.records[key])) for key in settings}
        root=image.manifest.root_id
        fragment={key:records[key] for key in settings}
        fragment.update(root=native.text_bytes([[native.atom(2),native.atom(root)]]),version=b'{216,0}',
                        versions=cf_versions.version_bytes({'':str(uuid5(NAMESPACE_OID,root)),**versions}))
        bodies,_=external_owner_headers.overlay_headers(compiler,platform,fragment,target,settings)
    if field_sources:
        compiled=compiler_type_context.compile_attribute_presentations(compiler,target['Configuration.xml'],field_sources,platform)
        for key,edits in by_table.items():
            raw=bodies[key] if key in bodies else records[key]
            bodies[key]=install_field_edits(raw,edits,compiled,platform)
    return projections,bodies


def align_registration_order(before,after,key,name,platform):
    """Use the original pair order when comparing equivalent measured registrations."""
    previous=list(registrations(before,key,name,platform))
    current=list(registrations(after,key,name,platform))
    if [row[:2] for row in previous]!=[row[:2] for row in current]:
        return
    for (kind,oid,old),(_,_,new) in zip(previous,current):
        binding=confirmed_binding(old,oid,kind)
        if binding is not None and binding==confirmed_binding(new,oid,kind):
            new[7:-2]=old[7:-2]


def restore_registration(node,registration,kind):
    props=node.find(Q+'Properties')
    if (node.get('uuid')!=registration.oid or props is None
            or props.findtext(Q+'Name')!=registration.name
            or props.findtext(Q+'ObjectBelonging') not in (None,'Own')
            or props.find(Q+'ExtendedConfigurationObject') is not None):
        raise ValueError('Projected CFE export changed an external '+kind+' identity: '+registration.oid)
    if registration.binding is None:
        return
    fields={entry.tag:entry for entry in props}
    required=tuple(Q+tag for tag in PROFILES[kind][1].split())
    common=tuple(Q+tag for tag in ('Name','Synonym','Comment'))
    if len(fields)!=len(props) or not fields.keys()>=set(common+required):
        raise ValueError('Projected CFE export omitted external '+kind+' properties: '+registration.oid)
    belonging=ET.Element(Q+'ObjectBelonging')
    belonging.text='Adopted'
    binding=ET.Element(Q+'ExtendedConfigurationObject')
    binding.text=registration.binding
    props[:]=[belonging,*(fields[tag] for tag in common),binding,*(fields[tag] for tag in required)]
    if node.find(Q+'InternalInfo') is None:
        node.insert(0,ET.Element(Q+'InternalInfo'))


def restore_xml(files,rows,key,proof):
    path=proof.path
    if rows[key]['disposition']!='supported' or rows[key]['outputs']!=[path] or path not in files:
        raise ValueError('Projected CFE export omitted the confirmed adopted table: '+path)
    source=files[path].decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(source)
    if root.tag!=Q+'MetaDataObject' or len(root)!=1 or root[0].tag!=Q+'Table':
        raise ValueError('Projected CFE export changed the external table declaration: '+path)
    table=root[0]
    fields=table.findall(Q+'ChildObjects/'+Q+'Field')
    if len(fields)!=len(proof.fields):
        raise ValueError('Projected CFE export changed the external table fields: '+path)
    restore_registration(table,proof.table,'Table')
    for node,registration in zip(fields,proof.fields):
        restore_registration(node,registration,'Field')
    return path,xml_namespaces.render(root,source,scopes).encode('utf-8')
