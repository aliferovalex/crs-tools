"""Prove Designer registration additions from an indexed CF and a pinned Git tree."""
from xml.etree import ElementTree as ET

from crs_tools.changes import partial_cf, partial_delta_inventory as inventory
from crs_tools.exports import object_rows
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_collections, native_identity, native_streams
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits


def common_module(config, state, read, oid, path, label):
    """Render a new independent common module and verify both outputs together."""
    keys = {oid, state['root_id']}
    record = dict(id=oid, kind='CommonModule', path=path, name=label)
    paths = {path:oid, path[:-4]+'/Ext/Module.bsl':oid+'.0'}
    budget = resource_limits.ContextBudget()
    try:
        budget.check_index(state, keys | {oid+'.0'})
        image, _ = partial_cf.fragment_image(read, state['objects'], keys, {oid+'.0'}, budget=budget)
    except resource_limits.ContextCapacityExceeded:
        return None
    return object_rows.convert_rows(config, state['platform'], image, {oid:record}, paths)


def _prefix(name, key):
    return f'\t\t<Metadata name="{name}" id="{key}" configVersion="'.encode()


def _root(original, old, state, names, raw, structure):
    root, platform = state['root_id'], state['platform']
    restored = native_collections.project_root_members(raw, root, platform, old['objects'])
    if cf_versions.digest(restored) != old['entries'][root]:
        raise ValueError('Other root properties changed')
    changes = (structure.plans[root] if structure else inventory.registrations(
        root, 'Configuration', restored, raw, old['objects'], state['objects'], platform))
    records = {root:dict(definition=dict(kind='Configuration', path='Configuration.xml'))}
    for kind, (_, members) in changes.items():
        for key in members:
            family, label = names[key].split('.')
            if family != kind:
                raise ValueError('Root registration kind differs from native class')
            records[key] = dict(definition=dict(kind=kind, name=label))
    return inventory.replace_registrations(original, root, records, records, changes)


def _expand(original, old, state, previous, wanted, bodies, added, streams, structure=None):
    start, prior, end, labels, _ = previous
    names, sections = dict(labels), dict(prior)
    root = state['root_id']
    objects = state['objects']
    if (list(labels.values()) != sorted(labels.values())
            or any(prior[k][0] != _prefix(name, k) for k, name in labels.items())):
        raise ValueError('Unsupported inventory formatting')
    for key in sorted(added, key=lambda k:objects[k]['parent_id'] != root):
        if native_identity.identifier(key) != key:
            raise ValueError('Invalid registration UUID')
        row = objects[key]
        parent = row['parent_id']
        if parent != root and parent not in added:
            raise ValueError('Existing parent needs a registration update')
        family = 'Configuration' if parent == root else names[parent].split('.')[-2]
        kind = inventory._registered_classes(family)[row['class_id']]
        if kind not in ('Document', 'Catalog', 'CommonModule', 'Role', 'Form', 'Template'):
            raise ValueError('Unsupported new declaration')
        name = inventory._native_name(lambda k: (None, bodies[k]), key)
        names[key] = ('' if parent == root else names[parent]+'.') + kind+'.'+name
        sections[key] = _prefix(names[key], key), b'"/>\r\n'
    for key in streams:
        owner, suffix = key.split('.')
        if native_identity.identifier(owner) != owner or key not in objects[owner]['externals']:
            raise ValueError('Unexpected stream owner')
        kind = names[owner].split('.')[-2]
        rule = native_streams.routes(kind)['.'+suffix]
        if rule['codec'] not in ('Module', 'ManagedForm', 'Template', 'Rights'):
            raise ValueError('Unsupported new stream')
        names[key] = names[owner]+'.'+rule['role']
        sections[key] = _prefix(names[key], key), b'"/>\r\n'
    if (len({v.casefold() for v in names.values()}) != len(names)
            or names.keys() != wanted.keys()):
        raise ValueError('Ambiguous or incomplete additions')
    for key, raw in bodies.items():
        if key == root:
            continue
        kind, label = names[key].split('.')[-2:]
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        native_identity.common_identity(body, key, label)
        if kind in ('Document', 'Catalog'):
            suffix = object_rows.native_suffix(body, kind, names[key], state['platform'])
            sections[key] = sections[key][0], suffix
        elif kind not in ('CommonModule', 'Role', 'Template', 'Form') or sections[key][1] != b'"/>\r\n':
            raise ValueError('Unsupported changed declaration')
    xml = _root(original, old, state, names, bodies[root], structure) if added else None
    ordered = {k:sections[k] for k in sorted(names, key=names.get)}
    return (start, ordered, end, names, wanted), xml


def plan(source, files, old, state, previous, wanted, read, *, structure=None):
    """Return no plan for unproved changes. Never turn a failed cache read into fallback."""
    root = state['root_id']
    prior, current = old['objects'], state['objects']
    previous_versions = previous[4]
    added = current.keys() - prior.keys()
    new = wanted.keys() - previous_versions.keys()
    if (not new or not added <= new or not previous_versions.keys() <= wanted.keys()
            or not prior.keys() <= current.keys() or not old['entries'].keys() <= state['entries'].keys()):
        return None
    changed = {k for k in current if old['entries'].get(k) != state['entries'][k]}
    if bool(added) != (root in changed):
        return None
    original = frozen_bytes(source, 'Configuration.xml', files['Configuration.xml']) if added else None
    budget = resource_limits.ContextBudget()
    bodies = {}
    size = 0
    for key in changed:
        raw = read(key)[1]
        if cf_versions.digest(raw) != state['entries'][key]:
            raise ValueError('Registration checksum mismatch: '+key)
        size += len(raw)
        try:
            budget.require(size, len(bodies)+1)
        except resource_limits.ContextCapacityExceeded:
            return None
        bodies[key] = raw
    try:
        return _expand(original, old, state, previous, wanted, bodies, added, new - added, structure)
    except (ValueError, KeyError, IndexError, TypeError, ET.ParseError):
        return None
