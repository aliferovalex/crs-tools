"""Bridge measured standard picture spellings in managed form XML."""
from contextlib import ExitStack
from pathlib import Path
from xml.parsers import expat

import module_asset_export
import native_form_reader
from native_metadata import Atom
import resource_limits as limits
import xml_namespaces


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


def supplement(source, directory, report, *, indexed):
    from calculation_form_export import replace_index
    from ibcmd_backend import open_cf_records
    from root_prefix_projection import source_stamp

    entries = report.get('export', {}).get('storage', {}).get('entries', ())
    layouts = [
        (name, row['logical_key'])
        for row in entries
        if row.get('disposition') == 'supported' and row.get('part_count') == 1
        and row['logical_key'].endswith('.0')
        for name in row.get('outputs', ()) if name.endswith(FORM_PATH)
    ]
    if not layouts:
        return
    directory = Path(directory).resolve()
    stamp = source_stamp(source)
    edits = {}
    with ExitStack() as stack:
        read = None

        def load(key):
            nonlocal read
            if read is None:
                read = stack.enter_context(open_cf_records(source, file_backed=True))
            return read(key)[1]

        for name, key in layouts:
            file = module_asset_export.export_path(directory, name)
            if file.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Oversized managed form XML: ' + name)
            before = file.read_bytes()
            after = restore(before, lambda: load(key))
            if after != before:
                if name in edits:
                    raise ValueError('Conflicting managed form export path: ' + name)
                edits[name] = key, before, after
    if not edits:
        return
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory or source_stamp(source) != stamp):
        raise ValueError('Standard form pictures were exported from another CF or directory')
    aliases = {canonical.removesuffix('.xml') + FORM_PATH: prior.removesuffix('.xml') + FORM_PATH
               for canonical, prior in report.get('recovered_external_form_paths', {}).items()}
    index = replace_index(directory, source, {aliases.get(name, name): row for name, row in edits.items()}) if indexed else None
    for name, (_, _, after) in edits.items():
        module_asset_export.export_path(directory, name).write_bytes(after)
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
