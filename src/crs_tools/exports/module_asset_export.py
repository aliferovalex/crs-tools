"""Restore proven direct BSL streams omitted by the compiler's CF exporter."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import uuid
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_identity
from crs_tools.exports import export_coverage
from crs_tools.exports.export_snapshot import write_files
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_streams
from crs_tools.exports.export_files import export_path, export_paths
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits


INDEX = '.ibcmd/index.tsv'
INDEX_HEADER = '# ibcmd-rs tree index 2'
DIRECT_MODULE = re.compile(r'([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(\.[0-9a-f]+)')


def write_index(directory, base, platform, digests, bindings, versions=None):
    """Write a private tree index, forcing content verification on the next read."""
    dialect = '2.21' if tuple(map(int,platform.split('.')[:2])) >= (8,5) else '2.20'
    lines = [INDEX_HEADER, 'base\t'+limits.file_digest(base), 'dialect\t'+dialect, 'written\t0']
    for key, stamp in sorted((versions or {}).items()):
        if not DIRECT_MODULE.fullmatch(key) and str(uuid.UUID(key)) != key:
            raise ValueError('Invalid native export index key')
        lines.append('version\t'+key+'\t'+uuid.UUID(stamp).bytes_le.hex()+'00000000')
    for name, digest in sorted(digests.items()):
        if any(c in name for c in '\t\n\r'):
            raise ValueError('Invalid compiler index path')
        lines.append(digest+'\t'+bindings.get(name,'-')+'\t0.0\t'+name)
    index = directory/INDEX
    index.parent.mkdir()
    index.write_bytes(('\n'.join(lines)+'\n').encode())


def index_selected_forms(directory, source, platform, rows, selected, count):
    """Index only a verified fragment. Never invent an output for an opaque root."""
    from crs_tools.formats import cf_records

    if not platform.startswith('8.5.1.') or not selected:
        raise ValueError('Unsupported form export index profile')
    files = {path.relative_to(directory).as_posix():path for path in export_paths(directory)}
    bindings = {}
    for key, row in rows.items():
        for name in row['outputs']:
            if row['disposition']!='supported' or name in bindings or key in cf_versions.SERVICE:
                raise ValueError('Ambiguous form export index ownership')
            bindings[name] = key
    if (len(files)!=count or set(files)!=set(bindings)|{'ConfigDumpInfo.xml'}
            or 'ConfigDumpInfo.xml' in bindings or 'Configuration.xml' in files
            or sum(path.stat().st_size for path in files.values())>limits.get('export_total_bytes')
            or len(files)>limits.get('export_files')):
        raise ValueError('Incomplete scoped form export inventory')
    for key in selected:
        owner, _, suffix = key.partition('.')
        if suffix!='0' or len(rows.get(owner,{}).get('outputs',()))!=1:
            raise ValueError('Missing form owner declaration')
        declaration, = rows[owner]['outputs']
        identity = owner_declaration(directory, declaration, owner)
        if not identity or not identity[0].endswith('Form'):
            raise ValueError('Unverified form owner identity')
        layout = declaration.removesuffix('.xml')+'/Ext/Form.xml'
        module = layout.removesuffix('.xml')+'/Module.bsl'
        if bindings.get(layout)!=key or set(rows[key]['outputs'])-{layout,module}:
            raise ValueError('Unexpected scoped form stream outputs')
    stamps = cf_versions.versions(cf_records.read_records(source, {'versions'})['versions'])
    keys = rows.keys()-cf_versions.SERVICE
    if not keys<=stamps.keys():
        raise ValueError('Missing form index version')
    digests = {}
    for name in files:
        path = export_path(directory,name)
        if path.stat().st_size>limits.get('export_file_bytes'):
            raise ValueError('Oversized form index output')
        digests[name] = limits.file_digest(path)
    write_index(directory, source, platform, digests, bindings, {key:stamps[key] for key in keys})


def owner_declaration(directory, name, oid):
    path = export_path(directory, name)
    if not path.is_file() or path.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Missing or oversized module owner declaration: '+name)
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe module owner XML: '+name)
    root = ET.fromstring(text)
    prefix = export_coverage.Q
    if (root.tag != prefix+'MetaDataObject' or len(root) != 1
            or not root[0].tag.startswith(prefix) or root[0].get('uuid') != oid):
        return None
    kind = root[0].tag.removeprefix(prefix)
    node = export_coverage.declaration_node(root, oid, kind)
    object_name = node.findtext(prefix+'Properties/'+prefix+'Name')
    if kind == 'Configuration' or object_name != path.stem:
        return None
    return kind, object_name


def index_additions(directory, source, recovered, versions):
    index = export_path(directory, INDEX)
    if not index.is_file():
        raise ValueError('Missing module export index')
    original = index.read_text(encoding='utf-8')
    lines = original.splitlines()
    if (len(lines) < 4 or lines[0] != INDEX_HEADER
            or lines[1] != 'base\t'+limits.file_digest(source)
            or not lines[2].startswith('dialect\t')
            or not re.fullmatch(r'written\t[0-9]+', lines[3])):
        raise ValueError('Module export index belongs to another CF or format')
    wanted = {name.casefold() for name, _ in recovered.values()}
    stamps = {}
    for line in lines[4:]:
        fields = line.split('\t')
        if len(fields) == 3 and fields[0] == 'version':
            _, key, stamp = fields
            if key in recovered:
                if key in stamps:
                    raise ValueError('Duplicate module export index version: '+key)
                stamps[key] = stamp
        elif len(fields) == 4 and re.fullmatch(r'[0-9a-f]{64}', fields[0]):
            if fields[1] in recovered or fields[3].casefold() in wanted:
                raise ValueError('Recovered module conflicts with the original export index')
        else:
            raise ValueError('Invalid module export index row')
    additions = []
    for key, (name, raw) in recovered.items():
        if stamps.get(key) != uuid.UUID(versions[key]).bytes_le.hex()+'00000000':
            raise ValueError('Module export index version differs from the native CF: '+key)
        # A zero mtime makes ibcmd hash this exported file before loading it.
        additions.append(f'{sha256(raw).hexdigest()}\t{key}\t0.0\t{name}\n')
    return index, original.rstrip('\n')+'\n'+''.join(additions)


def supplement(source, directory, report, *, indexed=False):
    from crs_tools.formats.cf_records import open_cf_records

    exported = report.get('export', {})
    storage = exported.get('storage', {})
    rows = storage.get('entries', [])
    declarations = {}
    omitted = {}
    for row in rows:
        key = row['logical_key']
        if row['logical_name'] != key or row['part_count'] != 1:
            continue
        if row['disposition'] == 'supported' and len(row['outputs']) == 1 and row['outputs'][0].endswith('.xml'):
            declarations.setdefault(key, []).append(row['outputs'][0])
        elif row['disposition'] == 'opaque' and not row['outputs']:
            match = DIRECT_MODULE.fullmatch(key)
            if match:
                omitted.setdefault(match[1], []).append((key, match[2], row))
    omitted = {oid: records for oid, records in omitted.items() if len(declarations.get(oid, ())) == 1}
    if not omitted:
        return report

    directory = Path(directory).resolve()
    if (report.get('schema_version') != 1 or storage.get('schema_version') != 1
            or report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Module export report belongs to another CF, directory or format')
    claims = Counter(name.casefold() for row in rows for name in row['outputs'])
    candidates = {}
    for oid, records in omitted.items():
        name, = declarations[oid]
        if claims[name.casefold()] != 1:
            raise ValueError('Module owner declaration has competing native owners: '+name)
        owner = owner_declaration(directory, name, oid)
        if owner is None:
            continue
        kind, object_name = owner
        try:
            routes = native_streams.routes(kind)
        except ValueError:
            continue
        for key, suffix, row in records:
            route = routes.get(suffix)
            if route is None or route['codec'] != 'Module':
                continue
            path = native_streams.export_path(dict(kind=kind, path=name), route)
            if key in candidates:
                raise ValueError('Duplicate omitted module record: '+key)
            candidates[key] = (oid, object_name, path, row)
    if not candidates:
        return report

    recovered = {}
    owners = set()
    with open_cf_records(source, file_backed=True) as read:
        versions = cf_versions.versions(read('versions')[1])
        for key, (oid, object_name, path, _) in candidates.items():
            if key not in versions or oid not in versions:
                continue
            if oid not in owners:
                try:
                    definition = native.Parser(read(oid)[1].decode('utf-8-sig')).documents()
                    native_identity.common_identity(definition, oid, object_name)
                except ValueError:
                    continue
                owners.add(oid)
            try:
                module = export_coverage._module(read(key)[1])
            except (ValueError, UnicodeError):
                continue
            if module is None:
                continue
            raw = module.encode('utf-8-sig')
            if len(raw) > limits.get('export_file_bytes'):
                raise ValueError('Oversized recovered module: '+path)
            if claims[path.casefold()] or export_path(directory, path).exists():
                raise ValueError('Recovered module conflicts with the original export: '+path)
            claims[path.casefold()] += 1
            recovered[key] = (path, raw)
    if not recovered:
        return report

    if indexed:
        index, contents = index_additions(directory, source, recovered, versions)
    write_files(directory, dict(recovered.values()), exclusive=True, file_backed=True)
    if indexed:
        with index.open('w', encoding='utf-8', newline='\n') as output:
            output.write(contents)
    for key, (path, _) in recovered.items():
        candidates[key][3].update(disposition='supported', outputs=[path], message='Recovered native module text')
    storage['opaque'] -= len(recovered)
    storage['supported'] += len(recovered)
    exported['files_written'] += len(recovered)
    return report
