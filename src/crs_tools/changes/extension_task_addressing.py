"""Verify and project dimension references of inline Task addressing attributes."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from xml.sax.saxutils import escape

from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD as Q, XR
from crs_tools.changes import extension_data
from crs_tools.changes.extension_registration import ADDRESSING_STATE as STATE_ID
from crs_tools.metadata import native_features
from crs_tools.metadata import native_inline
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_object_reader
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


FIELD='AddressingDimension'
MAIN_ADDRESSING_COMPANIONS=('00000227-1e30-7047-2702-000000000000',native.ZERO)


@dataclass(frozen=True)
class NativeDimension:
    name: str
    binding: str | None
    active: bool
    slot: native.Atom
    common: list


def native_rows(documents,owner):
    native_object_reader.declaration_assignment_fields(documents,owner,'Task')
    body,=documents
    collection=native_object_profiles.layout('Task')['structured_collections']['AddressingAttribute']['collection_id']
    groups=[row for row in body[3:] if isinstance(row,list) and len(row)>=2
            and native_object_reader.plain_token(row[0],collection)]
    if len(groups)!=1:
        raise ValueError('Missing Task addressing attribute collection: '+owner)
    group,=groups
    if not native_object_reader.plain_token(group[1],str(len(group)-2)):
        raise ValueError('Invalid Task addressing attribute count: '+owner)
    result={}
    for wrapper in group[2:]:
        try:
            row=wrapper[0]
            descriptor=row[1]
            common=descriptor[1][1]
            identity=native_identity.common_identity_uuid(common)
            slot=row[3]
            valid=(len(wrapper)==2 and len(row)==6 and native_object_reader.plain_token(row[0],'4')
                   and native_object_reader.plain_token(descriptor[0],'27') and identity
                   and isinstance(common[2],native.Atom) and common[2].quoted
                   and native_object_reader.plain_token(slot))
        except (TypeError,IndexError):
            valid=False
        if not valid or identity in result:
            raise ValueError('Invalid native Task addressing attribute: '+owner)
        binding=native_identity.extension_registration_target(common)
        value=native.val(slot)
        if value!=native.ZERO:
            native_identity.identifier(value)
        if binding not in (None,native.ZERO):
            from crs_tools.changes.extension_registration import registration_flags

            flags=registration_flags(common)
            state=flags.get(STATE_ID) if flags is not None else 'invalid'
            if state not in (None,'3') or state is None and value!=native.ZERO:
                raise ValueError('Invalid adopted addressing dimension state: '+identity)
            active=state=='3'
        elif len(common)==9 and native_object_reader.plain_token(common[5],'0'):
            binding=None
            active=True
        else:
            raise ValueError('Invalid Task addressing attribute belonging: '+identity)
        result[identity]=NativeDimension(native.val(common[2]),binding,active,slot,common)
    return result


def inherited_companion_atoms(documents,owner):
    """Return the main Task header slots cleared for standalone CFE compilation."""
    atoms=documents[0][1][native_object_reader.TASK_ADDRESSING_COMPANION_SLOTS]
    allowed=((native.ZERO,native.ZERO),MAIN_ADDRESSING_COMPANIONS)
    if not all(native_object_reader.plain_token(atom) for atom in atoms) or tuple(map(native.val,atoms)) not in allowed:
        raise ValueError('Unsupported inherited Task addressing companions: '+owner)
    return atoms


def project_inherited(documents,owner,rows):
    """Use the native CFE placeholders for properties inherited from the main task."""
    for atom in inherited_companion_atoms(documents,owner):
        atom.value=native.ZERO
    rule=native_object_profiles.layout('Task')['structured_collections']['AddressingAttribute']
    for entry in native_inline.entries(documents[0],rule):
        dimension=rows[native_features.data_entry_uuid(entry,'AddressingAttribute',rule)]
        pattern=native_features.attribute_pattern(entry)
        descriptor=entry[0][1]
        if len(descriptor)!=23 or not isinstance(descriptor[19],list):
            raise ValueError('Unsupported inherited Task addressing attribute: '+dimension.name)
        pattern[1:]=[[native.atom('S',quoted=True),native.atom(10),native.atom(1)]]
        descriptor[19]=[native.atom('S',quoted=True),native.atom('',quoted=True)]
        dimension.slot.value=native.ZERO


def xml_rows(node):
    result={}
    for child in node.findall(Q+'ChildObjects/'+Q+'AddressingAttribute'):
        identity=native_identity.identifier(child.get('uuid',''))
        props=child.find(Q+'Properties')
        flags=[entry for entry in child.findall(Q+'InternalInfo/'+XR+'PropertyState')
               if entry.findtext(XR+'Property')==FIELD]
        fields=props.findall(Q+FIELD) if props is not None else []
        if (props is None or identity in result or len(fields)>1 or any(field.attrib or len(field) for field in fields)
                or len(flags)>1 or any(flag.findtext(XR+'State')!='Extended' for flag in flags)):
            raise ValueError('Invalid XML Task addressing attribute: '+identity)
        binding=props.findtext(Q+'ExtendedConfigurationObject')
        belonging=props.findtext(Q+'ObjectBelonging')
        adopted=belonging=='Adopted'
        declared=(fields[0].text or '') if fields else ''
        if (belonging not in (None,'Own','Adopted') or adopted!=bool(binding)
                or adopted and declared and not flags or not adopted and flags):
            raise ValueError('Invalid XML addressing dimension state: '+identity)
        name=props.findtext(Q+'Name')
        if not name:
            raise ValueError('Missing XML addressing attribute name: '+identity)
        result[identity]=(name,binding,(bool(flags) if adopted else True),declared,child,fields,flags)
    return result


def xml_projection(node):
    return {oid:row[:4] for oid,row in xml_rows(node).items() if row[2] and (row[1] or row[3])}


def native_projection(documents,owner):
    return {oid:(row.name,row.binding,native.val(row.slot)) for oid,row in native_rows(documents,owner).items()
            if row.active and (row.binding is not None or native.val(row.slot)!=native.ZERO)}


def set_dimensions(documents,owner,values):
    from crs_tools.changes.extension_registration import update_states

    rows=native_rows(documents,owner)
    for oid,(name,binding,value) in values.items():
        row=rows.get(oid)
        if row is None or (row.name,row.binding)!=(name,binding):
            raise ValueError('Compiled CFE changed an addressing attribute identity: '+oid)
        row.slot.value=value if value is not None else native.ZERO
        if binding is not None:
            update_states(row.common,{STATE_ID:3 if value is not None else None})


def resolved_dimensions(record,inventory):
    result={}
    for oid,(name,binding,_,declared) in xml_projection(record['node']).items():
        identity=native.ZERO
        if declared:
            register,sep,dimension=declared.partition('.Dimension.')
            matches=[row for row in inventory.values() if row['kind']=='InformationRegister'
                     and row['parent_id']==record['parent_id'] and register=='InformationRegister.'+row['name']]
            if not sep or len(matches)!=1:
                raise ValueError('AddressingDimension must reference an information register dimension: '+oid)
            target,=matches
            configured=record['node'].findtext(Q+'Properties/'+Q+'Addressing')
            if configured and configured!=register:
                raise ValueError('AddressingDimension does not belong to the assigned register: '+oid)
            identity=compiled_graph.named_features(target).get(((Q+'Dimension',dimension),))
            if identity is None:
                raise ValueError('AddressingDimension is absent from the assigned register: '+oid)
        result[oid]=(name,binding,identity)
    return result


def verify(record,index,body):
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    owner=record['id']
    rows=native_rows(documents,owner)
    xml=xml_rows(record['node'])
    if list(rows)!=list(xml) or any((row.name,row.binding,row.active)!=xml[oid][:3] for oid,row in rows.items()):
        raise ValueError('Task addressing attribute registration differs from its XML: '+owner)
    expected=resolved_dimensions(record,index.inventory)
    if native_projection(documents,owner)!=expected:
        raise ValueError('Task addressing dimensions differ from their registered declarations: '+owner)
    for oid,(_,_,value) in expected.items():
        if value!=native.ZERO:
            register=index.owner_for_feature(value)
            if register is None or index.inventory[register]['kind']!='InformationRegister':
                raise ValueError('Unverified native addressing dimension: '+oid)
            dimension=xml[oid][3].partition('.Dimension.')[2]
            native_identity.common_identity(native.Parser(index.image[register].decode('utf-8-sig')).documents(),value,dimension)
    return expected


def project_xml(raw,owner,selected):
    root,_,node=extension_data.declaration(raw,owner,'Task',None)
    edits={}
    for oid,(_,binding,_,_,child,fields,flags) in xml_rows(node).items():
        if oid not in selected:
            continue
        if fields:
            field,=fields
            edits[field]=b'' if binding else b'<AddressingDimension/>'
        if flags:
            flag,=flags
            info=child.find(Q+'InternalInfo')
            edits[info if len(info)==1 else flag]=None if len(info)==1 else b''
    spans=xml_compare.element_spans(raw,root,edits)
    for element,(start,end) in sorted(spans.items(),key=lambda item:item[1],reverse=True):
        value=edits[element]
        if value is None:
            opening=xml_compare.XML_START_TAG.match(raw,start).end()
            value=raw[start:opening-1]+b'/>'
        raw=raw[:start]+value+raw[end:]
    return raw


def restore_xml(files,rows,raw,owner,values):
    from crs_tools.changes.extension_registration import insert_xml

    root,_,node=extension_data.declaration(raw,owner,'Task',None)
    children=xml_rows(node)
    names={}
    needed={identity for _,_,identity in values.values()}-{native.ZERO}
    markers=tuple(identity.encode('ascii') for identity in needed)
    register_paths=[(oid,path) for oid,row in rows.items() if row['disposition']=='supported'
                    for path in row['outputs'] if PurePosixPath(path).parent.as_posix()=='InformationRegisters'
                    and path.endswith('.xml')]
    for oid,path in register_paths:
        source=files[path]
        if not any(marker in source for marker in markers):
            continue
        name=PurePosixPath(path).stem
        _,_,registered=extension_data.declaration(source,oid,'InformationRegister',name)
        for chain,feature in compiled_graph.named_features({'node':registered}).items():
            if feature in needed and len(chain)==1 and chain[0][0]==Q+'Dimension':
                if feature in names:
                    raise ValueError('Duplicate dimension UUID in projected CFE export: '+feature)
                names[feature]=f'InformationRegister.{name}.Dimension.{chain[0][1]}'
    edits={}
    inserts={}
    prefixes={}
    for oid,(name,binding,identity) in values.items():
        observed=children.get(oid)
        if observed is None or observed[:2]!=(name,binding) or observed[3] or observed[6]:
            raise ValueError('Projected CFE export changed an addressing attribute: '+oid)
        _,_,_,_,child,fields,_=observed
        if identity!=native.ZERO and identity not in names:
            raise ValueError('Projected CFE export omitted the assigned dimension: '+identity)
        label=names.get(identity,'')
        value=f'<AddressingDimension>{escape(label)}</AddressingDimension>'.encode('utf-8')
        if fields:
            edits[fields[0]]=value
        else:
            inserts[child.find(Q+'Properties')]=value
        if binding is not None:
            flag=(f'<xr:PropertyState xmlns:xr="{xml_namespaces.READABLE}"><xr:Property>{FIELD}</xr:Property>'
                  '<xr:State>Extended</xr:State></xr:PropertyState>').encode('utf-8')
            info=child.find(Q+'InternalInfo')
            if info is not None:
                inserts[info]=flag
            else:
                prefixes[child.find(Q+'Properties')]=b'<InternalInfo>'+flag+b'</InternalInfo>'
    spans=xml_compare.element_spans(raw,root,edits.keys()|inserts.keys())
    operations=[]
    for element,(start,end) in spans.items():
        if element in inserts:
            value=insert_xml(raw[start:end],0,end-start,inserts[element],owner)
        else:
            value=edits[element]
        operations.append((start,end,prefixes.get(element,b'')+value))
    for start,end,value in sorted(operations,reverse=True):
        raw=raw[:start]+value+raw[end:]
    return raw
