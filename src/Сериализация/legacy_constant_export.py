"""Recover witnessed constant declarations through ibcmd-rs projections."""

import re
from dataclasses import dataclass
from uuid import UUID, uuid5
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import export_coverage
import metadata_type_references
import native_metadata as native
import native_object_reader
import native_type_set_export
import xml_compare
import xml_namespaces
import xml_type_text
from native_collections import splice, upgrade_legacy_common


CATEGORIES = ('Manager', 'ValueManager', 'ValueKey')


@dataclass(frozen=True)
class CompositeTypeProof:
    primitive: str
    removed: tuple
    full_pattern: str = ''
    references: tuple = ()


def shape(node, length, marker):
    return isinstance(node, list) and len(node) == length and literal(node[0], marker)


def literal(node, value):
    return isinstance(node, native.Atom) and not node.quoted and node.value == value


def legacy_parts(body, oid):
    if not shape(body, 3, '1') or not literal(body[2], '0'):
        return None
    header = body[1]
    if not shape(header, 12, '14') or not literal(header[-1], '0'):
        return None
    detail = header[1]
    if not shape(detail, 23, '27') or not shape(detail[1], 3, '2'):
        return None
    common = detail[1][1]
    links = detail[14]
    if (not shape(common, 7, '1') or not shape(common[1], 3, '0')
            or not literal(common[1][1], '0') or not literal(common[1][2], oid)
            or not shape(links, 2, '5004') or not literal(links[1], '0')):
        return None
    name = common[2]
    if not isinstance(name, native.Atom) or not name.quoted or not re.fullmatch(r'[^\W\d]\w*', name.value):
        return None
    try:
        identity = UUID(oid)
        stored = [str(UUID(native.val(slot))) for slot in header[2:6]]
        if any(not literal(slot, value) for slot, value in zip(header[2:6], stored)):
            return None
    except (ValueError, TypeError):
        return None
    # Designer derives the absent UUIDs from the constant identity.
    generated = (*stored, str(uuid5(identity, 'typeId')), str(uuid5(identity, 'valueId')))
    if len(set((*generated, oid))) != 7 or native.ZERO in generated:
        return None
    return header, common, links, name.value, generated


def project(raw, oid):
    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    if len(documents) != 1:
        return None
    parts = legacy_parts(documents[0], oid)
    if parts is None:
        return None
    header, common, links, name, generated = parts
    edits = [
        (header[0].start, header[0].end, '16'),
        *upgrade_legacy_common(common),
        (links[0].start, links[0].end, '5006'),
        (header[-1].end, header[-1].end, ',0,' + ','.join(generated[-2:]) + ',0,0'),
    ]
    return splice(raw, text, edits), (oid, name, generated)


def composite_pattern(raw, oid):
    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    if len(documents) != 1 or not shape(documents[0], 3, '1') or not literal(documents[0][-1], '0'):
        return None
    header = documents[0][1]
    if not shape(header, 17, '16') or not shape(header[1], 23, '27'):
        return None
    pattern = native_object_reader.declaration_type_pattern(documents, oid, 'Constant')
    if len(pattern) < 3:
        return None
    name = native_type_set_export.name_of(header[1][1][1], oid)
    generated = tuple(native_type_set_export.type_id(header[slot]) for slot in (2, 3, 4, 5, 13, 14))
    if len(set((*generated, oid))) != 7:
        return None
    return text, pattern, name, generated


def requested_types(raw, oid):
    parsed = composite_pattern(raw, oid)
    return metadata_type_references.type_ids(parsed[1]) if parsed is not None else set()


def project_composite(raw, oid, known_types):
    parsed = composite_pattern(raw, oid)
    if parsed is None:
        return None
    text, pattern, name, generated = parsed
    kept, removed = native_type_set_export.split_alternatives(pattern, known_types)
    if not kept or len(kept)+len(removed)<2:
        return None
    primitives = [metadata_type_references.native_alternative_key(arm) for arm in kept]
    if (len(set(primitives))!=len(primitives)
            or any(native_type_set_export.reference(arm) is not None or primitive not in metadata_type_references.PRIMITIVE_XML_KEYS.values()
                   for arm,primitive in zip(kept,primitives))):
        return None
    projected = native.render([pattern[0], kept[0]])
    full = native.render(pattern) if (len(kept)>1 or any(native_type_set_export.is_direct_reference(alias)
                                                       for _,alias in removed)) else ''
    references = tuple((native_type_set_export.reference(pattern[index+1]),alias) for index,alias in removed) if full else ()
    proof = (oid, name, generated, CompositeTypeProof(primitives[0],tuple(removed),full,references))
    return splice(raw, text, [(pattern.start, pattern.end, projected)]), proof


def project_cfe_constants(records, root, platform, constants):
    bodies = {key: records[key] for key in constants}
    wanted = set().union(*(requested_types(raw, key) for key, raw in bodies.items()))
    names = (native_type_set_export.registered_type_sets(records.__getitem__, root, records.keys(), platform,
                                                         wanted, include_extension=True) if wanted else {})
    if wanted:
        direct_types = native_type_set_export.registered_direct_references(records.__getitem__,root,records.keys(),
                                                                             platform,wanted,include_extension=True)
        if names.keys() & direct_types.keys():
            raise ValueError('Ambiguous native composite type identity')
        names.update(direct_types)
    projections = {}
    for key, raw in bodies.items():
        projection = project_composite(raw, key, names)
        if projection is None:
            raise ValueError('Cannot project CFE constant type: '+key)
        projections[key] = projection
    return projections


def render_projected_types(compiler, configuration_xml, platform, proofs):
    import compiler_type_context

    full_types={key:proof[-1] for key,proof in proofs.items()
                if isinstance(proof[-1],CompositeTypeProof) and proof[-1].full_pattern}
    if not full_types:
        return {}
    context=compiler_type_context.extension_context(configuration_xml,platform,'constant-type-export')
    return compiler_type_context.export_patterns(compiler,context,
        {key:proof.full_pattern for key,proof in full_types.items()},
        dict(reference for proof in full_types.values() for reference in proof.references),platform)


def restore_compiled_type(raw, original, oid, target=None):
    """Return the new body or None when the exact original packed record can be kept."""
    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    original_text = original.decode('utf-8-sig') if original is not None else ''
    baseline = native.Parser(original_text).documents()
    current = native_object_reader.declaration_type_pattern(documents, oid, 'Constant')
    if target is None:
        target = native_object_reader.declaration_type_pattern(baseline, oid, 'Constant')
        replacement = original_text[target.start:target.end]
    else:
        replacement = native.render(target)
    if len(current)!=2 or native.render(current[1]) not in map(native.render,target[1:]):
        raise ValueError('Compiled constant does not contain one verified target type: '+oid)
    current[:] = target
    if baseline and list(map(native.render, documents)) == list(map(native.render, baseline)):
        return None
    return splice(raw, text, [(current.start, current.end, replacement)])


def verify_generated(node, name, generated):
    q, xr = export_coverage.Q, export_coverage.XR
    info = node.find(q + 'InternalInfo')
    if info is None or len(info) != len(CATEGORIES):
        raise ValueError('Recovered constant lacks generated types')
    for offset, (item, category) in enumerate(zip(info, CATEGORIES)):
        if (item.tag != xr + 'GeneratedType' or item.get('category') != category
                or item.get('name') != f'Constant{category}.{name}'
                or (item.findtext(xr + 'TypeId'), item.findtext(xr + 'ValueId'))
                != generated[2 * offset:2 * offset + 2]):
            raise ValueError('Recovered constant changed generated type identities')


def restore_cfe_alternatives(raw, root, scopes, field, removed):
    primitive = field[0]
    start,end = xml_compare.element_spans(raw,root,{primitive})[primitive]
    indent = raw[raw.rfind(b'\n',0,start)+1:start]
    separator = b'' if indent.strip() else (b'\r\n' if b'\r\n' in raw else b'\n')+indent
    bindings = xml_namespaces.context(scopes,field)
    namespaces = '' if bindings.get('v8')==xml_type_text.Q[1:-1] else f' xmlns:v8="{xml_type_text.Q[1:-1]}"'
    if bindings.get('cfg')!=xml_type_text.CONFIG_NAMESPACE:
        namespaces += f' xmlns:cfg="{xml_type_text.CONFIG_NAMESPACE}"'
    items = [raw[start:end]]
    for index,name in removed:
        items.insert(index,f'<v8:TypeSet{namespaces}>{escape(name)}</v8:TypeSet>'.encode())
    return raw[:start]+separator.join(items)+raw[end:]


def restore_full_type(raw, root, field, type_xml, *, group_type_sets):
    type_path=export_coverage.Q+'Properties/'+export_coverage.Q+'Type'
    donor,scopes=xml_namespaces.parse(type_xml.decode('utf-8-sig'))
    source,=donor[0].findall(type_path)
    start,end=xml_compare.element_spans(type_xml,donor,{source})[source]
    left,right=xml_compare.element_spans(raw,root,{field})[field]
    restored=raw[:left]+type_xml[start:end]+raw[right:]
    tree,bindings=xml_namespaces.parse(restored.decode('utf-8-sig'))
    actual,=tree[0].findall(type_path)
    if xml_compare.canonical(source,scopes)!=xml_compare.canonical(actual,bindings):
        raise ValueError('Restored constant type differs from the native type export')
    if group_type_sets:
        children=list(actual)
        grouped=xml_compare.grouped_type_order(actual,children)
        moves={old:new for old,new in zip(children,grouped) if old is not new}
        if moves:
            restored=xml_compare._stage_element_order(restored.decode('utf-8'),tree,moves).encode('utf-8')
    return restored


def assemble_bundle(output, path, declared, proof, *, group_type_sets=True, type_xml=None):
    from native_export_recovery import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered constant output differs from expected path')
    raw = output_bytes(output, path)
    oid, name, generated, *composite = proof
    if composite:
        composition, = composite
        text = raw.decode('utf-8-sig')
        root, scopes = xml_namespaces.parse(text)
        node = export_coverage.declaration_node(root, oid, 'Constant', name)
        fields = node.findall(export_coverage.Q+'Properties/'+export_coverage.Q+'Type')
        if (len(fields) != 1 or not len(fields[0]) or fields[0][0].tag not in xml_compare.TYPE_DECLARATIONS
                or any(child.tag not in xml_compare.TYPE_QUALIFIERS for child in fields[0][1:])):
            raise ValueError('Projected constant is missing its verified primitive type')
        field, = fields
        key = metadata_type_references.type_qname(field[0], scopes)
        if metadata_type_references.PRIMITIVE_XML_KEYS.get(key) != composition.primitive:
            raise ValueError('Projected constant type differs from its native primitive')
        if bool(type_xml)!=bool(composition.full_pattern):
            raise ValueError('Composite constant lacks a verified native type export')
        if type_xml is not None:
            raw = restore_full_type(raw, root, field, type_xml, group_type_sets=group_type_sets)
        elif group_type_sets:
            native_type_set_export.restore_alternatives(field, 1, composition.removed)
            raw = xml_namespaces.render(root, text, scopes).encode('utf-8')
        else:
            raw = restore_cfe_alternatives(raw, root, scopes, field, composition.removed)
    else:
        node = export_coverage.declaration_node(ET.fromstring(raw), oid, 'Constant', name)
    verify_generated(node, name, generated)
    return {path: raw}
