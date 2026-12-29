"""Recover a chart's standard ValueType fill through the stock type reader."""

from copy import deepcopy
from typing import NamedTuple, Optional

from crs_tools.metadata import native_identity
from crs_tools.metadata.native_predefined_reader import TYPE_DESCRIPTION
from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats.native_metadata import splice
from crs_tools.formats.xml_qnames import XSI, qname


KIND = 'ChartOfCharacteristicTypes'
Q = export_coverage.Q
XR = export_coverage.XR
CORE = '{'+xml_namespaces.CORE+'}'
STANDARD_ATTRIBUTE_BAG = '510405d3-2a0c-4fea-960a-7fee59b32f9b'
FILL_VALUE = 'e6b3f5f3-bdf3-4ad0-bc60-7323b3feb208'
FILL_PATH = Q+'Properties/'+Q+'StandardAttributes/'+XR+'StandardAttribute[@name="ValueType"]/'+XR+'FillValue'


def shape(node, size, marker):
    return isinstance(node, list) and len(node) == size and native.render(node[0]) == marker


def value_type_fill(header):
    outer = header[38]
    if not shape(outer, 2, '1') or not shape(outer[1], 29, '1') or native.render(outer[1][1]) != '9':
        return None
    rows = outer[1]
    attributes = [(section, bag) for marker, section, bag in zip(rows[2::3], rows[3::3], rows[4::3])
                  if native.render(marker) == '{-11}']
    if len(attributes) != 1:
        return None
    section, bag = attributes[0]
    if (native.render(section) != STANDARD_ATTRIBUTE_BAG or not isinstance(bag, list)
            or len(bag) not in (50, 52) or tuple(map(native.render, bag[:2])) !=
            (('13', '24') if len(bag) == 50 else ('14', '25'))):
        return None
    values = [value for key, value in zip(bag[2::2], bag[3::2]) if native.render(key) == FILL_VALUE]
    if len(values) == 1 and shape(values[0], 3, '"#"') and native.render(values[0][1]) == TYPE_DESCRIPTION:
        return values[0][2]


def is_pattern(node):
    return isinstance(node, list) and len(node) > 1 and native.render(node[0]) == '"Pattern"'


class FillProof(NamedTuple):
    oid: str
    name: str
    alternate: Optional[bytes]
    independent: bool


def independent_pattern(pattern):
    from crs_tools.changes.metadata_type_references import PRIMITIVE_ORDER, native_alternative_key

    return is_pattern(pattern) and all(
        native_alternative_key(arm) is not None and native.val(arm[0]) in PRIMITIVE_ORDER
        for arm in pattern[1:])


def project(raw, oid):
    if TYPE_DESCRIPTION.encode('ascii') not in raw:
        return None
    text = raw.decode('utf-8-sig')
    docs = native.Parser(text).documents()
    if (len(docs) != 1 or not shape(docs[0], 8, '1') or native.render(docs[0][2]) != '5'
            or not shape(docs[0][1], 59, '34')):
        return None
    header = docs[0][1]
    fill, owner_type = value_type_fill(header), header[18]
    if not is_pattern(fill) or not is_pattern(owner_type):
        return None
    name = native.val(native_identity.common_identity(docs, oid)[2])
    if not name.isidentifier():
        raise ValueError('Invalid native characteristic chart name')
    blank = [(fill.start, fill.end, '{"Pattern"}')]
    projected = splice(raw, text, blank)
    alternate = None
    if native.render(fill) != native.render(owner_type):
        alternate = splice(raw, text, [*blank, (owner_type.start, owner_type.end, text[fill.start:fill.end])])
    return projected, FillProof(oid, name, alternate, independent_pattern(fill))


def restore_xml(raw, oid, name, type_declaration=None):
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    owner = export_coverage.declaration_node(root, oid, KIND, name)
    fills = owner.findall(FILL_PATH)
    if len(fills) != 1:
        raise ValueError('Characteristic chart is missing its ValueType fill')
    fill = fills[0]
    if (set(fill.attrib) != {XSI+'type'} or qname(fill.get(XSI+'type'), scopes[fill]) != (xml_namespaces.CORE, 'TypeDescription')
            or len(fill) or (fill.text or '').strip()):
        raise ValueError('Projected ValueType fill is not an empty TypeDescription')
    type_owner, type_scopes = owner, scopes
    if type_declaration is not None:
        other, type_scopes = xml_namespaces.parse(type_declaration.decode('utf-8-sig'))
        type_owner = export_coverage.declaration_node(other, oid, KIND, name)
    types = type_owner.findall(Q+'Properties/'+Q+'Type')
    if (len(types) != 1 or not any(child.tag in (CORE+'Type', CORE+'TypeSet') for child in types[0])
            or any(not child.tag.startswith(CORE) for child in types[0])):
        raise ValueError('Compiled characteristic chart has no verified type description')
    for node in types[0]:
        duplicate = deepcopy(node)
        for source, target in zip(node.iter(), duplicate.iter()):
            scopes.declarations[target] = type_scopes[source]
        fill.append(duplicate)
    rendered = xml_namespaces.render(root, text, scopes)
    xml_compare.document(rendered)
    return rendered.encode('utf-8')


def assemble_bundle(output, path, declared, proof, type_declaration=None):
    from crs_tools.exports.export_files import output_bytes

    if set(declared) != {path} or (proof.alternate is None) != (type_declaration is None):
        raise ValueError('Recovered characteristic chart output lacks verified type context')
    return {path: restore_xml(output_bytes(output, path), proof.oid, proof.name, type_declaration)}


def fill_changed(before, after):
    def field(raw):
        root, scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
        return tuple(xml_compare.canonical(node, scopes) for node in root[0].findall(FILL_PATH))

    return field(before) != field(after)
