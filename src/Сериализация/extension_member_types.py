"""Checked and extended Type values of adopted fields stored inside one owner."""
import compiled_graph
import configuration_export
import extension_adopted_type as types
import native_metadata as native
import native_features
import native_object_profiles
import native_object_reader
import native_tabular
import platform_profiles
import xml_compare


Q = configuration_export.Q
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
            key=compiled_graph.identifier(table.get('uuid',''))
            rows.extend((key,field) for field in table.findall(children+attributes))
    result={}
    for table,field in rows:
        if field.findtext(PROPERTIES+Q+'ObjectBelonging')!='Adopted':
            continue
        key=table,compiled_graph.identifier(field.get('uuid',''))
        if key in result:
            raise ValueError('Duplicate adopted inline field identity: '+key[1])
        result[key]=field
    return result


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
    common,pattern=row[0][1][1][1:3]
    if (native_object_reader.common_identity_uuid(common)!=oid or not isinstance(pattern,list)
            or not pattern or native.render(pattern[0])!='"Pattern"'):
        raise ValueError('Unsupported native adopted inline Type field: '+oid)
    return common,pattern


def state(common,pattern,field,scopes,oid,platform):
    registration=types.registration(common)
    checked,addition=types.declaration(field,scopes)
    if (registration.binding!=field.findtext(PROPERTIES+Q+'ExtendedConfigurationObject')
            or registration.checked!=(checked is not None)
            or (registration.addition is None)!=(addition is None)
            or not registration.checked and native.render(pattern)!=types.UNCHECKED_PATTERN):
        raise ValueError('Adopted inline Type state or binding differs from the native field: '+oid)
    if addition is not None and platform_profiles.version_parts(platform)[:3]<(8,3,20):
        raise ValueError('Expanding an adopted inline Type requires platform 8.3.20 or newer')
    return registration


def install(raw,kind,platform,source_scopes,edits,patterns,owner):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    for key,(old,_) in edits.items():
        common,pattern=member(documents,kind,platform,key)
        registration=state(common,pattern,old,source_scopes,key[1],platform)
        checked=patterns.get(owner+key[1]+'Check')
        addition=patterns.get(owner+key[1]+'Extend')
        common[:]=types.apply_patterns(registration,list(registration.header),pattern,checked,addition)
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
