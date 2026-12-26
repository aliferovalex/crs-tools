"""Selective platform export for a complete, pinned Git baseline."""
from contextlib import ExitStack
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.changes import partial_delta_inventory
from crs_tools.cache import shared_native
from crs_tools.compiler import platform_export
from crs_tools.exports import export_snapshot, object_rows, partial_vendor_support as vendor
from crs_tools.exports.configuration_inventory import index_files
from crs_tools.exports.export_coverage import declaration_node, require_complete_export
from crs_tools.formats import cf_records
from crs_tools.formats.xml_qnames import DUMP_INFO, MD
from crs_tools.metadata import metadata_structure, native_asset_owners
from crs_tools.repository import cf_versions
from crs_tools.storage import workspace_index
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import historical_xml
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


def blocks(raw, inventory=None):
    """Keep Designer's exact encoding, whitespace, nested fields and sort order."""
    fmt, names, versions = inventory or designer_inventory(raw)
    root = ET.fromstring(raw)
    group = root.find(DUMP_INFO+'ConfigVersions')
    spans = list(re.finditer(rb'(?m)^([ \t]*)<Metadata\b[^>\r\n]*\bconfigVersion="([0-9a-fA-F]{40})"', raw))
    if (group is None or not fmt or not spans or len(spans) != len(group)
            or len(spans) != len(versions) or len(root) != 1):
        raise ValueError('Unsupported hierarchical version inventory')
    end = raw.rfind(b'</ConfigVersions>')
    end = raw.rfind(b'\n', 0, end) + 1
    sections = {}
    for i, (node, match) in enumerate(zip(group, spans)):
        key = node.get('id')
        if (key not in versions or node.tag != DUMP_INFO+'Metadata'
                or versions[key] != match[2].decode().lower()):
            raise ValueError('Ambiguous platform version block')
        stop = spans[i+1].start() if i+1 < len(spans) else end
        sections[key] = (raw[match.start():match.start(2)], raw[match.end(2):stop])
    return raw[:spans[0].start()], sections, raw[end:], names, versions


def merge_dump(previous, target, versions):
    start, old, end, names, prior = previous
    prefix, current, suffix, labels, _ = target
    if (start != prefix or end != suffix or any(labels.get(k) != name for k,name in names.items())
            or not versions.keys() <= current.keys()):
        raise ValueError('Historical metadata path or platform format changed')
    expected = {**prior, **versions}
    def block(k):
        left, right = current[k] if k in versions else old[k]
        return left + expected[k].encode() + right
    raw = start + b''.join(block(k) for k in current if k in expected) + end
    if export_snapshot.version_map({DUMP:raw}) != expected:
        raise ValueError('Historical XML versions differ from selected records')
    return raw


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


def verified_outputs(files, before, records, allowed, streams, state, cf, *, reader=None):
    if streams and reader:
        image = {key:reader(key)[1] for key in streams}
    elif streams and isinstance(cf, shared_native.SharedCache):
        with cf.reader(state) as read:
            image = {key:read(key)[1] for key in streams}
    else:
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


def try_declaration(before, after, original, record):
    try:
        return historical_xml.declaration(before, after, original, record)
    except (ValueError, ET.ParseError, IndexError, TypeError):
        return None


def project_owner(record, obj, keys, routes, inputs, module_projector, *, render=None):
    """Project an owner atomically. Fetch/verify inputs outside the codec fallback."""
    oid = record['id']
    edits = {}
    for key in sorted(keys):
        body = key == oid
        route = record if body else routes.get(key)
        if not body and (not route or route['owner_id'] != oid
                         or route['codec'] not in ('Module', 'ManagedForm')):
            return None
        path = route['path']
        if path in edits:
            raise ValueError('Ambiguous direct output: '+path)
        pair = inputs(key, path)
        if body:
            value = None
            if pair and pair[1] is not None:
                original, before, after = pair
                value = try_declaration(before, after, original, record)
            if value is None and render:
                value = render(pair[2] if pair else None)
            if value is None:
                return None
            edits[path] = value
            continue
        if pair is None:
            return None
        original, before, after = pair
        if route['codec'] == 'Module':
            value = module_projector(oid, obj['class_id'], key, path, original, before, after)
            if not value or not value.decode('utf-8-sig'):
                return None
        else:
            if before is None:
                return None
            try:
                value = historical_xml.form(before, after, original)
            except (ValueError, ET.ParseError, IndexError, TypeError):
                return None
        edits[path] = value
    return edits


def combine(changes, extra):
    overlap = changes.keys() & extra.keys()
    if overlap:
        raise ValueError('Overlapping XML projections: '+min(overlap))
    changes.update(extra)


def remaining(owners, streams, objects, direct):
    """Keep declarations with their streams, including when a direct owner is unchanged."""
    if not direct.keys() <= owners:
        raise ValueError('Direct owner outside platform inventory')
    selected = owners - direct.keys()
    pending = {key for oid in selected for key in objects[oid]['externals'] if key in streams}
    proven = {key for oid in direct for key in objects[oid]['externals'] if key in streams}
    if pending & proven or pending | proven != streams:
        raise ValueError('Incomplete or ambiguous direct stream ownership')
    return selected, pending


def _direct(source, files, raw, previous, old, old_cf, state, store, projector, permitted, *, config=None):
    fmt, names, prior = previous
    wanted = cf_versions.expected_versions(state)
    changed = {k for k in prior if k in wanted and wanted[k] != prior[k]}
    objects = state['objects']
    added = objects.keys() - old['objects'].keys()
    parents = {objects[k]['parent_id'] for k in added}
    eligible = {oid for oid, obj in objects.items()
                if oid in old['objects'] and oid in names and oid not in parents
                and (oid in changed or not changed.isdisjoint(obj['externals']))
                and obj['externals'].keys() == old['objects'][oid]['externals'].keys()}
    if not eligible:
        return {}, None
    stable = (old['entries'].keys() == state['entries'].keys()
              and old['objects'].keys() == objects.keys() and prior.keys() <= wanted.keys()
              and not (wanted.keys() - prior.keys() - permitted))
    sections = None
    if stable:
        try:
            sections = blocks(raw, previous)
        except ValueError:
            return {}, None
    declarations = {}
    for oid in eligible:
        path = declaration(names[oid])[0]
        declarations[path] = frozen_bytes(source, path, files[path])
    records, _ = _declarations(declarations, files, names, eligible, state, set())
    routes = native_asset_owners.routes(records)
    direct = {}
    with ExitStack() as stack:
        read = stack.enter_context(store.reader(state))
        read_old = None
        if old_cf.is_file():
            read_old = stack.enter_context(cf_records.open_cf_records(
                old_cf, expected_names=old['entries'], file_backed=True))
        elif stable or store.has_previous():
            read_old = stack.enter_context(store.reader(old, previous=True))

        def inputs(key, path):
            if path not in files:
                return None
            original = declarations[path] if path in declarations else frozen_bytes(source, path, files[path])
            before = None
            if read_old:
                before = read_old(key)[1]
                if cf_versions.digest(before) != old['entries'][key]:
                    raise ValueError('Previous native checksum mismatch')
            return original, before, read(key)[1]

        for oid in eligible:
            obj = objects[oid]
            keys = obj['externals'].keys() & changed
            if old['entries'][oid] != state['entries'][oid]:
                keys.add(oid)
            if not keys:
                continue
            replacement = None

            def render(raw_body):
                nonlocal replacement
                if sections is None or not config:
                    return None
                result = object_rows.render(config, records[oid], obj, raw_body, sections,
                                            source, files, state, read, changed)
                if result is None:
                    return None
                xml, replacement = result
                return xml

            edits = project_owner(records[oid], obj, keys, routes, inputs, projector, render=render)
            if edits is not None:
                direct[oid] = edits
                if replacement:
                    sections[1][oid] = replacement
    if stable:
        current = fmt, names, {k:wanted[k] for k in prior}
        owners, streams, _ = _selection(previous, current, old, state)
        if direct.keys() == owners:
            remaining(owners, streams, objects, direct)
            changes = {DUMP:merge_dump(sections, sections, current[2])}
            for edits in direct.values():
                combine(changes, edits)
            return direct, changes
    return direct, None


def _templates(raw, previous, old, state):
    """Only leaf payloads immediately following their unchanged declaration."""
    names = previous[1]
    result = {}
    owner = None
    for key, name in names.items():
        if (owner in old['objects'] and name == names[owner]+'.Template'
                and key in old['objects'][owner]['externals']
                and old['objects'][owner] == state['objects'].get(owner)
                and all(old['entries'][k] == state['entries'].get(k) and
                        old.get('packed_entries', {}).get(k) == state['packed_entries'][k]
                        for k in (owner, key))):
            result[owner] = key
        owner = key
    if not result:
        return None
    try:
        sections = blocks(raw, previous)
    except ValueError:
        return None
    return sections, result


def _restore_templates(raw, projection):
    old, omitted = projection
    start, current, end, names, versions = blocks(raw)
    if start != old[0] or end != old[2]:
        raise ValueError('Platform inventory format changed')
    inserts = {}
    for owner, key in omitted.items():
        if (owner not in current or key in current or current[owner] != old[1][owner]
                or versions[owner] != old[4][owner] or names[owner] != old[3][owner]):
            raise ValueError('Changed template registration in platform inventory')
        left, right = old[1][key]
        inserts[owner] = left + old[4][key].encode() + right
    return start + b''.join(left + versions[k].encode() + right + inserts.get(k,b'')
                            for k,(left,right) in current.items()) + end


def replacements(source, files, basis, old_cf, state, cf, config, *, store=None, module_projector=None):
    if DUMP not in files:
        raise ValueError('Complete Git delta requires a versioned hierarchical dump')
    index = old_cf.with_name(workspace_index.NATIVE)
    raw = index.read_bytes()
    if basis.get('cache_index_sha256') and cf_versions.digest(raw) != basis['cache_index_sha256']:
        raise ValueError('Previous native index checksum mismatch')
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
    raw = frozen_bytes(source, DUMP, files[DUMP])
    previous = _inventory(raw, old, permitted)
    if old['entries'] == state['entries'] and old['objects'] == state['objects']:
        return {}, current_feature
    if store and not cf.exists():
        direct = {}
        if module_projector:
            direct, complete = _direct(source, files, raw, previous, old, old_cf, state, store, module_projector, permitted, config=config)
            if complete is not None:
                return complete, current_feature
        projection = (_templates(raw, previous, old, state)
                      if platform_export.tool_name(exporter(config)) == 'designer' else None)
        while True:
            with TemporaryDirectory(prefix='input-', dir=cf.parent) as temp:
                path = Path(temp)/'selection.cf'
                with timed('native.context'):
                    store.restore_context(state, path, omit=set(projection[1].values()) if projection else set())
                try:
                    return project(files, previous, old, state, path, config, permitted,
                                   projection=projection, direct=direct), current_feature
                except platform_export.PlatformExportError:
                    # Only a platform refusal may retry once. Never bypass an integrity failure.
                    if not projection:
                        raise
                    projection = None
    return project(files, previous, old, state, cf, config, permitted), current_feature


def project(files, previous, old, state, cf, config, permitted, *, selection=None, projection=None, direct=None):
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
                if projection:
                    target = _restore_templates(target, projection)
                current = _inventory(target, state, permitted)
                if selection is None:
                    owners, streams, selection = _selection(previous, current, old, state)
                    added = state['objects'].keys() - old['objects'].keys()
                else:
                    owners, streams, added = selection
                if direct:
                    owners, streams = remaining(owners, streams, state['objects'], direct)
                    if not added <= owners:
                        raise ValueError('Missing platform registration')
                selection = sorted({current[1][k] for k in owners | streams})
            with timed('xml.project'):
                session.objects(xml, selection)
                output = index_files(xml)
                if len(output) >= len(files)-1:
                    raise ValueError('Expected only selected platform outputs')
                image = state
                if projection:
                    omit = set(projection[1].values())
                    image = dict(state, entries={k:v for k,v in state['entries'].items() if k not in omit})
                changes = _outputs(output, files, current[1], owners, streams, image, cf, added)
                for edits in (direct or {}).values():
                    combine(changes, edits)
                changes[DUMP] = target
                return changes
