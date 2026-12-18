"""Compiler projection for whole-file edits of existing CF records."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_structure
from crs_tools.changes import xml_metadata_references
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits


_OVERLAY = {'--module', '--form-xml', '--metadata-xml', '--common-module-xml'}


# UUIDs are only context candidates. Actual ownership comes from the two
# inventories and the compiler report, never from a string match.
_UUID = re.compile(rb'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.I)


class ProjectionError(ValueError):
    """A local verification failure safe to report without compiler output."""


def context(data, keys, old, new):
    """Use the union so a removed reference is also resolvable in the source."""
    owners = data['objects']
    bodies = {data['entries'][k]['owner_id'] for k in keys}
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
    if len(bodies) > limits.get('read_context_bodies'):
        raise ProjectionError('Fragment exceeds read_context_bodies')
    return bodies


def fragment_image(read, versions, bodies, keys):
    """Keep declarations for context, but streams only for the selected records."""
    objects = {}
    for oid in bodies:
        row = versions[oid]
        objects[oid] = dict(row, externals={k: v for k, v in row['externals'].items() if k in keys})
    image = {}
    size = 0
    for key in sorted(bodies | keys | {'root', 'version'}):
        raw = read(key)[1]
        size += len(raw)
        if size > limits.get('image_bytes'):
            raise ProjectionError('Scoped export exceeds image_bytes')
        image[key] = raw
    image['versions'] = cf_versions.service_versions(image, objects)
    return image, objects


def xml_providers(data, documents):
    """Select declaration paths, including the parents of generated types."""
    paths = set()
    for raw in documents:
        refs, types = xml_metadata_references.read(raw.decode('utf-8-sig'))
        for path in xml_metadata_references.type_provider_paths(types):
            paths.add(tuple((metadata_structure.xml_name(kind), name) for kind, name in path))
        paths.update((tuple(value.split('.')[:2]),) for value,_ in refs if '.' in value)
    if not paths:
        return set()

    wanted = {part for path in paths for part in path}
    candidates = {}
    for oid,obj in data['objects'].items():
        definition = obj['definition']
        if definition:
            part = definition['kind'], definition['name']
            if part in wanted:
                candidates.setdefault((obj['parent_id'],part),[]).append(oid)
    providers = set()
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
            providers.add(parent)
    return with_parents(data,providers) - {data['root_id']}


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

        def checked(key):
            if key not in records:
                packed, raw = read(key)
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
        if len(bodies) > limits.get('read_context_bodies'):
            raise ProjectionError('Fragment exceeds read_context_bodies')
        image, _ = fragment_image(checked, state['objects'], bodies, keys)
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
