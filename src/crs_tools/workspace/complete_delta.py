"""Selective platform export for a complete, pinned Git baseline."""
from contextlib import ExitStack
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import NamedTuple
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
from crs_tools.workspace import complete_registrations, historical_xml
from crs_tools.workspace.timing import entering, history_call, stage as timed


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
    check_inventory(result[2], state, permitted)
    return result


def check_inventory(versions, state, permitted):
    export_snapshot.check_versions(versions, cf_versions.expected_versions(state), permitted,
                                   error='platform inventory differs from native versions')


def designer_inventory(raw):
    return _designer_inventory(*export_snapshot.parse_inventory(raw))


def _designer_inventory(root, versions):
    names = {r.get('id'): r.get('name') for r in root.iter(DUMP_INFO+'Metadata')
             if r.get('configVersion') is not None}
    if any(not name or not all(p.isidentifier() for p in name.split('.')) for name in names.values()):
        raise ValueError('Unsafe or missing platform object name')
    return root.get('version'), names, versions


class _VerifiedBlocks(NamedTuple):
    """Only independent, immutable Designer sections can cross a history step."""
    start: bytes
    sections: MappingProxyType
    end: bytes
    names: MappingProxyType
    versions: MappingProxyType


# Restrict the shortcut to self-contained Designer rows. XML validation is
# still done by parse_inventory, including for every replacement.
_CHILDREN = re.compile(rb'">\r\n(?:\t\t\t<Metadata name="[^"<>&\r\n]+" id="[^"<>&\r\n]+"/>\r\n)+\t\t</Metadata>\r\n')


def _independent(section, key, name):
    left, right = section
    return (left == f'\t\t<Metadata name="{name}" id="{key}" configVersion="'.encode()
            and (right == b'"/>\r\n' or _CHILDREN.fullmatch(right) is not None))


def _verified(start, sections, end, names, versions):
    return _VerifiedBlocks(start, MappingProxyType(sections), end,
                           MappingProxyType(names), MappingProxyType(versions))


def blocks(raw, inventory=None, *, history=False):
    """Keep Designer's exact encoding, whitespace, nested fields and sort order."""
    if history and inventory is not None:
        raise ValueError('Historical sections require a fresh XML inventory')
    if inventory is None:
        root, versions = export_snapshot.parse_inventory(raw)
        inventory = _designer_inventory(root, versions)
    else:
        root = ET.fromstring(raw)
    fmt, names, versions = inventory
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
    start, tail = raw[:spans[0].start()], raw[end:]
    if (history and start.endswith(b'<ConfigVersions>\r\n')
            and b'<!' not in start and b'<?' not in start.partition(b'<ConfigDumpInfo')[2]
            and tail.rstrip() == b'\t</ConfigVersions>\r\n</ConfigDumpInfo>'
            and all(_independent(pair, key, names[key]) and match[2] == versions[key].encode()
                    for (key, pair), match in zip(sections.items(), spans))):
        return _verified(start, sections, tail, names, versions)
    return start, sections, tail, names, versions


def merge_dump(previous, target, versions):
    return merge_blocks(previous, target, versions)[0]


def merge_blocks(previous, target, versions):
    """Return exact XML and its verified sections in the platform's order."""
    start, old, end, names, prior = previous
    prefix, current, suffix, labels, _ = target
    if (start != prefix or end != suffix or any(labels.get(k) != name for k,name in names.items())
            or not versions.keys() <= current.keys()):
        raise ValueError('Historical metadata path or platform format changed')
    expected = {**prior, **versions}
    selected = {k:current[k] if k in versions else old[k] for k in current if k in expected}
    if len(selected) != len(expected):
        raise ValueError('Historical XML versions differ from selected records')
    names = {k:labels[k] for k in selected}
    return _assemble(previous, selected, names, expected, versions)


def revision_blocks(previous, old, new, *, permitted=(), links=None, predefined=None, support_key=None):
    """Derive affected sections from adjacent verified CF views, never from the tip XML."""
    if (not isinstance(previous, _VerifiedBlocks) or new.number != old.number+1
            or new.version == old.version or old.source_generation != new.source_generation
            or old.header != new.header or any(old.state[k] != new.state[k]
                                                for k in ('root_id','platform','repository_id'))):
        raise ValueError('Unverified hierarchical inventory or foreign native revision')
    links = links or _dependencies(old.state, new.state)
    if (links.before.keys() != old.state['entries'].keys()
            or links.after.keys() != new.state['entries'].keys()):
        raise ValueError('Incomplete native revision')
    before = cf_versions.record_versions(old.state['objects'])
    after = cf_versions.record_versions(new.state['objects'])
    export_snapshot.check_versions(previous.versions, cf_versions._wire_versions(before), permitted,
                                   error='Historical source versions differ from native records')
    for key in before.keys() - previous.versions.keys():
        if (key not in old.state['objects'][old.state['root_id']]['externals']
                or after.get(key) != before[key]):
            raise ValueError('Unverified historical native exception')
        del after[key]
    wanted = {k:previous.versions[k] for k,v in after.items() if before.get(k) == v}
    wanted.update(cf_versions._wire_versions({k:v for k,v in after.items() if k not in wanted}))
    if predefined:
        # The checked .7 projection preserved the pinned declaration including nested fields.
        # Only the owner's version and the version of its Predefined section may change.
        edits = {k:v for k,v in wanted.items() if previous.versions.get(k) != v}
        streams = {oid+'.7' for oid in predefined}
        if (links.before != links.after or wanted.keys() != previous.versions.keys()
                or not streams <= edits.keys() <= streams | predefined.keys()
                or any(old.state['entries'][k] != new.state['entries'][k]
                       for k in links.before if k not in streams)):
            raise ValueError('Unverified change outside historical Predefined')
        for oid, name in predefined.items():
            label = 'ChartOfCharacteristicTypes.'+name
            if (links.after.get(oid+'.7') != oid or previous.names.get(oid) != label
                    or previous.names.get(oid+'.7') != label+'.Predefined'):
                raise ValueError('Foreign historical Predefined registration')
        return merge_blocks(previous, previous, edits)
    selected, names, changed = complete_registrations.revision(previous, old, new, links, wanted, support_key=support_key)
    return _assemble(previous, selected, names, wanted, changed)


def _assemble(previous, selected, names, expected, versions):
    start, _, end, _, _ = previous
    incremental = isinstance(previous, _VerifiedBlocks)
    changed = {}
    parts = []
    for key, (left, right) in selected.items():
        part = left + expected[key].encode() + right
        parts.append(part)
        if incremental and key in versions:
            changed[key] = part
    raw = start + b''.join(parts) + end
    del parts
    if incremental and all(_independent(selected[k], k, names[k]) for k in changed):
        # Parse exactly the bytes used in the output, in target order, even
        # when only nested registrations changed and the token stayed equal.
        fragment = start + b''.join(changed.values()) + end
        _check_merged(fragment, versions, changed, names)
        return raw, _verified(start, selected, end, names, expected)
    _check_merged(raw, expected, selected, names)
    return raw, (start, selected, end, names, expected)


def _check_merged(raw, expected, selected, labels):
    root, actual = export_snapshot.parse_inventory(raw)
    if actual != expected:
        raise ValueError('Historical XML versions differ from selected records')
    group = root.find(DUMP_INFO+'ConfigVersions')
    if (group is None or len(root) != 1 or len(group) != len(selected)
            or any(node.tag != DUMP_INFO+'Metadata' or node.get('configVersion') is None
                   or node.get('id') != k or node.get('name') != labels[k]
                   for k,node in zip(selected, group))):
        raise ValueError('Historical XML registrations differ from selected records')


def _dependencies(old, state):
    with timed('xml.dependencies'):
        return partial_delta_inventory.dependencies(old['objects'], state['objects'], state['root_id'])


def _selection(previous, current, old, state, links=None):
    fmt, names, versions = previous
    new_fmt, target, incoming = current
    if not fmt or fmt != new_fmt or any(target.get(k) != name for k,name in names.items()):
        raise ValueError('Platform format, membership or metadata paths changed')
    changed = {k for k in incoming if versions.get(k) != incoming[k]}
    if (not old['entries'].keys() <= state['entries'].keys()
            or any(old['entries'][k] != state['entries'][k]
                   for k in old['entries'].keys() - changed - {'versions'})):
        raise ValueError('Changed native content outside the version delta')
    links = links or _dependencies(old, state)
    owners = set(links.groups(changed))
    if not links.parents <= owners:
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
    bindings = vendor.frozen_bindings(source, files)
    permitted = vendor.permitted_version_gap(bindings)
    if basis.get('root_feature'):
        permitted.add(basis['root_feature']['key'])
    return permitted, bindings


def try_declaration(before, after, original, record):
    try:
        return historical_xml.declaration(before, after, original, record)
    except (ValueError, ET.ParseError, IndexError, TypeError):
        return None


def project_owner(record, obj, keys, routes, inputs, module_projector, *, render=None, form_outputs=()):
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
                # A module-only change must leave every other form slot intact.
                module = path.removesuffix('.xml')+'/Module.bsl'
                if module not in form_outputs or module in edits:
                    return None
                pair = inputs(key, module)
                if pair is None:
                    return None
                try:
                    value = module_projector(oid, obj['class_id'], key, module, *pair)
                except ValueError:
                    return None
                if not value or not value.decode('utf-8-sig'):
                    return None
                path = module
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


def _direct(source, files, raw, previous, old, old_cf, state, store, projector, permitted, *, config=None, type_owners=None, links=None, support=None, structure=None):
    fmt, names, prior = previous
    wanted = cf_versions.expected_versions(state)
    changed = {k for k in prior if k in wanted and wanted[k] != prior[k]}
    objects = state['objects']
    added = objects.keys() - old['objects'].keys()
    links = links or _dependencies(old, state)
    groups = links.groups(changed)
    eligible = {oid for oid in groups.keys() - links.parents
                if oid in old['objects'] and oid in names
                and objects[oid]['externals'].keys() == old['objects'][oid]['externals'].keys()}
    additions = fmt == '2.20' and bool(state['entries'].keys() - old['entries'].keys())
    if not eligible and not additions:
        return {}, None
    stable = (old['entries'].keys() == state['entries'].keys()
              and old['objects'].keys() == objects.keys() and prior.keys() <= wanted.keys()
              and not (wanted.keys() - prior.keys() - permitted))
    sections = None
    if stable or additions:
        try:
            sections = blocks(raw, previous)
        except ValueError:
            if stable:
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
        plan = None
        context_changes = changed
        if additions and sections:
            with timed('xml.registrations'):
                wanted = {k:v for k,v in wanted.items() if k in prior or k not in permitted}
                plan = complete_registrations.plan(source, files, old, state, sections, wanted, read,
                                                   structure=structure)
            if plan is None:
                sections = None
            elif plan[1] is not None:
                # The reverse projection proved the root changed only by registrations.
                context_changes = changed - {state['root_id']}
        read_old = None
        if eligible and old_cf.is_file():
            read_old = stack.enter_context(cf_records.open_cf_records(
                old_cf, expected_names=old['entries'], file_backed=True))
        elif eligible and (stable or store.has_previous()):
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
            keys = groups[oid] - {oid}
            if old['entries'][oid] != state['entries'][oid]:
                keys.add(oid)
            settings = {}
            if support and support[0] in keys:
                keys.remove(support[0])
                settings[vendor.LIST_PATH] = support[1]
            if not keys and not settings:
                continue
            replacement = None

            def render(raw_body):
                nonlocal replacement
                if sections is None or not config:
                    return None
                result = object_rows.render(config, records[oid], obj, raw_body, sections,
                                            source, files, state, read, context_changes, type_owners=type_owners)
                if result is None:
                    return None
                xml, replacement = result
                if plan and replacement != plan[0][1][oid]:
                    raise ValueError('Direct declaration differs from planned registrations: '+oid)
                return xml

            edits = project_owner(records[oid], obj, keys, routes, inputs, projector, render=render)
            if edits is not None:
                combine(edits, settings)
                direct[oid] = edits
                if replacement and stable:
                    sections[1][oid] = replacement
        if plan:
            with timed('xml.registration_outputs'):
                result = _finish_additions(source, files, previous, old, state, read, direct, config,
                                           projector, sections, plan, added, links)
            return direct, result
    if stable:
        current = fmt, names, {k:wanted[k] for k in prior}
        owners, streams, _ = _selection(previous, current, old, state, links)
        if direct.keys() == owners:
            remaining(owners, streams, objects, direct)
            changes = {DUMP:merge_dump(sections, sections, current[2])}
            for edits in direct.values():
                combine(changes, edits)
            return direct, changes
    return direct, None


def _added_modules(source, files, old, state, read, names, added, streams, config, projector, links):
    """Only take whole owners. A new plain module has no previous file to splice."""
    direct = {}
    objects = state['objects']
    for oid in links.groups(streams - old['entries'].keys()):
        obj = objects[oid]
        keys = obj['externals'].keys() & streams
        path, kind, label = declaration(names[oid])
        if oid in added:
            if kind != 'CommonModule' or not config.get('ibcmd') or keys != {oid+'.0'}:
                continue
            result = complete_registrations.common_module(config, state, read, oid, path, label)
            if result and result.keys().isdisjoint(files):
                direct[oid] = result
            continue
        if (kind not in ('Document', 'Catalog', 'DataProcessor', 'Report', 'CommonModule')
                or old['entries'][oid] != state['entries'][oid]
                or not keys.isdisjoint(old['entries'])):
            continue
        declaration_xml = frozen_bytes(source, path, files[path])
        records, _ = _declarations({path:declaration_xml}, files, names, {oid}, state, set())
        routes = native_asset_owners.routes(records)
        if any(key not in routes or routes[key]['codec'] != 'Module'
               or routes[key]['path'] in files for key in keys):
            continue
        def inputs(key, path):
            raw = read(key)[1]
            if cf_versions.digest(raw) != state['entries'][key]:
                raise ValueError('Added module checksum mismatch')
            return None, None, raw
        edits = project_owner(records[oid], obj, keys, routes, inputs, projector)
        if edits is not None:
            direct[oid] = edits
    return direct


def _finish_additions(source, files, previous, old, state, read, direct, config,
                      projector, sections, plan, added, links):
    new, root_xml = plan
    target = merge_dump(sections, new, new[4])
    current = (previous[0], new[3], new[4])
    owners, streams, _ = _selection(previous, current, old, state, links)
    direct.update(_added_modules(source, files, old, state, read, new[3], added, streams,
                                 config, projector, links))
    pending, missing = remaining(owners, streams, state['objects'], direct)
    root = state['root_id']
    if added & direct.keys():
        proven = {'Configuration.xml':root_xml}
        for oid in added & direct.keys():
            combine(proven, direct[oid])
        selected = added & direct.keys()
        _declarations(proven, files, current[1], selected | {root}, state, selected)
    if root_xml is not None and pending == {root} and not missing:
        direct[root] = {'Configuration.xml':root_xml}
        pending.clear()
    if pending:
        return target, current, root_xml, new[1]
    changes = {DUMP:target}
    for edits in direct.values():
        combine(changes, edits)
    return changes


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


def prior_state(basis, old_cf):
    index = old_cf.with_name(workspace_index.NATIVE)
    raw = index.read_bytes()
    if basis.get('cache_index_sha256') and cf_versions.digest(raw) != basis['cache_index_sha256']:
        raise ValueError('Previous native index checksum mismatch')
    old = workspace_index.decode(index, raw)
    if (old['generation'] != basis['cache_generation']
            or any(old[k] != basis[k] for k in ('root_id','platform','repository_id','repository_version','cf_sha256'))):
        raise ValueError('Previous native index differs from pinned XML')
    return old


def replacements(source, files, basis, old_cf, state, cf, config, *, store=None, module_projector=None,
                 type_owners=None, previous_state=None, evidence=None, structure=None, links=None, module_pair=None):
    if DUMP not in files:
        raise ValueError('Complete Git delta requires a versioned hierarchical dump')
    old = previous_state if previous_state is not None else prior_state(basis, old_cf)
    permitted, bindings = permitted_gaps(source, files, basis)
    current_feature = None
    if basis.get('root_feature'):
        prior = shared_native.root_feature(old, store, previous=True)
        current_feature = shared_native.root_feature(state, store)
        if (prior != basis['root_feature'] or not current_feature or
                any(prior[k] != current_feature[k] for k in ('root_id','key','version','sha256'))):
            raise ValueError('Changed native root .d requires a verified full export')
        permitted.add(prior['key'])
    raw = frozen_bytes(source, DUMP, files[DUMP])
    previous = _inventory(raw, old, permitted)
    if links is None:
        links = structure.links if structure else _dependencies(old, state)
    root = state['root_id']
    protected = set(bindings.values()) | permitted
    key = bindings.get(vendor.LIST_PATH)
    origin, current = {}, {}
    if protected:
        if any(links.before.get(k) != root or links.after.get(k) != root for k in protected):
            raise ValueError('Unverified root stream owner')
        origin = root_records(old, protected)
        current = root_records(state, protected)
        if any(origin[k] != current[k] for k in permitted):
            raise ValueError('Changed vendor attachment or root feature')
        if evidence is not None:
            evidence.update(generation=old['generation'], repository_version=old['repository_version'],
                            root_id=root, tree=basis['git_xml']['tree'], index_sha256=basis['git_xml']['index_sha256'],
                            records=origin)
    support = None
    if key and origin[key] != current[key]:
        if origin[key]['version'] == current[key]['version']:
            raise ValueError('Changed support list under the same version')
        before = frozen_bytes(source, vendor.LIST_PATH, files[vendor.LIST_PATH])
        if cf_versions.digest(before) != old['entries'][key]:
            raise ValueError('Frozen vendor support list differs from its native record')
        if store and not cf.exists():
            with store.reader(state) as read:
                support = read(key)[1]
        else:
            support = cf_records.read_records(cf, (key,), expected_names=state['entries'])[key]
        if cf_versions.digest(support) != state['entries'][key]:
            raise ValueError('Vendor support checksum mismatch')
        node = vendor.metadata_xml(frozen_bytes(source, 'Configuration.xml', files['Configuration.xml']), root)
        vendor.verified_list(node, bindings, before, support, state['objects'][root]['externals'])
        support = (key, support)
    if module_pair:
        left, right, proof = module_pair
        if (left.state is not old or right.state is not state or structure or support
                or links.before.keys() - links.after.keys() != proof.outgoing.keys()
                or links.after.keys() - links.before.keys() != proof.incoming.keys()):
            raise ValueError('Unverified final module transition')
        prior = blocks(raw,previous)
        wanted = cf_versions.expected_versions(state)
        for k in permitted:
            del wanted[k]
        sections, names, edits = complete_registrations.revision(prior,left,right,links,wanted)
        dump, _ = _assemble(prior,sections,names,wanted,edits)
        return {DUMP:dump, **proof.outputs}, current_feature
    changes = _project_changes(source, files, raw, previous, old, old_cf, state, cf, config, permitted,
                               store, module_projector, type_owners, links, support, structure)
    if support is not None and changes.get(vendor.LIST_PATH) != support[1]:
        raise ValueError('Missing verified vendor list projection')
    if key and 'Configuration.xml' in changes:
        node = vendor.metadata_xml(changes['Configuration.xml'], root)
        if vendor.root_identity(node) != (root, key):
            raise ValueError('Configuration feature changed')
    return changes, current_feature


def root_records(state, keys):
    """Small, manifest-bound proof for streams not recoverable from the XML inventory."""
    streams = state['objects'][state['root_id']]['externals']
    if any(not streams.get(k) or not state['entries'].get(k) or not state['packed_entries'].get(k) for k in keys):
        raise ValueError('Missing native root stream proof')
    return {k:dict(version=streams[k], sha256=state['entries'][k], packed=state['packed_entries'][k])
            for k in keys}


def _project_changes(source, files, raw, previous, old, old_cf, state, cf, config, permitted,
                     store, module_projector, type_owners, links, support, structure=None):
    if old['entries'] == state['entries'] and old['objects'] == state['objects']:
        return {}
    if structure:
        structure.require_projectable()
    if structure and structure.replacement:
        changed = {k for k, version in cf_versions.expected_versions(state).items()
                   if previous[2].get(k) != version and k not in permitted}
        if (not links.parents <= changed or
                old['entries'].keys() - state['entries'].keys() != structure.removed or
                any(old['entries'].get(k) != state['entries'][k]
                    for k in state['entries'].keys() - changed - {'versions'})):
            raise ValueError('Unverified structural version delta')
        selected = changed | structure.moving | structure.parents.keys()
        owners = set(links.groups(selected))
        selection = owners, selected - owners, set()
        with ExitStack() as stack:
            if store and not cf.exists():
                work = stack.enter_context(TemporaryDirectory(prefix='input-', dir=cf.parent))
                cf = Path(work)/'selection.cf'
                store.restore_context(state, cf, omit=set())
            return project(structure.target['files'], previous, old, state, cf, config, permitted,
                           selection=selection, support=support, transition=(structure, raw))
    if store and not cf.exists():
        direct = {}
        additions = None
        if module_projector:
            direct, additions = _direct(source, files, raw, previous, old, old_cf, state, store,
                                        module_projector, permitted, config=config, type_owners=type_owners, links=links,
                                        support=support, structure=structure)
            if isinstance(additions, dict):
                return additions
        projection = (_templates(raw, previous, old, state)
                      if platform_export.tool_name(exporter(config)) == 'designer' else None)
        while True:
            with TemporaryDirectory(prefix='input-', dir=cf.parent) as temp:
                path = Path(temp)/'selection.cf'
                with timed('native.context'):
                    store.restore_context(state, path, omit=set(projection[1].values()) if projection else set())
                try:
                    return project(files, previous, old, state, path, config, permitted,
                                   projection=projection, direct=direct, additions=additions, links=links, support=support)
                except platform_export.PlatformExportError:
                    # Only a platform refusal may retry once. Never bypass an integrity failure.
                    if not projection:
                        raise
                    projection = None
    return project(files, previous, old, state, cf, config, permitted, links=links, support=support)


def project(files, previous, old, state, cf, config, permitted, *, selection=None, projection=None, direct=None, additions=None, links=None, support=None, transition=None):
    timeout = config.get('compiler_timeout_seconds') or 240
    with TemporaryDirectory(prefix='delta-', dir=cf.parent) as temp:
        work = Path(temp)
        info, xml = work/'info', work/'xml'
        info.mkdir()
        xml.mkdir()
        tool = exporter(config)
        history_call('platform_load')
        with entering('platform.load', platform_export.loaded(cf, work, tool, timeout)) as session:
            with timed('xml.inventory'):
                root_xml = None
                if additions:
                    target, current, root_xml, sections = additions
                else:
                    history_call('platform_inventory')
                    session.inventory(info)
                    rows = index_files(info)
                    if set(rows) != {DUMP}:
                        raise ValueError('Expected only the platform version inventory')
                    target = rows[DUMP]
                    if projection:
                        target = _restore_templates(target, projection)
                    current = _inventory(target, state, permitted)
                if selection is None:
                    owners, streams, selection = _selection(previous, current, old, state, links)
                    added = state['objects'].keys() - old['objects'].keys()
                else:
                    owners, streams, added = selection
                if direct:
                    owners, streams = remaining(owners, streams, state['objects'], direct)
                    if additions:
                        added = added - direct.keys()
                    if not added <= owners:
                        raise ValueError('Missing platform registration')
                # A changed .4 was already verified independently of the platform.
                if support:
                    streams = streams - {support[0]}
                requested = owners | streams
                if root_xml is not None:
                    requested.discard(state['root_id'])
                selection = sorted({current[1][k] for k in requested})
            with timed('xml.project'):
                history_call('platform_selection')
                session.objects(xml, selection)
                output = index_files(xml)
                if root_xml is not None:
                    if output.get('Configuration.xml', root_xml) != root_xml:
                        raise ValueError('Platform root differs from verified registrations')
                    output['Configuration.xml'] = root_xml
                if len(output) >= len(files)-1:
                    raise ValueError('Expected only selected platform outputs')
                image = state
                if projection:
                    omit = set(projection[1].values())
                    image = dict(state, entries={k:v for k,v in state['entries'].items() if k not in omit})
                before = files
                if support and vendor.LIST_PATH in output:
                    if output[vendor.LIST_PATH] != support[1]:
                        raise ValueError('Platform vendor support differs from the native list')
                    before = {**files, vendor.LIST_PATH:dict(sha256=cf_versions.digest(support[1]))}
                changes = _outputs(output, before, current[1], owners, streams, image, cf, added)
                if transition:
                    structure, original = transition
                    if previous[0] != current[0] or not current[0]:
                        raise ValueError('Platform inventory format changed')
                    structure.verify(changes)
                    if structure.dependents:
                        def dependent_outputs(keys):
                            folder = work/'dependents'
                            folder.mkdir()
                            owners = set(structure.links.groups(keys))
                            if not (owners | keys) <= current[1].keys():
                                raise ValueError('Missing platform name for dependent XML')
                            session.objects(folder, sorted({current[1][k] for k in owners | keys}))
                            return _outputs(index_files(folder), before, current[1], owners,
                                            keys - owners, image, cf)

                        changes.update(structure.dependents.apply(
                            structure.target, changes, state['platform'], dependent_outputs))
                    structure.dump(original, actual=target, outputs=changes)
                if support and state['root_id'] in owners:
                    changes[vendor.LIST_PATH] = support[1]
                if additions:
                    for oid in owners:
                        name = current[1][oid]
                        path, kind, _ = declaration(name)
                        if object_rows.supports(kind):
                            node = ET.fromstring(changes[path])[0]
                            if sections[oid][1] != object_rows.xml_suffix(node, name):
                                raise ValueError('Platform nested registrations differ from SQLite')
                for edits in (direct or {}).values():
                    combine(changes, edits)
                changes[DUMP] = target
                return changes
