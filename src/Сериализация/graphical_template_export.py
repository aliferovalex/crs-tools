"""Use the stock scheme decoder for verified legacy graphical templates."""

from dataclasses import dataclass
from xml.etree import ElementTree as ET

import native_collections
import native_streams
import native_export_recovery
import xml_namespaces
from native_metadata import Atom, Group, Parser


Q = '{http://v8.1c.ru/8.3/xcf/scheme}'
SHAPES = {'1': 'File', '2': 'Folder', '13': 'Ellipse'}


@dataclass(frozen=True)
class Property:
    item_id: str
    item_name: str
    kind: str
    tag: str
    projected: str
    original: str


def scalar(node):
    return node.value if isinstance(node, Atom) and not node.quoted else None


def group(value, size):
    return isinstance(value, Group) and len(value) == size


def native_slots(raw):
    """Return typed shape and line-group fields from the witnessed grammar."""
    text = raw.decode('utf-8-sig')
    if not text.lstrip().startswith('{'):
        return None
    documents = Parser(text).documents()
    if len(documents) != 1 or not isinstance(documents[0], Group):
        return None
    body = documents[0]
    if len(body) < 4 or scalar(body[0]) != '5' or not group(body[1], 1):
        return None
    if len(body) % 2 or scalar(body[2]) != str((len(body) - 4) // 2):
        return None
    slots = {}
    for code, row in zip(body[3:-1:2], body[4:-1:2]):
        code = scalar(code)
        if code == '0' and group(row, 3) and scalar(row[1]) == '2' and group(row[2], 1):
            geometry = row[2][0]
            if not group(geometry, 12) or scalar(geometry[1]) != '6':
                continue
            token = geometry[9]
            kind, tag = 'Decoration', 'Shape'
        elif code == '1' and group(row, 7) and scalar(row[1]) == '3' and group(row[6], 1):
            geometry = row[6][0]
            if not isinstance(geometry, Group) or len(geometry) < 10 or scalar(geometry[1]) != '6':
                continue
            style = geometry[0]
            if not group(style, 14) or (scalar(style[0]), scalar(style[13])) != ('7', '0'):
                continue
            token = style[12]
            kind, tag = 'ConnectionLine', 'GroupNumber'
        else:
            continue
        head = row[0]
        if not isinstance(head, Group) or len(head) < 5:
            return None
        item_id, item_name = scalar(head[1]), head[3]
        if (not item_id or not item_id.isdecimal() or item_id in slots
                or not isinstance(item_name, Atom) or not item_name.quoted):
            return None
        slots[item_id] = item_name.value, kind, tag, token
    return text, slots


def project(raw):
    """Return a temporary scheme and the exact records it projects."""
    layout = native_slots(raw)
    if layout is None:
        return None
    text, slots = layout
    patches, properties = [], []
    for item_id, (item_name, kind, tag, token) in slots.items():
        value = scalar(token)
        if kind == 'Decoration' and value in SHAPES:
            projected, original = 'None', SHAPES[value]
        elif kind == 'ConnectionLine' and value == '1':
            projected, original = '0', value
        else:
            continue
        patches.append((token.start, token.end, '0'))
        properties.append(Property(item_id, item_name, kind, tag, projected, original))
    if not patches:
        return None
    return native_collections.splice(raw, text, patches), properties


def restore(raw, properties):
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe graphical template XML')
    root, scopes = xml_namespaces.parse(text)
    if root.tag != Q+'GraphicalSchema' or len(root.findall(Q+'Items')) != 1:
        raise ValueError('Unexpected graphical template XML')
    items = root.find(Q+'Items')
    by_id = {node.get('id'): node for node in items}
    if None in by_id or len(by_id) != len(items):
        raise ValueError('Ambiguous graphical template item identity')
    for prop in properties:
        item = by_id.get(prop.item_id)
        if item is None or item.tag != Q+prop.kind or len(item.findall(Q+'Properties')) != 1:
            raise ValueError('Graphical template item identity differs')
        node = item.find(Q+'Properties')
        names, fields = node.findall(Q+'Name'), node.findall(Q+prop.tag)
        if (len(names) != 1 or (names[0].text or '') != prop.item_name or len(fields) != 1
                or len(fields[0]) or fields[0].attrib or fields[0].text != prop.projected):
            raise ValueError('Graphical template projected property differs')
        fields[0].text = prop.original
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def assemble_bundle(output, primary, paths, properties):
    pictures = primary.removesuffix('.xml')+'/Items/'
    if primary not in paths or len(paths) != len(set(paths)):
        raise ValueError('Missing or ambiguous graphical template output')
    content = restore(native_export_recovery.output_bytes(output, primary), properties)
    declared = {pictures+item+'/'+name for item, name in native_streams.graphical_pictures(ET.fromstring(content))}
    if set(paths) != declared | {primary}:
        raise ValueError('Unexpected graphical template companion')
    return {primary: content, **{name: native_export_recovery.output_bytes(output, name) for name in sorted(declared)}}
