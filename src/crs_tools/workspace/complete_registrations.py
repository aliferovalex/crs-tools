"""Derive hierarchical registrations from verified native declarations and streams."""
from xml.etree import ElementTree as ET

from crs_tools.changes import native_owner_paths, partial_cf, partial_delta_inventory as inventory
from crs_tools.exports import object_rows
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_collections, native_configuration_reader, native_identity, native_streams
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


def _stream_name(objects, names, key, *, producer=None, inline=None, retained=None):
    owner, suffix = key.split('.')
    oid = producer or owner
    if native_identity.identifier(owner) != owner or oid not in objects or key not in objects[oid]['externals']:
        raise ValueError('Unexpected stream owner')
    name = names[oid] if oid == owner else (inline or {}).get(owner)
    if not name or (oid != owner and (owner in objects or name.split('.')[-2] != 'Command')):
        raise ValueError('Invalid inline stream owner')
    kind = name.split('.')[-2]
    rule = native_streams.routes(kind).get('.'+suffix)
    if rule and retained and rule['codec'] in (
            'Picture','Help','RawBinary','CommandInterface','Predefined','Flowchart','ExchangePlanContent'):
        expected = name+'.'+rule['role']
        if retained.get(key) == expected:
            return expected
    if not rule or rule['codec'] not in ('Module', 'ManagedForm', 'Template', 'Rights'):
        raise ValueError('Unsupported native stream')
    return name+'.'+rule['role']


def _features(body, kind, name, platform):
    if object_rows.inventory_supported(kind):
        return object_rows.native_children(body, kind, name, platform)
    if kind not in ('Role', 'Template', 'Form', 'CommonForm', 'EventSubscription',
                    'ScheduledJob', 'CommonTemplate', 'CommonAttribute'):
        raise ValueError('Unsupported changed declaration')
    return {}


def _branch(view, owners, retained=None, *, declarations=None):
    """Rebuild the same owner scope on either side, including unchanged child streams."""
    state = view.state
    records, root, platform = state['objects'], state['root_id'], state['platform']
    names, sections, children = {}, {}, set()

    def read(key):
        raw = view(key)[1]
        if cf_versions.digest(raw) != state['entries'][key]:
            raise ValueError('Historical declaration checksum mismatch: '+key)
        return raw

    def register(key, name, suffix=b'"/>\r\n'):
        if key in names or not all(p.isidentifier() for p in name.split('.')):
            raise ValueError('Ambiguous historical registration: '+key)
        names[key] = name
        sections[key] = _prefix(name, key), suffix

    raw = read(root)
    common = native_configuration_reader.structural_common_properties(
        native.Parser(raw.decode('utf-8-sig')).documents(), root, platform)
    register(root, 'Configuration.'+native.val(common[2]))
    inventory.registered(root, 'Configuration', raw, records, platform)
    for oid in sorted(owners & records.keys() - {root}, key=lambda k: len(native_owner_paths.owner_chain(state,k))):
        record = records[oid]
        parent = record['parent_id']
        if native_identity.identifier(oid) != oid or parent not in names:
            raise ValueError('Missing historical parent or invalid UUID: '+oid)
        family = names[parent].split('.')[-2]
        kind = inventory._registered_classes(family).get(record['class_id'])
        if not kind:
            raise ValueError('Unexpected historical class: '+oid)
        raw = read(oid)
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        label = native.val(native_identity.common_identity(body, oid)[2])
        if not label.isidentifier():
            raise ValueError('Invalid historical object name: '+oid)
        name = ('' if parent == root else names[parent]+'.') + kind+'.'+label
        if object_rows.inventory_supported(kind):
            inventory.registered(oid, kind, raw, records, platform)
        # Cache only the checked registration of this adjacent pair. Both
        # bodies and their parent registrations must still pass independently.
        proof = oid, parent, record['class_id'], name, state['entries'][oid]
        if declarations is not None and proof in declarations:
            inline, suffix = declarations[proof]
        else:
            if kind in ('CommonTemplate', 'CommonPicture', 'XDTOPackage') and retained and retained.get(oid) == name:
                inline = {}
            else:
                inline = _features(body, kind, name, platform)
            suffix = object_rows._suffix(inline)
            if declarations is not None and retained and retained.get(oid) == name:
                declarations[proof] = inline, suffix
        if not children.isdisjoint(inline) or any(uid in records for uid in inline):
            raise ValueError('Duplicate historical feature UUID')
        children.update(inline)
        register(oid, name, suffix)
        for key in record['externals']:
            register(key, _stream_name(records, names, key, producer=oid, inline=inline, retained=retained))
    return names, sections


def revision(previous, old, new, links, wanted, *, support_key=None):
    """Produce a complete target map without trusting a later version's paths."""
    root = old.state['root_id']
    prior = previous[4]
    changed = {k for k in prior.keys() | wanted.keys() if prior.get(k) != wanted.get(k)}
    for key in links.before.keys() & links.after.keys():
        if old.state['entries'][key] != new.state['entries'][key] and key not in changed:
            raise ValueError('Historical body changed outside the version delta: '+key)
    # Include the parent of a changed form and the children of a renamed owner.
    owners = set(links.groups(changed & links.before.keys(), previous=True))
    owners.update(links.groups(changed & links.after.keys()))
    for view in (old, new):
        records = view.state['objects']
        touched = changed.intersection(records[root]['externals'])
        if touched and touched != {support_key}:
            raise ValueError('Unverified root stream transition')
        for oid in owners & records.keys() - {root}:
            chain = native_owner_paths.owner_chain(view.state,oid)
            if not chain:
                raise ValueError('Unverified historical owner chain')
            owners.update(k for k,_,_ in chain)
    parents = owners - {root}
    for view in (old, new):
        owners.update(k for k,r in view.state['objects'].items() if r['parent_id'] in parents)
    # Additional resource routes can only retain a previously verified registration.
    retained = {k:previous[3][k] for oid in owners & old.state['objects'].keys() & new.state['objects'].keys()
                if oid != root and old.state['entries'][oid] == new.state['entries'][oid]
                and old.state['objects'][oid]['externals'].keys() == new.state['objects'][oid]['externals'].keys()
                for k in (oid, *old.state['objects'][oid]['externals']) if k in previous[3]}
    # A stable named resource of an edited object keeps its proven role only
    # when the stream and its producer are identical in both snapshots.
    for oid in owners & old.state['objects'].keys() & new.state['objects'].keys():
        for key in old.state['objects'][oid]['externals'].keys() - changed:
            if key in prior and links.before[key] == links.after.get(key) == oid:
                retained[key] = previous[3][key]
    declarations = {}
    before, original = _branch(old, owners, retained, declarations=declarations)
    after, rendered = _branch(new, owners, retained, declarations=declarations)
    if support_key is not None:
        label = before[root]+'.ParentConfigurations'
        if (not support_key.endswith('.4') or previous[3].get(support_key) != label
                or previous[1][support_key] != (_prefix(label,support_key),b'"/>\r\n')
                or any(links_for_side.get(support_key)!=root for links_for_side in (links.before,links.after))):
            raise ValueError('Unverified historical support section')
        rendered[support_key] = previous[1][support_key]
    if before[root] != after[root]:
        raise ValueError('Unsupported configuration rename')
    for key, name in before.items():
        if previous[3].get(key) != name or previous[1].get(key) != original[key]:
            raise ValueError('Unverified historical source section: '+key)
    names = {k:v for k,v in previous[3].items() if k not in before}
    names.update(after)
    if (names.keys() != wanted.keys() or len({v.casefold() for v in names.values()}) != len(names)
            or list(previous[3].values()) != sorted(previous[3].values())):
        raise ValueError('Ambiguous or incomplete historical inventory')
    order = sorted(names, key=names.get)
    sections = {k:rendered[k] if k in rendered else previous[1][k] for k in order}
    return sections, {k:names[k] for k in order}, {k:wanted[k] for k in rendered}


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
        names[key] = _stream_name(objects, names, key)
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
        suffix = object_rows._suffix(_features(body, kind, names[key], state['platform']))
        if not object_rows.supports(kind) and sections[key][1] != suffix:
            raise ValueError('Unsupported changed declaration')
        sections[key] = sections[key][0], suffix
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
