"""Recover verified managed form paths misnamed by the compiler's exporter."""
from hashlib import sha256
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_coverage
from crs_tools.metadata import metadata_identifiers
from crs_tools.exports import module_asset_export
from crs_tools.exports import export_files
from crs_tools.metadata import native_collections
from crs_tools.metadata.forms import native_form_bindings
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import resource_limits as limits
from crs_tools.formats import xml_namespaces

KIND = 'ChartOfCalculationTypes'
FOLDER = metadata_structure.folder(KIND)
Q = forms.Q

# (native control tag, name slot). The ID and binding slots are shared.
TABLE = ('73', 5)
INPUT = ('48', 6)


def native_control(rows, node, profile, binding):
    tag, name_slot = profile
    name, identity = node.get('name'), node.get('id')
    if not name or not identity or not identity.isascii() or not identity.isdecimal():
        raise ValueError('Missing standard table form control identity')
    matches = [
        row for row in rows
        if len(row) > 11 and isinstance(row[0], native.Atom) and native.val(row[0]) == tag
        and isinstance(row[1], list) and len(row[1]) == 2
        and isinstance(row[1][0], native.Atom) and not row[1][0].quoted and native.val(row[1][0]) == identity
        and isinstance(row[name_slot], native.Atom) and row[name_slot].quoted
        and native.val(row[name_slot]) == name
    ]
    if len(matches) != 1 or native.render(matches[0][11]) != native.render(binding):
        raise ValueError('Cannot prove native standard table binding for ' + name)
    return matches[0]


def rows(tree):
    pending = [tree]
    while pending:
        row = pending.pop()
        yield row
        pending.extend(item for item in row if isinstance(item, list))


def corrections(root):
    collections = native_form_bindings.owners()[KIND]['standard_collections']
    parents = {child: parent for parent in root.iter() for child in parent}
    for control in root.iter(Q + 'InputField'):
        path = control.find(Q + 'DataPath')
        if path is None or not path.text:
            continue
        table = parents.get(control)
        while table is not None and table.tag != Q + 'Table':
            table = parents.get(table)
        if table is None or not table.get('name'):
            continue
        table_path = table.findtext(Q + 'DataPath', '')
        collection = collections.get(table_path.removeprefix('Object.')) if table_path.startswith('Object.') else None
        if not collection:
            continue
        prefix = 'Object.' + table.get('name') + '.'
        column = path.text.removeprefix(prefix)
        if path.text.startswith(prefix) and column in collection['columns'] and prefix != table_path + '.':
            yield table, table_path, control, path, table_path + '.' + column


def recover(raw, load_native):
    """Repair only a measured alias with separate matching native table and column."""
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe managed form XML')
    root, scopes = xml_namespaces.parse(text)
    edits = list(corrections(root)) if root.tag == Q + 'Form' else []
    if not edits:
        return raw
    owner, stream = load_native()
    paths = forms.object_paths(owner, KIND)
    form = forms.interface(stream)
    main = [entry for entry in forms.attribute_entries(form)
            if native.val(entry[3]) == 'Object' and native.val(entry[10]) == '1']
    if (len(main) != 1 or native.render(main[0][1]) != '{1}'
            or forms.single_reference_id(main[0][5]) not in paths.main_types.values()):
        raise ValueError('Standard table layout lacks a proven native main attribute')
    controls = list(rows(form[1]))
    tables = {}
    for table, table_path, control, path, canonical in edits:
        if table_path not in paths.tables or canonical not in paths:
            raise ValueError('Standard table path is unavailable in the native calculation plan: ' + canonical)
        if table not in tables:
            tables[table] = list(rows(native_control(controls, table, TABLE, paths[table_path])))
        native_control(tables[table], control, INPUT, paths[canonical])
        path.text = canonical
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def native_owner(body, oid, form_id, name, platform):
    _, groups, _ = native_collections.groups(body, oid, KIND, platform)
    form_class = metadata_identifiers.class_id(KIND + 'Form')
    if form_id not in groups.get(form_class, ()):
        raise ValueError('Managed form is absent from the native calculation plan')
    parsed = native.Parser(body.decode('utf-8-sig')).documents()
    native_identity.common_identity(parsed, oid, name)
    return parsed[0]


def replace_index(directory, source, edits, *, versions=None):
    path = export_files.export_path(directory, module_asset_export.INDEX)
    if not path.is_file() or path.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Missing or oversized managed form export index')
    lines = path.read_text(encoding='utf-8').splitlines()
    if lines[:2] != [module_asset_export.INDEX_HEADER, 'base\t' + limits.file_digest(source)]:
        raise ValueError('Managed form export index belongs to another CF')
    remaining = set(edits)
    stamps = {}
    for position, line in enumerate(lines):
        fields = line.split('\t')
        if len(fields)==3 and fields[0]=='version' and versions is not None and fields[1] in versions:
            if fields[1] in stamps:
                raise ValueError('Duplicate managed form index version: ' + fields[1])
            stamps[fields[1]] = fields[2]
        if len(fields) != 4 or fields[3] not in edits:
            continue
        name = fields[3]
        key, before, after = edits[name]
        if before is None or name not in remaining or fields[:2] != [sha256(before).hexdigest(), key]:
            raise ValueError('Managed form index entry differs from its export: ' + name)
        remaining.remove(name)
        if after is None:
            lines[position] = None
        else:
            fields[0] = sha256(after).hexdigest()
            lines[position] = '\t'.join(fields)
    if remaining:
        import uuid

        for name in sorted(remaining):
            key,before,after = edits[name]
            if (before is not None or after is None or versions is None or key not in versions
                    or stamps.get(key)!=uuid.UUID(versions[key]).bytes_le.hex()+'00000000'):
                raise ValueError('Managed form path lacks a verified export index entry: ' + name)
            lines.append(f'{sha256(after).hexdigest()}\t{key}\t0.0\t{name}')
    return path, '\n'.join(line for line in lines if line is not None) + '\n'


def supplement(source, directory, platform, report, *, indexed):
    from crs_tools.formats.cf_records import open_cf_records

    entries = report.get('export', {}).get('storage', {}).get('entries', ())
    outputs = {}
    layouts = []
    for row in entries:
        if row.get('disposition') != 'supported' or row.get('part_count') != 1:
            continue
        key = row['logical_key']
        for name in row['outputs']:
            if not name.startswith(FOLDER + '/'):
                continue
            if name in outputs:
                raise ValueError('Conflicting calculation form export path: ' + name)
            outputs[name] = key
            if key.endswith('.0') and PurePosixPath(name).match(FOLDER + '/*/Forms/*/Ext/Form.xml'):
                layouts.append(name)
    if not layouts:
        return
    directory = Path(directory).resolve()
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Calculation forms were exported from another CF or directory')

    def read_xml(name):
        path = export_files.export_path(directory, name)
        if not path.is_file() or path.stat().st_size > limits.get('export_file_bytes'):
            raise ValueError('Missing or oversized calculation form XML: ' + name)
        return path.read_bytes()

    edits = {}
    with open_cf_records(source, file_backed=True) as read:
        for name in layouts:
            path = PurePosixPath(name)
            folder, owner, _, form, _, _ = path.parts
            declaration = f'{folder}/{owner}/Forms/{form}.xml'
            owner_path = f'{folder}/{owner}.xml'
            key = outputs[name]
            oid, form_id = outputs.get(owner_path), outputs.get(declaration)
            before = read_xml(name)

            def load_native():
                if oid is None or form_id is None or form_id + '.0' != key:
                    raise ValueError('Calculation form export lacks registered declarations: ' + name)
                export_coverage.declaration_node(ET.fromstring(read_xml(declaration)), form_id, 'Form', form)
                form_body = native.Parser(read(form_id)[1].decode('utf-8-sig')).documents()
                native_identity.common_identity(form_body, form_id, form)
                body = native_owner(read(oid)[1], oid, form_id, owner, platform)
                return body, read(key)[1]

            after = recover(before, load_native)
            if after != before:
                edits[name] = (key, before, after)
    index = replace_index(directory, source, edits) if edits and indexed else None
    for name, (_, _, after) in edits.items():
        export_files.export_path(directory, name).write_bytes(after)
    if index is not None:
        index[0].write_bytes(index[1].encode('utf-8'))
