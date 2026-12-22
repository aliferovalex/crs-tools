"""Read whole native DCS containers and typed appearance XML references."""
import struct
import uuid
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError
from crs_tools.runtime import resource_limits as limits

SCHEMA = 'http://v8.1c.ru/8.1/data-composition-system/schema'
SETTINGS = 'http://v8.1c.ru/8.1/data-composition-system/settings'
AREA = 'http://v8.1c.ru/8.1/data-composition-system/area-template'
XSI = 'http://www.w3.org/2001/XMLSchema-instance'
XMLNS = 'http://www.w3.org/2000/xmlns/'
CORE = 'http://v8.1c.ru/8.1/data/core'
CONFIG = 'http://v8.1c.ru/8.1/data/enterprise/current-config'
APPEARANCE='http://v8.1c.ru/8.1/data-composition-system/appearance-template'


def _parse(raw):
    if isinstance(raw, str):
        raw = raw.encode('utf-8')
    if len(raw) > limits.get('export_file_bytes'):
        raise ValueError('Schema XML exceeds size limit')
    if b'<!DOCTYPE' in raw.upper().replace(b'\x00', b'') or b'<!ENTITY' in raw.upper().replace(b'\x00', b''):
        raise ValueError('Schema XML must not contain a DTD or entities')
    try:
        doc = minidom.parseString(raw)
    except ExpatError as error:
        raise ValueError('Invalid schema XML: ' + str(error)) from None
    if doc.doctype is not None:
        raise ValueError('Schema XML must not contain a DTD')
    return doc


def _elements(node):
    return [child for child in node.childNodes if child.nodeType == Node.ELEMENT_NODE]


def _namespaces(target, source):
    """Keep inherited bindings, including prefixes used only in xsi:type text."""
    ancestors = []
    while source is not None and source.nodeType == Node.ELEMENT_NODE:
        ancestors.append(source)
        source = source.parentNode
    for node in reversed(ancestors):
        for attr in node.attributes.values():
            if attr.namespaceURI == XMLNS:
                target.setAttributeNS(XMLNS, attr.name, attr.value)


def _parts(raw):
    if len(raw) > limits.get('record_bytes') or len(raw) < 16:
        raise ValueError('Invalid schema stream size')
    reserved, count = struct.unpack_from('<II', raw)
    if reserved != 0 or count > limits.get('export_files'):
        raise ValueError('Invalid schema stream header')
    offset = 8 + 8 * (count + 1)
    if offset > len(raw):
        raise ValueError('Truncated schema stream header')
    lengths = struct.unpack_from('<' + 'Q' * (count + 1), raw, 8)
    parts = []
    for length in lengths:
        if length == 0 or length > len(raw) - offset:
            raise ValueError('Truncated schema XML part')
        parts.append(raw[offset:offset + length])
        offset += length
    if offset == len(raw):
        raise ValueError('Missing schema layout XML')
    parts.append(raw[offset:])
    return parts


def unpack(raw):
    """Validate native framing and return main, variants and layout XML bytes."""
    parts = _parts(raw)
    for part in parts:
        _parse(part)
    return parts


def type_ids(raw):
    """Only typed core elements identify generated types, never appearance UUIDs."""
    result = set()
    for part in _parts(raw):
        with _parse(part) as doc:
            for node in doc.getElementsByTagNameNS(CORE, 'TypeId'):
                result.add(_type_id(node))
    return result


def _type_id(node):
    if _elements(node):
        raise ValueError('Invalid nested schema TypeId')
    return str(uuid.UUID(''.join(child.data for child in node.childNodes
                                 if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)).strip()))


def _qname(node, value):
    prefix, name = value.split(':', 1) if ':' in value else ('', value)
    key = 'xmlns:' + prefix if prefix else 'xmlns'
    parent = node
    while parent is not None and parent.nodeType == Node.ELEMENT_NODE:
        if parent.hasAttribute(key):
            return parent.getAttribute(key), name
        parent = parent.parentNode
    raise ValueError('Unbound schema QName: ' + value)


def reference_values(raw,*,appearance=False):
    """Return direct UUIDs and style names from typed native XML values."""
    identifiers,names=set(),set()
    for part in (raw,) if appearance else _parts(raw):
        doc=_parse(part)
        if appearance and (doc.documentElement.namespaceURI,doc.documentElement.localName)!=(APPEARANCE,'AppearanceTemplate'):
            raise ValueError('Unsupported native appearance root')
        for node in doc.getElementsByTagName('*'):
            text=''.join(child.data for child in node.childNodes if child.nodeType==child.TEXT_NODE).strip()
            if node.namespaceURI==CORE and node.localName=='TypeId':identifiers.add(_type_id(node))
            else:
                kind=_qname(node,node.getAttributeNS(XSI,'type')) if node.getAttributeNS(XSI,'type') else None
                typed=kind is not None and kind[0]=='http://v8.1c.ru/8.1/data/ui' and kind[1] in ('Color','Font','Border')
                if not typed and not (not appearance and node.localName=='color'):continue
                for field,value in (('text',text),('ref',node.getAttribute('ref') if typed else '')):
                    if value.startswith('0:'):
                        try:identifiers.add(str(uuid.UUID(value[2:])))
                        except ValueError:pass
                    elif ':' in value and (appearance or field=='ref') and (value[0].isalpha() or value[0]=='_'):
                        namespace,name=_qname(node,value)
                        if namespace=='http://v8.1c.ru/8.1/data/ui/style':
                            names.add(name.removeprefix('StyleItem.'))
    return identifiers,names


def references(raw,*,appearance=False,styles=None):
    """Resolve typed native links in a schema or appearance template."""
    identifiers,names=reference_values(raw,appearance=appearance)
    if styles:identifiers.update(styles[name] for name in names & styles.keys())
    return identifiers
