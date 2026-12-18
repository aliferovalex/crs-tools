"""Resolve XML QName values."""

import re
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

from crs_tools.formats import xml_namespaces

XSI='{http://www.w3.org/2001/XMLSchema-instance}'
XSD='http://www.w3.org/2001/XMLSchema'
MD='{'+xml_namespaces.MD+'}'
XR='{'+xml_namespaces.READABLE+'}'
DUMP_INFO = '{http://v8.1c.ru/8.3/xcf/dumpinfo}'
XDTO_PACKAGE_TYPES={(xml_namespaces.READABLE,'MDObjectRef'):'xr', (XSD,'string'):'xs'}
XDTO_TYPES={'{'+xml_namespaces.MD+'}'+name for name in ('XDTOReturningValueType','XDTOValueType')}
_START_TAG_NAME=re.compile(rb'<[^\s/>]+')
_START_TAG=re.compile(rb"""<(?:[^<>"']|"[^"]*"|'[^']*')*>""")
_ATTRIBUTE=re.compile(rb"""(\s+)([^\s=/>]+)(\s*=\s*)("[^"]*"|'[^']*')""")


def qname(text,namespaces):
    parts=text.split(':')
    if len(parts)==1:prefix,name='',parts[0]
    elif len(parts)==2:prefix,name=parts
    else:raise ValueError('Invalid XML type QName')
    if not name or prefix not in (namespaces or {}):raise ValueError('Unbound XML type QName: '+text)
    return namespaces[prefix],name


def xdto_type(text, bindings):
    return qname(text,bindings) if ':' in text else (bindings.get('',''),text)


def package_item_value(item, scopes):
    """Identify a typed value in the readable WebService package list."""
    if item.tag != XR+'Item':
        return None, None
    values = item.findall(XR+'Value')
    if len(values) != 1 or len(values[0]) or not (value_type := values[0].get(XSI+'type')):
        return None, None
    value = values[0]
    return value, qname(value_type, xml_namespaces.context(scopes, value))


def webservice_source(text, root=None, scopes=None):
    """Stage WebService type spellings and bindings for the compiler."""
    if root is None:
        root, scopes = xml_namespaces.parse(text)
    if root.tag != MD+'MetaDataObject' or len(root) != 1 or root[0].tag != MD+'WebService':
        return text
    aliases = {}
    for item in root[0].findall(MD+'Properties/'+MD+'XDTOPackages/'+XR+'Item'):
        value, kind = package_item_value(item, scopes)
        if kind in XDTO_PACKAGE_TYPES:
            uri, type_name = kind
            prefix = XDTO_PACKAGE_TYPES[kind]
            spelling = prefix+':'+type_name
            if value.get(XSI+'type') != spelling:
                aliases[value] = (prefix, uri, spelling)
    declarations={}
    for node in root[0].iter():
        value=(node.text or '').strip()
        if node.tag not in XDTO_TYPES or not value:
            continue
        prefix,separator,_=value.partition(':')
        prefix=prefix if separator else ''
        uri,_=xdto_type(value,xml_namespaces.context(scopes,node))
        if scopes.declarations[node].get(prefix)!=uri:
            attribute='xmlns:'+prefix if prefix else 'xmlns'
            declarations[node]=(' '+attribute+'='+quoteattr(uri)).encode('utf-8')
    if not (aliases or declarations):
        return text
    return insert_compiler_bindings(text, root, scopes, aliases, declarations)


def compiler_alias_tag(tag, bindings, prefix, uri, spelling):
    """Change the typed value while retaining XML names that use the same prefix."""
    original = bindings.get(prefix)
    rename = None
    if original is not None and original != uri:
        rename = 'crs'+prefix
        while rename in bindings:
            rename += '_'
    namespaces = {}
    if original != uri:
        namespaces[prefix] = uri

    def qualified_name(name):
        if rename and name.startswith(prefix+':'):
            namespaces[rename] = original
            return rename+name[len(prefix):]
        return name

    def attribute(match):
        space, name, equals, literal = (token.decode('utf-8') for token in match.groups())
        first, colon, local = name.partition(':')
        if first == 'xmlns' and colon and local == prefix and prefix in namespaces:
            return b''
        if colon and local == 'type' and bindings.get(first) == XSI[1:-1]:
            literal = quoteattr(spelling)
        return (space+qualified_name(name)+equals+literal).encode('utf-8')

    end = _START_TAG_NAME.match(tag).end()
    old_name = tag[1:end].decode('utf-8')
    name = qualified_name(old_name)
    attributes = _ATTRIBUTE.sub(attribute, tag[end:])
    namespace_attributes = ''.join(' xmlns:'+key+'='+quoteattr(value) for key,value in namespaces.items())
    return ('<'+name+namespace_attributes).encode('utf-8')+attributes, (old_name, name)


def insert_compiler_bindings(text, root, scopes, aliases, declarations):
    """Keep compiler-only type edits local to their element tags."""
    raw=text.encode('utf-8')
    parser=expat.ParserCreate(encoding='UTF-8',namespace_separator='}')
    nodes=iter(root.iter())
    frames=[]
    edits={}

    def start(_name,_attributes):
        node = next(nodes)
        offset = parser.CurrentByteIndex
        names = None
        if node in aliases:
            tag = _START_TAG.match(raw, offset)
            replacement, names = compiler_alias_tag(tag[0], xml_namespaces.context(scopes, node), *aliases[node])
            edits[offset] = tag.end(), replacement
            if tag[0].endswith(b'/>') or names[0] == names[1]:
                names = None
        elif node in declarations:
            end = _START_TAG_NAME.match(raw, offset).end()
            edits[end] = end, declarations[node]
        frames.append(names)

    def end(_name):
        if names := frames.pop():
            old, new = names
            offset = parser.CurrentByteIndex + 2
            edits[offset] = offset+len(old.encode('utf-8')), new.encode('utf-8')

    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.Parse(raw,True)
    chunks=[]
    cursor=0
    for start, (end, replacement) in sorted(edits.items()):
        chunks.extend((raw[cursor:start], replacement))
        cursor=end
    chunks.append(raw[cursor:])
    return b''.join(chunks).decode('utf-8')
