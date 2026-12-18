"""Bridge measured standard picture spellings in managed form XML."""
from xml.parsers import expat

from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats.native_metadata import Atom
from crs_tools.formats import xml_namespaces


NATIVE_TO_NAME = {
    b'0:e7f605f9-53d4-4e07-b56a-4715dc3a3e50': b'StdPicture.StartVideoconference',
}
NAME_TO_NATIVE = {name: reference for reference, name in NATIVE_TO_NAME.items()}
NATIVE_LITERAL_REFERENCES = frozenset((b'0:b35b6309-35ff-4991-9056-495cfc76e0bc',))
FORM = native_form_reader.NS + '}Form'
PICTURE = native_form_reader.NS + '}Picture'
REFERENCE = xml_namespaces.READABLE + '}Ref'
FORM_PATH = '/Ext/Form.xml'


def rewrite(raw, aliases):
    """Replace only literal text in a typed picture reference, preserving XML bytes."""
    if not any(reference in raw for reference in aliases):
        return raw
    upper = raw.upper()
    if b'<!DOCTYPE' in upper or b'<!ENTITY' in upper:
        return raw
    parser = expat.ParserCreate(encoding='UTF-8', namespace_separator='}')
    stack = []
    edits = []

    def opening(name, attributes):
        start = None
        if (len(stack) >= 2 and stack[0][0] == FORM and stack[-1][0] == PICTURE
                and name == REFERENCE and not attributes):
            start = raw.index(b'>', parser.CurrentByteIndex) + 1
        stack.append((name, start))

    def closing(_name):
        _, start = stack.pop()
        end = parser.CurrentByteIndex
        if start is not None and end > start:
            literal = raw[start:end]
            old = literal.strip()
            if old in aliases:
                offset = start + len(literal) - len(literal.lstrip())
                edits.append((offset, offset + len(old), aliases[old]))

    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    try:
        parser.Parse(raw, True)
    except expat.ExpatError:
        return raw
    if not edits:
        return raw
    pieces, previous = [], 0
    for start, end, replacement in edits:
        pieces.extend((raw[previous:start], replacement))
        previous = end
    pieces.append(raw[previous:])
    return b''.join(pieces)


def compiler_source(raw):
    return rewrite(raw, NAME_TO_NATIVE)


def native_references(raw):
    """Yield typed standard-picture references from the original form stream."""
    nested = [native_form_reader.bundle(raw)]
    while nested:
        row = nested.pop()
        if (len(row) == 2 and isinstance(row[0], Atom) and row[0].value == '0'
                and not row[0].quoted and isinstance(row[1], Atom) and not row[1].quoted):
            yield b'0:' + row[1].value.encode('utf-8')
        nested.extend(item for item in row if isinstance(item, list))


def restore(raw, load_native):
    candidates = {reference: name for reference, name in NATIVE_TO_NAME.items() if reference in raw}
    if not candidates:
        return raw
    aliases = {}
    try:
        for reference in native_references(load_native()):
            if reference in candidates:
                aliases[reference] = candidates.pop(reference)
                if not candidates:
                    break
    except ValueError:
        return raw
    return rewrite(raw, aliases)
