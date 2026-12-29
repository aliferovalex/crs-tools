"""Compiler projection for whole-file edits of existing CF records."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from crs_tools.formats import cf_records, native_metadata
from crs_tools.metadata import metadata_identifiers, metadata_structure, native_identity, native_object_reader
from crs_tools.changes import xml_metadata_references
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits


_OVERLAY = {'--module', '--form-xml', '--metadata-xml', '--common-module-xml'}


# UUIDs are only context candidates. Actual ownership comes from the two
# inventories and the compiler report, never from a string match.
_UUID = re.compile(rb'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.I)


class ProjectionError(ValueError):
    """A local verification failure safe to report without compiler output."""


class ContextLimit(ProjectionError):
    """Only exceeding the body count is recoverable by splitting a selection."""


def context_groups(keys, resolve, check):
    """Try one closed selection first. Only capacity failures allow subdivision."""
    groups = []

    def plan(batch):
        selected = set(batch)
        try:
            bodies = resolve(selected)
            check(selected, bodies)
        except (ContextLimit, limits.ContextCapacityExceeded):
            if len(batch) == 1:
                raise
            middle = len(batch) // 2
            plan(batch[:middle])
            plan(batch[middle:])
            return
        for group, shared in groups:
            try:
                check(group | selected, shared | bodies)
            except (ContextLimit, limits.ContextCapacityExceeded):
                continue
            group.update(selected)
            shared.update(bodies)
            return
        groups.append((selected, set(bodies)))

    if keys:
        plan(sorted(keys))
    return groups


def context(data, keys, old, new, *, groups=None):
    """Use the union so a removed reference is also resolvable in the source."""
    owners = data['objects']
    bodies = set(groups) if groups is not None else {data['entries'][k]['owner_id'] for k in keys}
    # Include the owner even for a root resource. Otherwise the compiler
    # can lose its declaration and its resource-to-file mapping.
    for key in keys | bodies:
        for read in ((old,) if old is new else (old, new)):
            raw = read(key)[1]
            bodies.update(value for match in _UUID.finditer(raw)
                          if (value := match.group().decode('ascii').lower()) in owners)
    return with_parents(data, bodies)


def with_parents(data, ids):
    owners, root = data['objects'], data['root_id']
    bodies = set(ids)
    for oid in list(bodies):
        chain = set()
        while oid != root:
            if oid not in owners or oid in chain:
                raise ProjectionError('Broken owner chain in XML coverage')
            chain.add(oid)
            oid = owners[oid]['parent_id']
            bodies.add(oid)
    _check_size(bodies)
    return bodies


def _check_size(bodies):
    limit = limits.overrides().get('read_context_bodies')
    if limit is not None and len(bodies) > limit:
        raise ContextLimit('Fragment exceeds read_context_bodies')


def dependency_context(records, root, bodies, read, platform, *, required=(), ensure=None):
    """Close one snapshot independently, never borrowing a missing provider from the other."""
    if not set(required) <= records.keys():
        raise ProjectionError('Missing native schema type owner')
    scope = with_parents(dict(objects=records, root_id=root), bodies | set(required))
    return catalog_context(records, root, scope, read, platform, ensure=ensure)


def catalog_context(records, root, bodies, read, platform, *, ensure=None):
    """Close Catalog.Owners by UUID, retaining only registered child declarations."""
    catalog = metadata_identifiers.class_id('Catalog')
    kinds = {catalog: 'Catalog', metadata_identifiers.class_id('ChartOfCharacteristicTypes'): 'ChartOfCharacteristicTypes'}
    selected = set(bodies)
    _check_size(selected)
    pending = {oid for oid in selected if records[oid]['class_id'] == catalog}
    registrations = {}
    required_by = {}

    def load(ids):
        if ensure:
            try:
                ensure(ids)
            except ValueError as error:
                links = [f'{required_by[i]} -> {i}' for i in sorted(ids) if i in required_by]
                if not links:
                    raise
                raise ProjectionError('Cannot load Catalog Owners ' + ', '.join(links) + ': ' + str(error)) from error

    while pending:
        load(pending)
        following = set()
        for oid in sorted(pending):
            kind = kinds[records[oid]['class_id']]
            raw = read(oid)[1]  # A failed cache read is not a format refusal.
            try:
                body, = native_metadata.Parser(raw.decode('utf-8-sig')).documents()
                if kind == 'Catalog':
                    owners = native_object_reader.catalog_owners(body, oid, platform)
                else:
                    native_identity.common_identity(body, oid)
                    owners = ()
                registrations[oid] = native_object_reader.stored_collections(body, kind)
            except (KeyError, IndexError, TypeError, ValueError) as error:
                source = required_by.get(oid, oid)
                raise ProjectionError(f'Cannot verify Catalog {source} Owners context {oid}: {error}') from error
            for owner in sorted(owners):
                row = records.get(owner)
                if not row or row['parent_id'] != root or row['class_id'] not in kinds:
                    raise ProjectionError(f'Catalog {oid}: unresolved Owners reference {owner}')
                required_by.setdefault(owner, oid)
                following.add(owner)
        selected.update(following)
        _check_size(selected)
        pending = following - registrations.keys()

    for owner, source in required_by.items():
        for cls, children in registrations[owner].items():
            for child in children:
                row = records.get(child)
                if not row or row['parent_id'] != owner or row['class_id'] != cls:
                    raise ProjectionError(f'Catalog {source}: invalid Owners registration {owner} child {child}')
                selected.add(child)
    _check_size(selected)
    load(selected)
    return selected


def fragment_image(read, versions, bodies, keys, *, budget=None):
    """Keep declarations for context, but streams only for the selected records."""
    budget = budget or limits.ContextBudget()
    budget.require(0, len(bodies))
    objects = {}
    for oid in bodies:
        row = versions[oid]
        objects[oid] = dict(row, externals={k: v for k, v in row['externals'].items() if k in keys})
    image = {}
    size = 0
    for key in sorted(bodies | keys | {'root', 'version'}):
        raw = read(key)[1]
        size += len(raw)
        budget.require(size)
        image[key] = raw
    image['versions'] = cf_versions.service_versions(image, objects)
    budget.require(size + len(image['versions']))
    return image, objects


def provider_paths(raw, *, top_level=False):
    refs, types = xml_metadata_references.read(raw.decode('utf-8-sig'))
    if top_level and any(value.count('.')>1 and not value.startswith('Enum.') for value,_ in refs):
        raise ValueError('Nested reference requires the original provider')
    paths = {tuple((metadata_structure.xml_name(kind), name) for kind, name in path)
             for path in xml_metadata_references.type_provider_paths(types)}
    paths.update((tuple(value.split('.')[:2]),) for value, _ in refs if '.' in value)
    return paths


def provider_ids(data, paths):
    """Match provider paths in one inventory scan, retaining their individual identities."""
    if not paths:
        return {}

    wanted = {part for path in paths for part in path}
    candidates = {}
    for oid,obj in data['objects'].items():
        definition = obj['definition']
        if definition:
            part = definition['kind'], definition['name']
            if part in wanted:
                candidates.setdefault((obj['parent_id'],part),[]).append(oid)
    providers = {}
    for path in paths:
        parent = data['root_id']
        for part in path:
            matches = candidates.get((parent,part))
            if not matches:
                break
            if len(matches) != 1:
                raise ProjectionError('Ambiguous XML type provider path')
            parent, = matches
        else:
            providers[path] = parent
    return providers


def xml_providers(data, documents, *, read=None, platform=None):
    """Select declaration paths, including the parents of generated types."""
    paths = {path for raw in documents for path in provider_paths(raw)}
    found = provider_ids(data, paths)
    ids = set(found.values())
    if read is not None and (missing := paths - found.keys()):
        from crs_tools.changes import native_owner_paths
        # A partial export can omit a declaration that still provides a generated type.
        names = {'.'.join(part for pair in path for part in pair) for path in missing}
        extra = native_owner_paths.registered_names(data, read, platform, names, label='XML provider')
        ids.update(row['owner_id'] for row in extra.values())
    return with_parents(data, ids) - {data['root_id']}


def eligible(data, owners, arguments):
    """The projection cannot establish a changed registration or an opaque binding."""
    return (bool(arguments) and data['root_id'] not in owners
            and all(data['objects'][oid]['definition'] for oid in owners)
            and all(data['entries'][key]['owner_id'] in owners
                    and data['entries'][key]['status']=='supported'
                    and all(option in _OVERLAY for option, _, _ in routes)
                    for key, routes in arguments.items()))


def build(source, destination, data, state, owners, arguments):
    """Derive the scope from the verified coverage, never from a submitted CF."""
    keys = set()
    for oid in owners:
        entries = set(data['objects'][oid]['entries'])
        if oid not in entries or any(data['entries'][k]['owner_id'] != oid for k in entries):
            raise ValueError('Invalid partial CF fragment ownership')
        keys.update(entries)
    if not arguments.keys() <= keys:
        raise ValueError('Partial CF route is outside its owner')

    with cf_records.open_cf_records(source, expected_names=data['entries'], file_backed=True) as read:
        records = {}
        budget = limits.ContextBudget(Path(destination).parent)
        size = 0

        def checked(key):
            nonlocal size
            if key not in records:
                packed, raw = read(key)
                size += len(raw)
                budget.require(size)
                fingerprints = state.get('packed_entries')
                if fingerprints is not None and fingerprints.get(key) != dict(bytes=len(packed),sha256=cf_versions.digest(packed)):
                    raise ValueError('Partial CF packed source checksum mismatch: '+key)
                if cf_versions.digest(raw) != state['entries'].get(key):
                    raise ValueError('Partial CF fragment source checksum mismatch: '+key)
                records[key] = packed, raw
            return records[key]

        bodies = context(data, keys, checked, checked)
        # A new XML type can refer to an owner absent from the source UUIDs.
        bodies.update(xml_providers(data, (raw for routes in arguments.values()
                                                      for _, path, raw in routes if path.endswith('.xml'))))
        bodies = catalog_context(state['objects'], data['root_id'], bodies, checked, state['platform'])
        budget.check_index(state, bodies | keys)
        image, _ = fragment_image(checked, state['objects'], bodies, keys, budget=budget)
        cf_records.require_root(image['root'], data['root_id'])
        packed = {key: records[key][0] for key in image if key != 'versions'}
        cf_records.write_cf(destination, image, packed_members=packed, file_backed=True)
    return sorted(image)


def verify_versions(old, new, routed):
    if old.keys()!=new.keys() or any(old[k]!=new[k] for k in old.keys()-routed-cf_versions.SERVICE-{''}):
        raise ValueError('Compiler changed unselected CF versions')


def bind(source, target, data, state, review, arguments):
    """Rebuild the source selection and check the sealed artifact independently."""
    owners = set(review['object_ids'])
    if not eligible(data, owners, arguments):
        raise ValueError('Unexpected partial CF fragment')
    with TemporaryDirectory(prefix='crs-fragment-') as folder:
        path = Path(folder)/'base.cf'
        names = build(source, path, data, state, owners, arguments)
        if names != review['fragment_records']:
            raise ValueError('Partial CF fragment scope changed')
        before, original = cf_records.record_fingerprints(path)
    after, compiled = cf_records.record_fingerprints(target)
    if before.keys()!=after.keys():
        raise ValueError('Partial CF fragment inventory changed')
    verify_versions(cf_versions.versions(original['versions']),cf_versions.versions(compiled['versions']),arguments.keys())
    return before, after
