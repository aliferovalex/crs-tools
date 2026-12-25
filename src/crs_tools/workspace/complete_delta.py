"""Selective platform export for a complete, pinned Git baseline."""
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.changes import partial_delta_inventory
from crs_tools.cache import shared_native
from crs_tools.compiler import platform_export
from crs_tools.exports import export_snapshot, partial_vendor_support as vendor
from crs_tools.exports.configuration_inventory import index_files
from crs_tools.exports.export_coverage import declaration_node, require_complete_export
from crs_tools.formats import cf_records
from crs_tools.formats.xml_qnames import DUMP_INFO, MD
from crs_tools.metadata import metadata_structure, native_asset_owners
from crs_tools.repository import cf_versions
from crs_tools.storage import workspace_index
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace.timing import stage as timed


DUMP = 'ConfigDumpInfo.xml'


def exporter(config):
    if config.get('platform_executable'):
        return platform_export.executable_path(config['platform_executable'])
    for candidate in (config.get('cf_exporter'), config.get('designer')):
        if candidate and Path(candidate).stem.lower() == '1cv8':
            return platform_export.executable_path(candidate)
    raise ValueError('Complete Git delta requires platform_tool or a configured Designer')


def _inventory(raw, state, permitted=()):
    result = designer_inventory(raw)
    versions = result[2]
    export_snapshot.check_versions(versions, cf_versions.expected_versions(state), permitted,
                                   error='platform inventory differs from native versions')
    return result


def designer_inventory(raw):
    versions = export_snapshot.version_map({DUMP: raw})
    root = ET.fromstring(raw)
    names = {r.get('id'): r.get('name') for r in root.iter(DUMP_INFO+'Metadata')
             if r.get('configVersion') is not None}
    if any(not name or not all(p.isidentifier() for p in name.split('.')) for name in names.values()):
        raise ValueError('Unsafe or missing platform object name')
    return root.get('version'), names, versions


def _selection(previous, current, old, state):
    fmt, names, versions = previous
    new_fmt, target, incoming = current
    if not fmt or fmt != new_fmt or any(target.get(k) != name for k,name in names.items()):
        raise ValueError('Platform format, membership or metadata paths changed')
    changed = {k for k in incoming if versions.get(k) != incoming[k]}
    if (not old['entries'].keys() <= state['entries'].keys()
            or any(old['entries'][k] != state['entries'][k]
                   for k in old['entries'].keys() - changed - {'versions'})):
        raise ValueError('Changed native content outside the version delta')
    owners = {oid for oid, row in state['objects'].items()
              if oid in changed or not changed.isdisjoint(row['externals'])}
    entries = {k:dict(owner_id=oid) for oid,obj in old['objects'].items() for k in obj['externals']}
    parents = partial_delta_inventory.owners(old['objects'], state['objects'], state['root_id'], entries)
    if not parents <= owners:
        raise ValueError('Missing changed registration owner')
    selected = changed | owners
    if not selected or selected == incoming.keys():
        raise ValueError('Expected a nonempty selective platform export')
    return owners, changed - owners, sorted({target[k] for k in selected})


def declaration(name):
    parts = name.split('.')
    if len(parts) % 2:
        raise ValueError('Unsupported platform declaration path')
    path = 'Configuration' if parts[0] == 'Configuration' else '/'.join(
        metadata_structure.folder(p) if i % 2 == 0 else p for i, p in enumerate(parts))
    return path+'.xml', parts[-2], parts[-1]


def _declarations(files, before, names, owners, state, added):
    records = {}
    allowed = set()
    for oid in owners:
        path, kind, label = declaration(names[oid])
        raw = files.get(path)
        if not raw or (path not in before) != (oid in added) or b'<!DOCTYPE' in raw.upper():
            raise ValueError('Missing platform declaration: '+path)
        node = declaration_node(ET.fromstring(raw), oid, kind, label)
        records[oid] = dict(id=oid, kind=kind, path=path, node=node, name=label)
        allowed.add(path)
    for oid in added:
        obj = state['objects'][oid]
        parent = records.get(obj['parent_id'])
        row = records[oid]
        if not parent or metadata_structure.bound_class_id(dict(row, parent_id=obj['parent_id']),records) != obj['class_id']:
            raise ValueError('Unverified new object class or parent')
        registered = parent['node'].findall(MD+'ChildObjects/'+MD+row['kind'])
        if sum(item.text == row['name'] for item in registered) != 1:
            raise ValueError('Unverified new object registration')
    return records, allowed


def _outputs(files, before, names, owners, streams, state, cf, added=()):
    records, allowed = _declarations(files, before, names, owners, state, added)
    return verified_outputs(files, before, records, allowed, streams, state, cf)[0]


def verified_outputs(files, before, records, allowed, streams, state, cf):
    image = cf_records.read_records(cf, streams, expected_names=state['entries']) if streams else {}
    if any(cf_versions.digest(raw) != state['entries'][key] for key, raw in image.items()):
        raise ValueError('Selected native stream checksum mismatch')
    scoped = {p: files[p] for p in files if not vendor.vendor_path(p)}
    bindings = require_complete_export(image, records, scoped)
    if streams != set(bindings.values()):
        raise ValueError('Incomplete selected stream representation')
    allowed.update(bindings)
    routes = native_asset_owners.routes(records)
    for key in streams:
        route = routes.get(key)
        if route is None:
            raise ValueError('Missing stream owner')
        prefix = route['path'].rsplit('/', 1)[0]+'/'
        if any(p.startswith(prefix) and native_asset_owners.matches(route, p)
               and bindings.get(p) != key for p in before):
            raise ValueError('Cannot retain obsolete stream companions')
    for path in files.keys() - allowed:
        if path not in before or files.identity(path)[1] != before[path]['sha256']:
            raise ValueError('Unexpected platform output outside delta: '+path)
    return {path: files[path] for path in allowed}, image


def permitted_gaps(source, files, basis):
    support = {k:None for k in files if vendor.vendor_path(k)}
    if support:
        for path in ('Configuration.xml', vendor.LIST_PATH):
            support[path] = frozen_bytes(source, path, files[path])
    bindings = vendor.embedded_bindings(support)
    permitted = vendor.permitted_version_gap(bindings)
    if basis.get('root_feature'):
        permitted.add(basis['root_feature']['key'])
    return permitted, bindings


def replacements(source, files, basis, old_cf, state, cf, config, *, store=None):
    if DUMP not in files:
        raise ValueError('Complete Git delta requires a versioned hierarchical dump')
    index = old_cf.with_name(workspace_index.NATIVE)
    raw = index.read_bytes()
    old = workspace_index.decode(index, raw)
    if (old['generation'] != basis['cache_generation']
            or any(old[k] != basis[k] for k in ('root_id','platform','repository_id','repository_version','cf_sha256'))):
        raise ValueError('Previous native index differs from pinned XML')
    permitted, bindings = permitted_gaps(source, files, basis)
    current_feature = None
    if basis.get('root_feature'):
        prior = shared_native.root_feature(old, store, previous=True)
        current_feature = shared_native.root_feature(state, store)
        if (prior != basis['root_feature'] or not current_feature or
                any(prior[k] != current_feature[k] for k in ('root_id','key','version','sha256'))):
            raise ValueError('Changed native root .d requires a verified full export')
        permitted.add(prior['key'])
    if any(old['entries'].get(k) != state['entries'].get(k) for k in bindings.values()):
        raise ValueError('Changed vendor support is outside the selective export')
    previous = _inventory(frozen_bytes(source, DUMP, files[DUMP]), old, permitted)
    if old['entries'] == state['entries'] and old['objects'] == state['objects']:
        return {}, current_feature
    return project(files, previous, old, state, cf, config, permitted), current_feature


def project(files, previous, old, state, cf, config, permitted, *, selection=None):
    timeout = config.get('compiler_timeout_seconds') or 240
    with TemporaryDirectory(prefix='delta-', dir=cf.parent) as temp:
        work = Path(temp)
        info, xml = work/'info', work/'xml'
        info.mkdir()
        xml.mkdir()
        with platform_export.loaded(cf, work, exporter(config), timeout) as session:
            with timed('xml.inventory'):
                session.inventory(info)
                rows = index_files(info)
                if set(rows) != {DUMP}:
                    raise ValueError('Expected only the platform version inventory')
                target = rows[DUMP]
                current = _inventory(target, state, permitted)
                if selection is None:
                    owners, streams, selection = _selection(previous, current, old, state)
                    added = state['objects'].keys() - old['objects'].keys()
                else:
                    owners, streams, added = selection
                    selection = sorted({current[1][k] for k in owners | streams})
            with timed('xml.project'):
                session.objects(xml, selection)
                output = index_files(xml)
                if len(output) >= len(files)-1:
                    raise ValueError('Expected only selected platform outputs')
                changes = _outputs(output, files, current[1], owners, streams, state, cf, added)
                changes[DUMP] = target
                return changes
