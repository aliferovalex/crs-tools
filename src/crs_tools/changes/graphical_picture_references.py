"""Use stock graphical compilation with a temporary standard picture address."""
from dataclasses import dataclass, replace

from crs_tools.exports import graphical_template_export as scheme
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_picture
from crs_tools.metadata.native_resource_references import picture_field_uuid
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


PLACEHOLDER_NAME='StdPicture.Information'
PLACEHOLDER_ID='4b54770b-d069-4c0e-9b17-5cc2a01134d9'
XR=native_picture.XR


@dataclass(frozen=True)
class Picture:
    item_name: str
    item_kind: str
    object_id: str
    reference: str
    transparent: bool


def xml_slots(raw, *, item_ids=None):
    text=raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe graphical resource XML')
    root,_=xml_namespaces.parse(text)
    if root.tag!=scheme.Q+'GraphicalSchema' or len(root.findall(scheme.Q+'Items'))!=1:
        raise ValueError('Expected whole graphical template XML')
    slots={}
    for item in root.find(scheme.Q+'Items'):
        item_id=item.get('id','')
        if item_ids is not None and item_id not in item_ids:
            continue
        values=item.findall(scheme.Q+'Properties/'+scheme.Q+'Picture')
        refs=[ref for value in values for ref in value.findall(XR+'Ref')]
        if not refs or item_ids is None and not any((ref.text or '').startswith('CommonPicture.') for ref in refs):
            continue
        names=item.findall(scheme.Q+'Properties/'+scheme.Q+'Name')
        kind=item.tag.removeprefix(scheme.Q)
        if (item.tag not in (scheme.Q+'Decoration',scheme.Q+'Activity') or not item_id.isdecimal() or item_id in slots
                or len(values)!=1 or len(refs)!=1 or len(names)!=1 or len(names[0])):
            raise ValueError('Unsupported graphical picture owner')
        picture=values[0]
        flags=picture.findall(XR+'LoadTransparent')
        if (picture.attrib or len(picture)!=2 or len(flags)!=1 or any(len(node) or node.attrib for node in picture)
                or flags[0].text not in ('true','false','1','0')):
            raise ValueError('Unsupported graphical picture fields')
        slots[item_id]=names[0].text,kind,refs[0],flags[0].text in ('true','1')
    return root,slots


def project_xml(raw, pictures):
    root,slots=xml_slots(raw)
    proofs,replacements={},{}
    for item_id,(name,kind,ref,transparent) in slots.items():
        label=ref.text or ''
        if not label.startswith('CommonPicture.'):
            continue
        oid=pictures.get(label)
        if oid is None or oid==PLACEHOLDER_ID:
            raise ValueError('Graphical picture has no verified declaration: '+label)
        proofs[item_id]=Picture(name,kind,oid,label,transparent)
        replacements[ref]=PLACEHOLDER_NAME
    return xml_metadata_references.replace_values(raw,root,replacements),proofs


def project_native(raw, pictures):
    layout=scheme.native_slots(raw,pictures=True)
    if layout is None:
        return raw,{}
    text,slots=layout
    proofs,patches={},[]
    for item_id,(name,kind,_,field) in slots.items():
        reference=picture_field_uuid(field)
        if reference is None or reference[0] not in pictures:
            continue
        oid,token=reference
        if oid==PLACEHOLDER_ID:
            raise ValueError('Native template picture uses the temporary platform address')
        proofs[item_id]=Picture(name,kind,oid,pictures[oid],native.val(field[6])=='1')
        patches.append((token.start,token.end,PLACEHOLDER_ID))
    return splice(raw,text,patches) if patches else raw,proofs


def registered_pictures(raw, records, root, platform):
    """Resolve only pictured UUIDs from the verified extension collection."""
    from crs_tools.metadata import native_identity
    from crs_tools.metadata import metadata_identifiers
    from crs_tools.metadata import native_configuration_reader

    layout=scheme.native_slots(raw,pictures=True)
    if layout is None:
        return {}
    _,slots=layout
    references={reference[0] for _,_,_,field in slots.values()
                if (reference:=picture_field_uuid(field)) is not None}
    documents=native.Parser(records[root].decode('utf-8-sig')).documents()
    members=native_configuration_reader.stored_collections(documents,root,platform,include_extension=True)
    ids=references.intersection(members.get(metadata_identifiers.class_id('CommonPicture'),()))
    pictures={}
    for oid in ids:
        if oid not in records:
            raise ValueError('Missing registered graphical picture declaration: '+oid)
        body=native.Parser(records[oid].decode('utf-8-sig')).documents()
        common=native_identity.common_identity(body,oid)
        name=native.val(common[2])
        pictures[oid]='CommonPicture.'+name
    return pictures


def restore_native(raw, proofs):
    if not proofs:
        return raw
    layout=scheme.native_slots(raw,pictures=True)
    if layout is None:
        raise ValueError('Unsupported compiled graphical picture layout')
    text,slots=layout
    patches=[]
    for item_id,proof in proofs.items():
        slot=slots.get(item_id)
        if slot is None or slot[:2]!=(proof.item_name,proof.item_kind):
            raise ValueError('Compiled graphical picture owner changed')
        field=slot[3]
        reference=picture_field_uuid(field)
        if (reference is None or reference[0]!=PLACEHOLDER_ID
                or (native.val(field[6])=='1')!=proof.transparent):
            raise ValueError('Compiled graphical picture changed its temporary address or flags')
        token=reference[1]
        patches.append((token.start,token.end,proof.object_id))
    return splice(raw,text,patches)


def retarget_native(raw, replacements):
    """Replace only the verified UUID fields of named pictures."""
    pictures={oid:name for oid,(_,name) in replacements.items() if name.startswith('CommonPicture.')}
    if not pictures:
        return raw,{}
    projected,proofs=project_native(raw,pictures)
    if not proofs:
        return raw,{}
    updated={item:replace(proof,object_id=replacements[proof.object_id][0]) for item,proof in proofs.items()}
    return (restore_native(projected,updated),
            {proof.object_id:updated[item].object_id for item,proof in proofs.items()})


def verify_retarget(before, after, replacements):
    """Prove that a retained graphical resource only changes named picture UUIDs."""
    expected,pairs=retarget_native(before,replacements)
    if pairs and expected!=after:
        raise ValueError('Graphical resource differs beyond its verified picture UUID substitutions')
    return pairs


def project_renamed_refs(raw, original, target, names, renamed_pictures):
    """Apply verified readable picture renames to retained graphical items."""
    _,proofs=project_native(raw,renamed_pictures)
    if not proofs:
        return target
    _,before=xml_slots(original)
    root,after=xml_slots(target)
    edits={}
    for item_id,proof in proofs.items():
        slot=before.get(item_id)
        if slot is None or (slot[0],slot[1],slot[2].text,slot[3])!=(
                proof.item_name,proof.item_kind,proof.reference,proof.transparent):
            raise ValueError('Stored graphical picture differs from its verified export')
        current=after.get(item_id)
        if current is None or (current[0],current[1],current[2].text)!=(
                proof.item_name,proof.item_kind,proof.reference):
            continue
        replacement=names.change(proof.reference,{proof.object_id})
        if replacement is not None:
            edits[current[2]]=replacement
    return xml_metadata_references.replace_values(target,root,edits)


def restore_xml(raw, proofs):
    root,slots=xml_slots(raw,item_ids=proofs.keys())
    replacements={}
    for item_id,proof in proofs.items():
        slot=slots.get(item_id)
        if slot is None or (slot[0],slot[1],slot[2].text,slot[3])!=(
                proof.item_name,proof.item_kind,PLACEHOLDER_NAME,proof.transparent):
            raise ValueError('Exported graphical picture changed its temporary address or owner')
        replacements[slot[2]]=proof.reference
    return xml_metadata_references.replace_values(raw,root,replacements)
