"""Verify native picture payloads and references against their XML declarations."""
import base64
import re
from uuid import UUID
from xml.etree import ElementTree as ET

import native_metadata as native
from native_inline import at
import native_streams
import xml_compare


Q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
XR='{http://v8.1c.ru/8.3/xcf/readable}'
MD='{http://v8.1c.ru/8.3/MDClasses}'
PICTURE_PROPERTY=MD+'Properties/'+MD+'Picture'


def coordinates(*values):
    if any(not re.fullmatch(r'0|[1-9][0-9]{0,9}',value) or int(value)>2147483647 for value in values):
        raise ValueError('Invalid picture transparency coordinates')
    return [int(value) for value in values]


def payload(raw):
    """Return the exact binary and options, without rebuilding the native stream."""
    if not raw:raise ValueError('Missing native picture payload')
    if not raw.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'{'):
        return raw,False,None
    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1 or not isinstance(docs[0],list) or len(docs[0])!=3:
        raise ValueError('Unsupported native ExtPicture layout')
    version,header,body=docs[0]
    if (not isinstance(header,list) or len(header)!=4 or not isinstance(body,list) or len(body)!=1
            or not isinstance(body[0],list) or len(body[0])!=1):
        raise ValueError('Unsupported native ExtPicture layout')
    atoms=[version,*header,body[0][0]]
    if any(not isinstance(value,native.Atom) or value.quoted for value in atoms):
        raise ValueError('Unexpected native ExtPicture scalar')
    kind,flag,reserved,x,y,content=map(native.val,atoms)
    if kind!='1' or reserved!='0' or flag not in ('0','1') or not content.startswith('#base64:'):
        raise ValueError('Unsupported native ExtPicture fields')
    point=None if (x,y)==('-1','-1') else coordinates(x,y)
    if flag=='0' and point is not None:raise ValueError('Unexpected disabled native picture transparency point')
    binary=base64.b64decode(re.sub(r'[ \r\n\t]+','',content[8:]),validate=True)
    if not binary:raise ValueError('Missing native picture payload')
    return binary,flag=='1',point


def declaration(raw):
    """Read the known designer XML wrapper and its one binary filename."""
    text=raw.decode('utf-8-sig');xml_compare.document(text)
    root=ET.fromstring(text)
    if root.tag!=Q+'ExtPicture' or root.attrib.keys()-{'version'} or len(root)!=1 or root[0].tag!=Q+'Picture':
        raise ValueError('Unexpected root picture XML')
    picture=root[0];fields={child.tag:child for child in picture}
    allowed={XR+name for name in ('Abs','LoadTransparent','TransparentPixel')}
    if (len(fields)!=len(picture) or fields.keys()-allowed or XR+'Abs' not in fields or picture.attrib
            or (root.text or '').strip() or (picture.text or '').strip() or (picture.tail or '').strip()
            or any(len(child) or (child.tail or '').strip() for child in picture)):
        raise ValueError('Unsupported root picture properties')
    binary=fields[XR+'Abs'];flag=fields.get(XR+'LoadTransparent');point=fields.get(XR+'TransparentPixel')
    value='false' if flag is None else (flag.text or '').strip()
    if binary.attrib or (flag is not None and flag.attrib) or value not in ('true','false','1','0'):
        raise ValueError('Invalid root picture transparency flag or file')
    transparent=value in ('true','1')
    if point is not None and (not transparent or set(point.attrib)!={'x','y'} or (point.text or '').strip()):
        raise ValueError('Invalid root picture transparency point')
    return native_streams.asset_component(binary.text),transparent,None if point is None else coordinates(point.get('x'),point.get('y'))


REFERENCE_PREFIXES=('CommonPicture.','StdPicture.')
DECLARATION_SLOTS={
    'Subsystem':(1,5),
    'CommonCommand':(1,1,2,1),
    'CommandGroup':(1,1),
}


def declaration_field(documents,kind):
    if len(documents)!=1:
        raise ValueError(f'Unsupported native {kind} picture declaration')
    try:
        return at(documents[0],DECLARATION_SLOTS[kind])
    except (TypeError,IndexError) as error:
        raise ValueError(f'Unsupported native {kind} picture slot') from error


def reference_label(node):
    return node.findtext(PICTURE_PROPERTY+'/'+XR+'Ref','').strip()


def uuid_reference(documents,kind):
    """Read the UUID and the exact slot of a measured declaration picture reference."""
    if kind not in DECLARATION_SLOTS:
        return None
    try:
        field=declaration_field(documents,kind)
        address=field[2]
        token=address[1]
        oid=native.val(token)
        flag=native.val(field[6])
        if (oid==native.ZERO or str(UUID(oid))!=oid or flag not in ('0','1')
                or native.render(field)!=f'{{4,1,{{0,{oid}}},"",-1,-1,{flag},0,""}}'):
            return None
    except (ValueError,TypeError,IndexError):
        return None
    return oid,token


def standard_address(address, metadata_owner):
    if not isinstance(address,list) or len(address) not in (1,2):
        raise ValueError('Invalid native standard picture address')
    values=[native.val(part) for part in address]
    if any(part.quoted for part in address):
        raise ValueError('Quoted native standard picture address')
    if len(values)==1:
        if not re.fullmatch(r'-[1-9][0-9]*',values[0]):
            raise ValueError('Invalid native standard picture code')
    else:
        marker,oid=values
        if marker!='0' or oid==native.ZERO or str(UUID(oid))!=oid or metadata_owner(oid) is not None:
            raise ValueError('Native standard picture must use a platform UUID')
    return native.render(address)


def verify_reference(node, field, metadata_path, metadata_owner):
    """Check a picture whose declared name was already verified by reverse export."""
    default='{4,0,{0},"",-1,-1,1,0,""}'
    if node is None or node.attrib or (node.text or '').strip():
        raise ValueError('Invalid XML picture reference')
    if not len(node):
        if native.render(field)!=default:
            raise ValueError('Native picture differs from the empty XML picture')
        return native.ZERO,False

    labels={child.tag:child for child in node}
    if (len(node)!=2 or labels.keys()!={XR+'Ref',XR+'LoadTransparent'}
            or any(child.attrib or len(child) or (child.tail or '').strip() for child in node)):
        raise ValueError('Invalid XML picture reference fields')
    name=(labels[XR+'Ref'].text or '').strip()
    flag=(labels[XR+'LoadTransparent'].text or '').strip()
    if not name.startswith(REFERENCE_PREFIXES) or flag not in ('true','false','1','0'):
        raise ValueError('Expected an XML picture reference and transparency flag')
    transparent=flag in ('true','1')
    try:
        address=field[2]
    except (TypeError,IndexError):
        raise ValueError('Missing native picture address') from None
    if name.startswith('StdPicture.'):
        token=standard_address(address,metadata_owner)
        reference=native.ZERO,(name,transparent)
    else:
        try:
            oid=native.val(address[1])
        except (TypeError,IndexError):
            raise ValueError('Missing native picture UUID') from None
        if metadata_path(oid)!=name:
            raise ValueError('Native picture differs from the XML common picture reference')
        token=f'{{0,{oid}}}'
        reference=oid,transparent
    if native.render(field)!=f'{{4,1,{token},"",-1,-1,{int(transparent)},0,""}}':
        raise ValueError('Native picture differs from the XML picture layout or transparency')
    return reference
