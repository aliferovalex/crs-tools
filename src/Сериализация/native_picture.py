"""Read the persisted payload and transparency of a root ExtPicture."""
import base64
import re
from xml.etree import ElementTree as ET

import native_metadata as native
import native_streams
import xml_compare


Q='{http://v8.1c.ru/8.3/xcf/extrnprops}'
XR='{http://v8.1c.ru/8.3/xcf/readable}'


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
