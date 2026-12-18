"""Read the legacy constant identity and verify its generated XML types."""
import re
from uuid import UUID, uuid5

from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import MD, XR


CATEGORIES = ('Manager', 'ValueManager', 'ValueKey')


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


def verify_generated(node, name, generated):
    info = node.find(MD + 'InternalInfo')
    if info is None or len(info) != len(CATEGORIES):
        raise ValueError('Recovered constant lacks generated types')
    for offset, (item, category) in enumerate(zip(info, CATEGORIES)):
        if (item.tag != XR + 'GeneratedType' or item.get('category') != category
                or item.get('name') != f'Constant{category}.{name}'
                or (item.findtext(XR + 'TypeId'), item.findtext(XR + 'ValueId'))
                != generated[2 * offset:2 * offset + 2]):
            raise ValueError('Recovered constant changed generated type identities')
