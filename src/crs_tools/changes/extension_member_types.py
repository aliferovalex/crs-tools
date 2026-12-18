"""Checked and extended Type values of adopted fields stored inside one owner."""
from xml.etree import ElementTree as ET

from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.changes import extension_adopted_type as types
from crs_tools.changes import metadata_type_references
from crs_tools.metadata import metadata_type_sets
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_features
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_tabular
from crs_tools.runtime import platform_profiles
from crs_tools.changes import xml_compare


PROPERTIES = Q+'Properties/'
OWNERS = frozenset(('BusinessProcess','Catalog','DataProcessor','Document','ExchangePlan','Report','Task'))


def adopted_fields(owner):
    """Use table identity and field identity together for column membership."""
    if owner.findtext(PROPERTIES+Q+'ObjectBelonging')!='Adopted':
        return {}
    children=Q+'ChildObjects/'
    attributes=Q+'Attribute'
    rows=[(None,field) for field in owner.findall(children+attributes)]
    for table in owner.findall(children+Q+'TabularSection'):
        if table.findtext(PROPERTIES+Q+'ObjectBelonging')=='Adopted':
            key=native_identity.identifier(table.get('uuid',''))
            rows.extend((key,field) for field in table.findall(children+attributes))
    result={}
    for table,field in rows:
        if field.findtext(PROPERTIES+Q+'ObjectBelonging')!='Adopted':
            continue
        key=table,native_identity.identifier(field.get('uuid',''))
        if key in result:
            raise ValueError('Duplicate adopted inline field identity: '+key[1])
        result[key]=field
    return result


def explicit_types(owner):
    return {key:field for key,field in adopted_fields(owner).items()
            if field.find(PROPERTIES+Q+'Type') is not None or types.state_nodes(field)}


def verify_type_expansion(addition,platform):
    if addition is not None and platform_profiles.version_parts(platform)[:3]<(8,3,20):
        raise ValueError('Expanding an adopted inline Type requires platform 8.3.20 or newer')


def pattern_declarations(owner,fields,scopes,platform):
    """Share the checked and added compiler inputs for first adoption and later edits."""
    declarations={}
    for (_,oid),node in fields.items():
        checked,addition=types.declaration(node,scopes)
        verify_type_expansion(addition,platform)
        for suffix,value in (('Check',checked),('Extend',addition)):
            if value is not None:
                field=ET.Element(Q+'Type')
                field.extend(value)
                declarations[owner+oid+suffix]=field,scopes
    return declarations


def verify_added_type_ids(patterns,inventory,main_cf):
    """Verify added reference types independently of the compiler round trip."""
    wanted={type_id for key,pattern in patterns.items() if key.endswith('Extend')
            for type_id in metadata_type_references.type_ids(pattern)}
    wanted.difference_update(metadata_type_sets.profile().values())
    if wanted:
        wanted.difference_update(type_id for record in inventory().values()
                                 for type_id in compiled_graph.generated_type_aliases(record).values())
    wanted.difference_update(main_cf.reference_type_ids(wanted))
    if wanted:
        raise ValueError('Adopted inline Type ExtendValue contains an unverified TypeId: '+min(wanted))


def changes(before, after):
    """Select existing adopted fields whose Type changes without changing binding."""
    (_,source_scopes,source),(_,target_scopes,target)=before,after
    binding=PROPERTIES+Q+'ExtendedConfigurationObject'
    if not source.findtext(binding) or source.findtext(binding)!=target.findtext(binding):
        return {}
    left,right=adopted_fields(source),adopted_fields(target)
    return {key:(left[key],right[key]) for key in left
            if key in right and types.changed(left[key],right[key],source_scopes,target_scopes)}


def replace_nodes(raw,root,replacements):
    spans=xml_compare.element_spans(raw,root,replacements)
    for node,(start,end) in sorted(spans.items(),key=lambda entry:entry[1],reverse=True):
        raw=raw[:start]+replacements[node]+raw[end:]
    return raw


def compiler_view(source, target, before, after, edits):
    """Keep the original complete attribute while compiling other edits."""
    spans=xml_compare.element_spans(source,before[0],{old for old,_ in edits.values()})
    return replace_nodes(target,after[0],{new:source[slice(*spans[old])] for old,new in edits.values()})


def member(documents,kind,platform,key):
    body,=documents
    table,oid=key
    if table is None:
        slot=native_object_profiles.layout(kind,platform)['inline_collections']['Attribute']['slot']
        rows=body[slot][2:]
    else:
        section,=(entry for entry in native_tabular.collection(body,kind)
                  if native.val(native_tabular.common(entry)[1][2])==table)
        rows=native_tabular.attributes(section)
    row,=(entry for entry in rows if native_features.attribute_id(entry)==oid)
    common=row[0][1][1][1]
    if native_identity.common_identity_uuid(common)!=oid:
        raise ValueError('Unsupported native adopted inline Type field: '+oid)
    return common,native_features.attribute_pattern(row)


def state(common,pattern,field,scopes,oid,platform):
    registration=types.registration(common)
    checked,addition=types.declaration(field,scopes)
    if (registration.binding!=field.findtext(PROPERTIES+Q+'ExtendedConfigurationObject')
            or registration.checked!=(checked is not None)
            or (registration.addition is None)!=(addition is None)
            or registration.addition is not None and not registration.checked
            and native.render(pattern)!=types.UNCHECKED_PATTERN):
        raise ValueError('Adopted inline Type state or binding differs from the native field: '+oid)
    verify_type_expansion(addition,platform)
    return registration


def apply_patterns(common,pattern,registration,checked,addition):
    if checked is None and addition is not None:
        pattern[:]=native.Parser(types.UNCHECKED_PATTERN).documents()[0]
    common[:]=types.apply_patterns(registration,list(registration.header),pattern,checked,addition)


def install(raw,kind,platform,source_scopes,edits,patterns,owner):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    for key,(old,_) in edits.items():
        common,pattern=member(documents,kind,platform,key)
        registration=state(common,pattern,old,source_scopes,key[1],platform)
        checked=patterns.get(owner+key[1]+'Check')
        addition=patterns.get(owner+key[1]+'Extend')
        apply_patterns(common,pattern,registration,checked,addition)
    return native.text_bytes(documents)


def install_first(raw,kind,platform,fields,patterns,owner):
    """Set explicit Type states after the original fields and their main bindings are verified."""
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    for key,field in fields.items():
        common,pattern=member(documents,kind,platform,key)
        registration=types.registration(common)
        if (registration.binding!=field.findtext(PROPERTIES+Q+'ExtendedConfigurationObject')
                or registration.checked or registration.addition is not None):
            raise ValueError('Invalid native inline Type state before first adoption: '+key[1])
        checked=patterns.get(owner+key[1]+'Check')
        addition=patterns.get(owner+key[1]+'Extend')
        if checked is not None and native.render(checked)!=native.render(pattern):
            raise ValueError('Adopted inline Type CheckValue differs from the main CF: '+key[1])
        apply_patterns(common,pattern,registration,checked,addition)
    return native.text_bytes(documents)


def mask_verified_edit(xml_bodies,native_bodies,kind,platform,declarations,edits):
    """Mask only verified Type fields on both sides before body comparison."""
    results=[]
    for side,(raw,body,(root,scopes,_)) in enumerate(zip(xml_bodies,native_bodies,declarations)):
        documents=native.Parser(body.decode('utf-8-sig')).documents()
        remove={}
        for key,pair in edits.items():
            field=pair[side]
            common,pattern=member(documents,kind,platform,key)
            registration=state(common,pattern,field,scopes,key[1],platform)
            common[:]=registration.header
            pattern[:]=native.Parser(types.UNCHECKED_PATTERN).documents()[0]
            type_field=field.find(PROPERTIES+Q+'Type')
            if type_field is not None:
                remove[type_field]=b''
            states=types.state_nodes(field)
            internal=field.find(Q+'InternalInfo')
            if (internal is not None and len(internal)==len(states) and not internal.attrib
                    and not (internal.text or '').strip() and all(not (node.tail or '').strip() for node in states)):
                remove[internal]=b''
            else:
                remove.update(dict.fromkeys(states,b''))
        results.append((replace_nodes(raw,root,remove),native.text_bytes(documents)))
    return results
