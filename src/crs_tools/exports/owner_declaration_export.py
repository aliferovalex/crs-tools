"""Recover Catalog and Document declaration properties omitted by ibcmd-rs."""

import re
from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.metadata import compiled_graph
from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.metadata import native_tabular
from crs_tools.compiler import owner_type_links
from crs_tools.formats import xml_namespaces
from crs_tools.formats.native_metadata import splice


PROFILES = {
    'Catalog': ('Catalogs', '57', 61, 46),
    'Document': ('Documents', '40', 53, 38),
}
DIRECT_ATTRIBUTES = {
    'Catalog': (6, 'cf4abea7-37b2-11d4-940f-008048da11f9', 8),
    'Document': (5, '45e46cbc-3e24-4165-8b7b-cc98a6f80211', 7),
}
PRESENTATIONS = (
    'ObjectPresentation', 'ExtendedObjectPresentation', 'ListPresentation',
    'ExtendedListPresentation', 'Explanation',
)
INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')
CORE = '{' + xml_namespaces.CORE + '}'
XR = compiled_graph.XR
Q = export_coverage.Q
ATTRIBUTE_FIELDS = ('Synonym', 'Format', 'ToolTip', 'EditFormat')
SECTION_FIELDS = ('Synonym', 'ToolTip')


def needs_whole_owner(owner):
    """Whole-owner compilation is needed when overlay could discard a property."""
    if owner.tag.removeprefix(Q) not in PROFILES:
        return False
    children = Q+'ChildObjects/'
    props = Q+'Properties/'
    sections = owner.findall(children+Q+'TabularSection')
    attribute_nodes = tuple(owner_type_links.inline_attributes(owner))
    if any(owner_type_links.extended_item(attribute.findtext(props+Q+owner_type_links.PROPERTY+'/'+XR+'LinkItem'))
           for attribute in attribute_nodes):
        return True
    fields = owner.findall(props+Q+'Synonym')
    for attribute in attribute_nodes:
        fields.extend(field for name in ATTRIBUTE_FIELDS for field in attribute.findall(props+Q+name))
    for section in sections:
        fields.extend(field for name in SECTION_FIELDS for field in section.findall(props+Q+name))
    for field in fields:
        languages = [node.text for node in field.findall(CORE+'item/'+CORE+'lang')]
        if len(set(languages)) < len(languages):
            return True
    return False


def pairs(node):
    if not isinstance(node, list) or not node or len(node) % 2 != 1:
        raise ValueError('Invalid native presentation list')
    count = node[0]
    if (not isinstance(count, native.Atom) or count.quoted or count.value != str((len(node) - 1) // 2)
            or any(not isinstance(item, native.Atom) or not item.quoted or INVALID_XML.search(item.value)
                   for item in node[1:])):
        raise ValueError('Invalid native presentation entries')
    return tuple((left.value, right.value) for left, right in zip(node[1::2], node[2::2]))


def first_entries(entries):
    unique = {}
    for language, value in entries:
        unique.setdefault(language, value)
    return tuple(unique.items())


def owner_parts(text, oid, kind):
    _, code, size, _ = PROFILES[kind]
    docs = native.Parser(text).documents()
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) < 2
            or native.render(docs[0][0]) != '1'):
        return None
    header = docs[0][1]
    if not isinstance(header, list) or len(header) != size or native.render(header[0]) != code:
        return None
    common = native_identity.common_identity(docs, oid)
    return docs[0], header, common


def inline_identity(common, kind):
    oid = native_identity.common_identity_uuid(common)
    if (oid is None or len(common) != 9 or native.render(common[0]) != '3'
            or oid == native.ZERO or str(UUID(oid)) != oid
            or not isinstance(common[2], native.Atom) or not common[2].quoted):
        raise ValueError('Invalid native inline identity')
    return kind, oid, native.val(common[2])


def attribute_presentation_slots(common, payload):
    return {'Synonym': (common,3), 'Format': (payload,3), 'ToolTip': (payload,4), 'EditFormat': (payload,18)}


def attribute_fields(entries, chain, code, size):
    for entry in entries:
        try:
            owner, tail = entry
            payload = owner[1]
            detail = payload[1]
            common = detail[1]
            if (len(owner) != size or native.render(owner[0]) != code or native.render(tail) != '0'
                    or len(payload) != 23 or native.render(payload[0]) != '27'
                    or len(detail) != 3 or native.render(detail[0]) != '2'):
                continue
            identity = inline_identity(common, 'Attribute')
        except (IndexError, TypeError, ValueError):
            continue
        fields = {field:row[slot] for field,(row,slot) in attribute_presentation_slots(common,payload).items()}
        fields['LinkByType']=payload[15]
        yield (*chain, identity), fields


def inline_fields(body, kind, chain):
    index, collection_id, wrapper_size = DIRECT_ATTRIBUTES[kind]
    if len(body) > index:
        direct = body[index]
        if (isinstance(direct, list) and len(direct) >= 2
                and native.render(direct[0]) == collection_id
                and native.render(direct[1]) == str(len(direct) - 2)):
            yield from attribute_fields(direct[2:], chain, '6', wrapper_size)
    try:
        sections = native_tabular.collection(body, kind)
    except (IndexError, TypeError, ValueError):
        return
    for section in sections:
        try:
            common = native_tabular.common(section)
            identity = inline_identity(common, 'TabularSection')
        except (IndexError, TypeError, ValueError):
            continue
        location = (*chain, identity)
        yield location, {'Synonym': common[3], 'ToolTip': section[0][1][8]}
        try:
            attributes = native_tabular.attributes(section)
        except (IndexError, TypeError, ValueError):
            continue
        yield from attribute_fields(attributes, location, '8', 5)


def native_fields(owner, oid, kind):
    body, header, common = owner
    offset = PROFILES[kind][3]
    location = ((kind, oid, native.val(common[2])),)
    yield location, {'Synonym': common[3], **dict(zip(PRESENTATIONS, header[offset:]))}
    yield from inline_fields(body, kind, location)


def project_link(slot):
    """Change only the terminal value and leave path resolution to the compiler."""
    try:
        _, item, number = owner_type_links.native_shape(slot)
    except ValueError:
        return None
    if number > owner_type_links.PROJECTED_ITEM:
        return (item.start, item.end, str(owner_type_links.PROJECTED_ITEM)), str(number)


def project(raw, oid, kind):
    text = raw.decode('utf-8-sig')
    owner = owner_parts(text, oid, kind)
    if owner is None:
        return None
    name = native.val(owner[2][2])
    if not re.fullmatch(r'[^\W\d]\w*', name):
        return None
    edits, restored = [], []
    for location, fields in native_fields(owner, oid, kind):
        for field, slot in fields.items():
            if field == owner_type_links.PROPERTY:
                replacement = project_link(slot)
                if replacement is not None:
                    span, original = replacement
                    edits.append(span)
                    restored.append((location, field, original))
                continue
            try:
                entries = pairs(slot)
            except ValueError:
                continue
            unique = first_entries(entries)
            if len(entries) != len(unique):
                values = [native.atom(len(unique))]
                values.extend(native.atom(value, True) for entry in unique for value in entry)
                edits.append((slot.start, slot.end, native.render(values)))
                restored.append((location, field, entries))
    if not edits:
        return None
    return splice(raw, text, edits), (oid, name, kind, restored)


def xml_pairs(field):
    entries = []
    for item in field:
        if (item.tag != CORE + 'item' or [node.tag for node in item] != [CORE + 'lang', CORE + 'content']
                or any(len(node) for node in item)):
            raise ValueError('Invalid XML presentation entries')
        entries.append(tuple(node.text or '' for node in item))
    return tuple(entries)


def assemble_bundle(output, path, declared, proof):
    from crs_tools.exports.export_files import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered declaration differs from expected path')
    text = output_bytes(output, path).decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    oid, name, kind, restored = proof
    owner = export_coverage.declaration_node(root, oid, kind, name)
    for location, property_name, entries in restored:
        node = owner
        for child_kind, child_id, child_name in location[1:]:
            matches = [child for child in node.findall(Q+'ChildObjects/'+Q+child_kind)
                       if child.get('uuid') == child_id]
            if len(matches) != 1 or matches[0].findtext(Q+'Properties/'+Q+'Name') != child_name:
                raise ValueError('Recovered XML inline identity differs from native declaration')
            node = matches[0]
        fields = node.findall(Q+'Properties/'+Q+property_name)
        if len(fields) != 1:
            raise ValueError('Compiler omitted the projected property')
        field = fields[0]
        if property_name == owner_type_links.PROPERTY:
            data_path, number = owner_type_links.xml_value(field)
            if not data_path or number != owner_type_links.PROJECTED_ITEM:
                raise ValueError('Compiler changed the projected type link')
            field[1].text = entries
            continue
        if xml_pairs(field) != first_entries(entries):
            raise ValueError('Compiler changed the projected localized field')
        field[:] = []
        for language, value in entries:
            item = ET.SubElement(field, CORE+'item')
            ET.SubElement(item, CORE+'lang').text = language
            ET.SubElement(item, CORE+'content').text = value
    return {path: xml_namespaces.render(root, text, scopes).encode('utf-8')}
