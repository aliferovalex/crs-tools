"""Export revision-33 exchange plans without changing the original CF."""

from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata.native_collections import upgrade_legacy_common
from crs_tools.exports.owner_declaration_export import PRESENTATIONS


Q, XR = export_coverage.Q, export_coverage.XR
ATTRIBUTES = '1a1b4fea-e093-470d-94ff-1d2f16cda2ab'
CATEGORIES = ('Object', 'Ref', 'Selection', 'List', 'Manager')


def shape(node, size, marker):
    return isinstance(node, list) and len(node) == size and native.render(node[0]) == marker


def identity(node):
    value = native.render(node)
    if str(UUID(value)) != value or value == native.ZERO:
        raise ValueError('Invalid native exchange plan UUID')
    return value


def legacy_identity(common):
    if not shape(common, 7, '1'):
        raise ValueError('Unsupported common exchange plan declaration')
    oid = native_identity.common_identity_uuid(common)
    name = common[2]
    if (oid is None or oid == native.ZERO or str(UUID(oid)) != oid
            or not isinstance(name, native.Atom) or not name.quoted or not name.value.isidentifier()):
        raise ValueError('Invalid exchange plan metadata identity')
    return oid, name.value


def legacy_header(body):
    if shape(body, 8, '1') and native.render(body[2]) == '5' and shape(body[1], 46, '33'):
        return body[1]


def owner_fields(text, oid, *, allow_current=False):
    docs = native.Parser(text).documents()
    if len(docs) != 1 or not shape(docs[0], 8, '1') or native.render(docs[0][2]) != '5':
        raise ValueError('Unsupported native exchange plan declaration')
    header = docs[0][1]
    common = header[12] if isinstance(header, list) and len(header) > 12 else None
    if legacy_header(docs[0]) is not None:
        actual, name = legacy_identity(common)
    elif (allow_current and (shape(header, 50, '36') or shape(header, 51, '37') and native.render(header[50])=='1')
          and shape(common, 9, '3')):
        actual = native_identity.common_identity_uuid(common)
        name = native.val(common[2])
    else:
        raise ValueError('Unsupported exchange plan layout for owner field compilation')
    if actual != oid:
        raise ValueError('Exchange plan identity differs from its stored UUID')
    yield (('ExchangePlan', oid, name),), {
        'Comment': common[4], 'Synonym': common[3], **dict(zip(PRESENTATIONS, header[34:39])),
    }


def attribute_projection(entry):
    if not isinstance(entry, list) or len(entry) != 2 or native.render(entry[1]) != '0':
        raise ValueError('Invalid native exchange plan attribute')
    wrapper = entry[0]
    if not shape(wrapper, 4, '1') or not shape(wrapper[1], 23, '27'):
        raise ValueError('Unsupported legacy exchange plan attribute layout')
    payload = wrapper[1]
    detail, links = payload[1], payload[14]
    if not shape(detail, 3, '2') or not shape(links, 2, '5004') or native.render(links[1]) != '0':
        raise ValueError('Unsupported legacy exchange plan attribute properties')
    common = detail[1]
    return legacy_identity(common), [
        (wrapper[0].start, wrapper[0].end, '3'),
        # Designer applies Use to direct attributes with no stored DataHistory.
        (wrapper[-1].end, wrapper[-1].end, ',1'),
        *upgrade_legacy_common(common),
        (links[0].start, links[0].end, '5006'),
    ]


def project(raw, oid):
    text = raw.decode('utf-8-sig')
    docs = native.Parser(text).documents()
    if len(docs) != 1:
        return None
    header = legacy_header(docs[0])
    if header is None:
        return None
    common = header[12]
    actual, name = legacy_identity(common)
    if oid != actual:
        raise ValueError('Legacy exchange plan identity differs from its stored UUID')
    ids = tuple(map(identity, header[1:12]))
    if len(set((oid, *ids))) != 12:
        raise ValueError('Ambiguous legacy exchange plan type identities')
    group = docs[0][3]
    if (not isinstance(group, list) or len(group) < 2 or native.render(group[0]) != ATTRIBUTES
            or native.render(group[1]) != str(len(group)-2)):
        raise ValueError('Invalid legacy exchange plan attribute group')
    updates = [
        (header[0].start, header[0].end, '36'),
        (header[-1].end, header[-1].end, ',0,0,0,0'),
        *upgrade_legacy_common(common),
    ]
    attributes = {}
    seen = set(ids) | {oid}
    for entry in group[2:]:
        (key, local), edits = attribute_projection(entry)
        if key in seen:
            raise ValueError('Ambiguous legacy exchange plan attribute identity')
        seen.add(key)
        attributes[key] = local
        updates.extend(edits)
    return splice(raw, text, updates), (oid, name, ids, attributes)


def assemble_bundle(output, path, declared, proof):
    from crs_tools.exports.export_files import output_bytes

    if set(declared) != {path}:
        raise ValueError('Recovered exchange plan output differs from expected path')
    raw = output_bytes(output, path)
    oid, name, ids, attributes = proof
    owner = export_coverage.declaration_node(ET.fromstring(raw), oid, 'ExchangePlan', name)
    generated = owner.findall(Q+'InternalInfo/'+XR+'GeneratedType')
    if (len(generated) != len(CATEGORIES) or owner.findtext(Q+'InternalInfo/'+XR+'ThisNode') != ids[-1]):
        raise ValueError('Recovered exchange plan lacks its generated identities')
    for offset, (node, category) in enumerate(zip(generated, CATEGORIES)):
        if (node.get('category') != category or node.get('name') != f'ExchangePlan{category}.{name}'
                or (node.findtext(XR+'TypeId'), node.findtext(XR+'ValueId')) != ids[2*offset:2*offset+2]):
            raise ValueError('Recovered exchange plan changed generated type identities')
    properties = owner.find(Q+'Properties')
    defaults = (
        ('DataHistory', 'DontUse'),
        ('UpdateDataHistoryImmediatelyAfterWrite', 'false'),
        ('ExecuteAfterWriteDataHistoryVersionProcessing', 'false'),
    )
    if any(properties.findtext(Q+key) != expected for key, expected in defaults):
        raise ValueError('Recovered exchange plan changed implicit data history settings')
    children = owner.findall(Q+'ChildObjects/'+Q+'Attribute')
    if (len(children) != len(attributes)
            or {node.get('uuid'): node.findtext(Q+'Properties/'+Q+'Name') for node in children} != attributes
            or any(node.findtext(Q+'Properties/'+Q+'DataHistory') != 'Use' for node in children)):
        raise ValueError('Recovered exchange plan changed direct attribute declarations')
    return {path: raw}
