"""Verify type links between inline attributes of one metadata declaration."""

from dataclasses import dataclass
import re
from uuid import UUID

from crs_tools.formats import native_metadata as native
from crs_tools.formats import xml_namespaces


Q = '{' + xml_namespaces.MD + '}'
XR = '{' + xml_namespaces.READABLE + '}'
PROPERTY = 'LinkByType'
MAX_ITEM = (1 << 32) - 1
PROJECTED_ITEM = 3


def item_number(text):
    value = (text or '').strip().removeprefix('+')
    if not re.fullmatch(r'[0-9]+', value):
        raise ValueError('Invalid type link item')
    value = value.lstrip('0') or '0'
    if len(value) > 10 or int(value) > MAX_ITEM:
        raise ValueError('Invalid unsigned type link item')
    return int(value)


def extended_item(text):
    try:
        return item_number(text) > PROJECTED_ITEM
    except ValueError:
        return False


def xml_value(node):
    if node is None:
        return '', 0
    if node.attrib or (node.text or '').strip() or (node.tail or '').strip():
        raise ValueError('Invalid XML type link')
    if not len(node):
        return '', 0
    if ([field.tag for field in node] != [XR+'DataPath', XR+'LinkItem']
            or any(len(field) or field.attrib or (field.tail or '').strip() for field in node)
            or not (path := (node[0].text or '').strip())):
        raise ValueError('Invalid XML type link')
    return path, item_number(node[1].text)


def inline_attributes(owner):
    children = Q+'ChildObjects/'
    yield from owner.findall(children+Q+'Attribute')
    for section in owner.findall(children+Q+'TabularSection'):
        yield from section.findall(children+Q+'Attribute')


def changed(source, target):
    def fields(owner):
        return [(attribute.get('uuid'), node.findtext(XR+'DataPath'), node.findtext(XR+'LinkItem'))
                for attribute in inline_attributes(owner) for node in attribute.findall(Q+'Properties/'+Q+PROPERTY)]

    return target.tag in (Q+'Catalog', Q+'Document') and fields(source) != fields(target)


def normalize_xml(owner):
    """Canonical representation of empty links and typed values in whole declarations."""
    for attribute in inline_attributes(owner):
        props = attribute.find(Q+'Properties')
        links = [] if props is None else props.findall(Q+PROPERTY)
        if len(links) != 1:
            continue
        link = links[0]
        try:
            path, item = xml_value(link)
        except ValueError:
            continue
        if path:
            link[0].text = path
            link[1].text = str(item)
        else:
            props.remove(link)


@dataclass(frozen=True)
class LocalLink:
    target: tuple
    item: int

    def native_value(self):
        return tuple(identity[1] for identity in self.target[1:]), self.item


def local_link(value, attributes):
    path, item = value
    if path and path not in attributes:
        raise ValueError('Type link requires additional compiler context')
    return LocalLink(attributes[path] if path else (), item)


def native_shape(slot):
    if not isinstance(slot, list) or len(slot) not in (3, 4, 5):
        raise ValueError('Invalid native type link')
    head, count, *segments, item = slot
    if native.render(head) != '3' or native.render(count) != str(len(segments)):
        raise ValueError('Invalid native type link layout')
    number = item_number(native.render(item))
    if not segments and number:
        raise ValueError('Empty native type link has an item')
    return segments, item, number


def native_value(slot):
    segments, _, item = native_shape(slot)
    identities = []
    for segment in segments:
        if not isinstance(segment, list) or len(segment) != 2 or native.render(segment[0]) != '0':
            raise ValueError('Unsupported native path for a local attribute')
        oid = native.render(segment[1])
        if oid == native.ZERO or str(UUID(oid)) != oid:
            raise ValueError('Invalid native type link UUID')
        identities.append(oid)
    return tuple(identities), item
