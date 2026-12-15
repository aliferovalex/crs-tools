"""Read native owner form-role profiles."""
import xml_namespaces
import json
from functools import lru_cache
from pathlib import Path
from uuid import UUID

import native_metadata as native

Q='{'+xml_namespaces.MD+'}'


@lru_cache(maxsize=1)
def profiles():
    return json.loads(Path(__file__).with_name('owned_form_properties_851.json').read_text(encoding='utf-8'))


def omitted_properties(kind, body):
    """Return absent form roles only for an exact, verified alternate shape."""
    from native_object_profiles import generated_layouts
    from native_references import matches_generated_shape

    for shape in generated_layouts().get(kind,{}).get('alternate_generated_shapes',()):
        roles=shape.get('omitted_form_roles')
        if roles and matches_generated_shape(body,shape):
            return roles
    return ()


def report_variant_layout(source,target):
    """Recognize the full and compact native Report headers."""
    profile=profiles()['Report']
    group,slot=profile['properties']['AuxiliaryVariantForm']
    for docs in (source,target):
        if (len(docs)!=1 or not isinstance(docs[0],list) or len(docs[0])!=profile['body_size']
                or not isinstance(docs[0][0],native.Atom) or docs[0][0].quoted
                or native.val(docs[0][0])!=profile['body_version'] or not isinstance(docs[0][group],list)):
            return None
    before,after=source[0][group],target[0][group]
    if len(before)!=slot+1 or len(after)!=slot:
        return None
    markers=(before[0],after[0])
    if (not all(isinstance(marker,native.Atom) and not marker.quoted for marker in markers)
            or tuple(native.val(marker) for marker in markers)!=(profile['header_version'],'19')):
        return None
    return before,after,slot


def assignment_atoms(documents, kind, owner, roles):
    """Read scalar references from the verified owner form-role slots."""
    profile = profiles().get(kind)
    if (profile is None or len(documents)!=1 or len(documents[0])!=profile['body_size']
            or native.val(documents[0][0])!=profile['body_version']
            or not isinstance(documents[0][1],list) or not documents[0][1]
            or set(roles)-profile['properties'].keys()):
        raise ValueError('Unsupported native default form owner: '+owner)
    body, = documents
    omitted=omitted_properties(kind,body)
    if native.val(body[1][0])!=profile['header_version'] and not omitted:
        raise ValueError('Unsupported native default form owner: '+owner)
    fields = {}
    for role in roles:
        if role in omitted:
            continue
        group,slot = profile['properties'][role]
        if slot>=len(body[group]):
            raise ValueError('Missing native default form field: '+role+' '+owner)
        field = body[group][slot]
        if not isinstance(field,native.Atom) or field.quoted:
            raise ValueError('Invalid native default form reference: '+role+' '+owner)
        fields[role] = field
    return fields


def rebind_default_forms(raw, kind, owner, changes):
    """Replace scalar references only in the verified owner form-role slots."""
    from native_collections import splice

    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    fields = assignment_atoms(documents,kind,owner,changes)
    if missing:=changes.keys()-fields.keys():
        raise ValueError('Missing native default form field: '+min(missing)+' '+owner)
    edits = []
    for role,(previous,updated) in changes.items():
        field = fields[role]
        if native.val(field)!=previous:
            raise ValueError('Native default form differs from the verified source: '+role+' '+owner)
        edits.append((field.start,field.start+len(previous),updated))
    return splice(raw,text,edits)


def project_settings_storage_for_export(raw, form_names):
    """Keep auxiliary bindings for reconstruction outside the temporary CF."""
    documents = native.Parser(raw.decode('utf-8-sig')).documents()
    profile = profiles()['SettingsStorage']
    if len(documents) != 1 or not isinstance(documents[0], list) or len(documents[0]) != profile['body_size']:
        raise ValueError('Unsupported native settings storage body')
    body = documents[0]
    fields = body[1]
    if (native.val(body[0]) != profile['body_version'] or not isinstance(fields, list)
            or len(fields) != 8 or native.val(fields[0]) != profile['header_version']):
        raise ValueError('Unsupported native settings storage role layout')
    restored = {}
    for role in ('AuxiliarySaveForm', 'AuxiliaryLoadForm'):
        group, slot = profile['properties'][role]
        value = body[group][slot]
        if not isinstance(value, native.Atom) or value.quoted:
            raise ValueError('Invalid native auxiliary form reference')
        oid = str(UUID(native.val(value)))
        if oid != native.ZERO:
            if oid not in form_names:
                raise ValueError('Settings storage auxiliary form is outside its verified collection')
            restored[role] = form_names[oid]
            body[group][slot] = native.atom(native.ZERO)
    return (native.text_bytes(documents), restored) if restored else (raw, restored)


def restore_settings_storage_export(raw, roles):
    if not roles:
        return raw
    text = raw.decode('utf-8-sig')
    tree, scopes = xml_namespaces.parse(text)
    properties = tree[0].find(Q + 'Properties')
    if properties is None:
        raise ValueError('Scoped settings storage export lacks properties')
    for role, name in roles.items():
        field = properties.find(Q + role)
        if field is None or field.attrib or len(field) or (field.text or '').strip():
            raise ValueError('Scoped settings storage export differs at ' + role)
        field.text = name
    return xml_namespaces.render(tree, text, scopes).encode('utf-8')
