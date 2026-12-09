"""Use the stock attribute exporter for typed accounting flags in legacy charts."""

from pathlib import Path
import tempfile

import compiled_graph
import configuration_export
import export_coverage
import metadata_structure
import module_asset_export
import native_inline
import native_metadata as native
import native_object_profiles
import platform_profiles
import repository_cache
import resource_limits as limits
import xml_compare
import xml_namespaces


KIND = 'ChartOfAccounts'
Q = configuration_export.Q
SCOPES = ('AccountingFlag', 'ExtDimensionAccountingFlag')
EXTRA_PROPERTIES = {'Indexing': 'DontIndex', 'FullTextSearch': 'Use'}


def project(body, root, platform):
    """Move flag wrappers into the ordinary attribute collection of a temporary body."""
    document, = native.Parser(body.decode('utf-8-sig')).documents()
    owner = compiled_graph.common_identity([document], root)
    rules = {row['xml_name']: row['native'] for row in metadata_structure.profile(KIND)['collections']}
    profile = native_object_profiles.layout(KIND, platform)['inline_collections']
    attrs = native_inline.at(document, rules['Attribute']['path'])
    attributes = native_inline.entries(document, rules['Attribute'])
    occupied = {native.val(row[0][1][1][1][2]).casefold() for row in attributes}
    flags = {}
    typed = False
    for tag in SCOPES:
        group = native_inline.at(document, rules[tag]['path'])
        names = set()
        for flag in native_inline.entries(document, rules[tag]):
            record, tail = flag
            marker, common, history = record
            if (native.val(tail) != '0' or native.val(marker) != '6'
                    or native.val(common[0]) != '27' or native.val(history) not in ('0', '1')
                    or any(field.quoted for field in (tail, marker, common[0], history))):
                raise ValueError('Unrecognized native accounting flag wrapper')
            identity, pattern = common[1][1:3]
            key = compiled_graph.identifier(native.val(identity[1][2]))
            title = native.val(compiled_graph.common_identity(common, key)[2])
            if key in flags or title.casefold() in names or not isinstance(pattern, list) or len(pattern) < 2:
                raise ValueError('Ambiguous accounting flag identity or type')
            if native.val(pattern[0]) != 'Pattern' or not pattern[0].quoted:
                raise ValueError('Unrecognized accounting flag type')
            typed |= native.render(pattern) != '{"Pattern",{"B"}}'
            temporary = 'CRSFlag' + key.replace('-', '')
            while temporary.casefold() in occupied:
                temporary += '_'
            occupied.add(temporary.casefold())
            names.add(title.casefold())
            flags[key] = (tag, title, temporary)
            attribute, = native.Parser(profile['Attribute']['template']).documents()
            attribute[0][1] = common
            attribute[0][4] = history
            identity[2] = native.atom(temporary, True)
            attrs.append(attribute)
        group[1:] = [native.atom(0)]
    if not typed:
        return None
    attrs[1] = native.atom(len(attrs) - 2)
    return native.val(owner[2]), native.native_body_bytes([document]), flags


def try_project(body, root, platform):
    if not platform_profiles.legacy(platform):
        return None
    try:
        return project(body, root, platform)
    except (ValueError, IndexError, TypeError):
        return None


def restore_declaration(raw, root, owner_name, flags):
    """Publish only the owner declaration, with flags in their original scopes and order."""
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    tree, scopes = xml_namespaces.parse(text)
    node = export_coverage.declaration_node(tree, root, KIND, owner_name)
    children = node.find(Q + 'ChildObjects')
    if children is None:
        raise ValueError('Projected chart declaration lost its child objects')
    recovered = {}
    for child in list(children):
        key = child.get('uuid')
        if key not in flags:
            if child.tag.removeprefix(Q) in SCOPES:
                raise ValueError('Projected chart has an unexpected flag')
            continue
        tag, title, temporary = flags[key]
        props = child.find(Q + 'Properties')
        if (key in recovered or child.tag != Q + 'Attribute' or props is None
                or props.findtext(Q + 'Name') != temporary or props.find(Q + 'Type') is None):
            raise ValueError('Projected attribute differs from the native accounting flag')
        for name, value in EXTRA_PROPERTIES.items():
            fields = props.findall(Q + name)
            if len(fields) != 1 or fields[0].text != value:
                raise ValueError('Unexpected property in projected accounting flag')
            props.remove(fields[0])
        props.find(Q + 'Name').text = title
        child.tag = Q + tag
        children.remove(child)
        recovered[key] = child
    if recovered.keys() != flags.keys():
        raise ValueError('Projected chart declaration omitted an accounting flag')
    children.extend(recovered[key] for key in flags)
    order = {Q + row['xml_name']: index for index, row in enumerate(metadata_structure.profile(KIND)['collections'])}
    if any(child.tag not in order for child in children):
        raise ValueError('Projected chart declaration contains an unknown child collection')
    children[:] = sorted(children, key=lambda child: order[child.tag])
    return xml_namespaces.render(tree, text, scopes).encode('utf-8')


def supplement(compiler, source, directory, platform, report, *, indexed):
    from export_snapshot import write_files
    from ibcmd_backend import open_cf_records, replace_records

    exported = report.get('export', {})
    storage = exported.get('storage', {})
    entries = storage.get('entries', ())
    candidates = {row['logical_key']: row for row in entries if row['disposition'] == 'opaque'
                  and not row['outputs'] and 'metadata_source.chartofaccounts.' in (row.get('message') or '')}
    if not candidates or not platform_profiles.legacy(platform):
        return report
    directory = Path(directory).resolve()
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Chart export report belongs to another CF or directory')

    before = Path(source).stat()
    projections = {}
    with open_cf_records(source, file_backed=True) as read:
        for key, row in candidates.items():
            if row['logical_name'] != key or row['part_count'] != 1:
                continue
            try:
                if compiled_graph.identifier(key) != key:
                    continue
                value = try_project(read(key)[1], key, platform)
            except ValueError:
                continue
            if value is not None:
                projections[key] = value
        if not projections:
            return report
        versions = repository_cache.versions(read('versions')[1]) if indexed else {}

    recovered = {}
    with tempfile.TemporaryDirectory(prefix='chart-flags-', dir=compiler.work) as temporary:
        projection = Path(temporary)/'projection.cf'
        output = Path(temporary)/'xml'
        replace_records(source, projection, {key: value[1] for key, value in projections.items()}, file_backed=True)
        projected = compiler._stock_export(projection, output, platform, allow_partial=True, indexed=False)
        rows = projected['export']['storage']['entries']
        for key, (owner, _, flags) in projections.items():
            matching = [row for row in rows if row['logical_key'] == key]
            if len(matching) != 1 or matching[0]['disposition'] != 'supported':
                continue
            path = configuration_export.folder(KIND) + '/' + owner + '.xml'
            row = matching[0]
            if (row['logical_name'] != key or row['part_count'] != 1 or row['outputs'] != [path]
                    or sum(path in row['outputs'] for row in rows) != 1):
                raise ValueError('Projected chart changed its declaration path or ownership')
            actual = module_asset_export.export_path(output.resolve(), path)
            if not actual.is_file() or actual.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Missing or oversized projected chart declaration')
            recovered[key] = (path, restore_declaration(actual.read_bytes(), key, owner, flags))

    if not recovered:
        return report
    files = {path: raw for path, raw in recovered.values()}
    claimed = {path.casefold() for row in entries for path in row['outputs']}
    if len({path.casefold() for path in files}) != len(recovered) or any(path.casefold() in claimed for path in files):
        raise ValueError('Recovered chart declaration conflicts with the original export')
    for path in files:
        module_asset_export.export_path(directory, path)
    index = module_asset_export.index_additions(directory, source, recovered, versions) if indexed else None
    after = Path(source).stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError('The source CF changed during accounting flag export')
    write_files(directory, files, exclusive=True)
    if index is not None:
        path, text = index
        path.write_text(text, encoding='utf-8')
    for key, (path, _) in recovered.items():
        candidates[key].update(disposition='supported', outputs=[path], message='Recovered typed accounting flags')
    storage['opaque'] -= len(recovered)
    storage['supported'] += len(recovered)
    exported['files_written'] += len(recovered)
    return report
