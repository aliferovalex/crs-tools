"""Recover MOXCEL templates with the witnessed empty format table."""

from crs_tools.exports import export_files
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats.native_metadata import Group, Parser, render


Q = xml_compare.SPREADSHEET
HEADER = b'MOXCEL\x00\x08\x00\x01\x00'
MARKER = b'\xef\xbb\xbf'
REVISIONS = {b'\x0b\x00': (11, 0), b'\x0c\x00': (12, 1)}
WIDTH = '72'
FORMAT_PLAN_ERROR = 'mxl.writer.format-plan-incomplete'


def format_slot(raw):
    """Read the empty table immediately before the confirmed palette and print trailer."""
    header = len(HEADER)+2
    revision = REVISIONS.get(raw[len(HEADER):header])
    if not raw.startswith(HEADER) or revision is None or raw[header:header+3] != MARKER:
        return None
    dialect, extra = revision
    text = raw[header:].decode('utf-8-sig')
    docs = Parser(text).documents()
    if len(docs) != 1 or not isinstance(docs[0], Group):
        return None
    body = docs[0]
    trailer_length = 21+extra
    if len(body) < trailer_length+6 or tuple(map(render, body[:3])) != ('8','1',str(dialect)):
        return None
    tail = body[-trailer_length:]
    if (tuple(map(render, body[-trailer_length-3:-trailer_length])) != ('1','0','1')
            or tuple(map(render, tail[:6])) != ('0','0','0','0','0','2')
            or tuple(map(render, tail[6:8])) not in (
                ('{3,3,{-1}}','{3,3,{-3}}'), ('{4,3,{-1},3}','{4,3,{-3},3}'))
            or tuple(map(render, tail[8:13])) != ('0','0','0','""','0')
            or not isinstance(tail[13], Group) or len(tail[13]) != 29 or render(tail[13][0]) != '3'
            or tuple(map(render, tail[14:])) != ('{0}','0','0','0','1','0','0')+('0',)*extra):
        return None
    return text, header+3, tail[0]


def project(raw):
    slot = format_slot(raw)
    if slot is None:
        return None
    text, offset, count = slot
    updated = text[:count.start] + '1,{128,'+WIDTH+'}' + text[count.start+1:]
    return raw[:offset]+updated.encode('utf-8'), None


def restore(raw):
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe spreadsheet template XML')
    root, scopes = xml_namespaces.parse(text)
    if root.tag != Q+'document':
        raise ValueError('Unexpected spreadsheet template XML')
    formats = root.findall(Q+'format')
    if len(formats) != 1 or len(formats[0]) != 1 or formats[0].attrib:
        raise ValueError('Spreadsheet projection did not return one temporary format')
    width = formats[0][0]
    if width.tag != Q+'width' or width.attrib or len(width) or width.text != WIDTH:
        raise ValueError('Spreadsheet projection returned a different temporary format')
    if xml_compare.spreadsheet_has_format_references(root):
        raise ValueError('Spreadsheet XML refers to a temporary format')
    root.remove(formats[0])
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def assemble_bundle(output, primary, paths, _proof):
    if paths != [primary]:
        raise ValueError('Unexpected spreadsheet output files')
    return {primary: restore(export_files.output_bytes(output, primary))}
