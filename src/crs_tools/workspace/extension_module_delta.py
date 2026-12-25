"""Prove a BSL-only projection against a frozen Designer export and two v6 snapshots."""
from xml.etree import ElementTree as ET

from crs_tools.exports import configuration_export as export
from crs_tools.metadata import metadata_structure
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.exports import export_snapshot
from crs_tools.build import extension_refresh
from crs_tools.workspace import git_baseline
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import module_commit
from crs_tools.metadata import native_streams
from crs_tools.exports import partial_baseline
from crs_tools.workspace import partial_delta
from crs_tools.cache import repository_cache
from crs_tools.changes import xml_metadata_references
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.changes.native_history import History
from crs_tools.repository.repository_objects import SNAPSHOT_BATCH_SIZE

DUMP = 'ConfigDumpInfo.xml'


def prior_descriptors(history, descriptors, boundary):
    # Bound historical RPCs. An older unproven owner goes through full export.
    if history.supports_object_filter():
        numbers = sorted({v['number'] for oid in descriptors
                          for v in history.versions(candidate_object=oid, include_file=False)
                          if v['number'] <= boundary}, reverse=True)[:SNAPSHOT_BATCH_SIZE]
    else:
        numbers = range(boundary, max(0, boundary - SNAPSHOT_BATCH_SIZE), -1)
    before = history.descriptions_at(set(descriptors), boundary, numbers, cache=False)
    identity = ('id', 'class_id', 'parent_id', 'owner_id', 'name', 'pos')
    if before.keys() != descriptors.keys() or any(
            row[k] != descriptors[oid][k] for oid, row in before.items() for k in identity):
        raise ValueError('Extension owner registration changed')
    return before


def module_paths(nodes, descriptors, owners, selected, read):
    paths = {}
    labels = metadata_identifiers.class_labels()
    for key in selected:
        oid = owners[key][0]
        if not key.startswith(oid + '.'):
            raise ValueError('Unbound extension stream')
        kind = labels.get(descriptors[oid]['class_id'])
        route = native_streams.routes(kind).get(key[len(oid):]) if kind else None
        if not route or route['codec'] not in ('Module', 'ManagedForm'):
            raise ValueError('Not a module stream')
        qualified = nodes[oid].get('name', '')
        parts = qualified.split('.')
        if (len(parts) % 2 or not all(p.isidentifier() for p in parts)
                or nodes[key].get('name') != qualified + '.' + route['role']):
            raise ValueError('Unexpected extension module name')
        stem = '/'.join(metadata_structure.folder(p) if i % 2 == 0 else p for i, p in enumerate(parts))
        partial_baseline.metadata_xml(read(stem + '.xml'), oid)
        relative = module_commit.FORM_MODULE_PATH if route['codec'] == 'ManagedForm' else route['path']
        path = stem + '/' + relative
        if path in paths:
            raise ValueError('Overlapping module outputs')
        paths[path] = key
    return paths


def project(raw, descriptors, owners, fetch, read):
    versions = export_snapshot.version_map({DUMP: raw})
    root = ET.fromstring(raw)
    nodes = {n.get('id'): n for n in root.iter(export.D + 'Metadata') if n.get('configVersion')}
    streams = {key for key in versions if key.partition('.')[0] in descriptors and '.' in key}
    if streams != owners.keys() or not descriptors.keys() <= versions.keys():
        raise ValueError('Changed extension membership')
    prior = {key: (oid, versions[key]) for key, (oid, _) in owners.items()}
    selected = {key for key in owners if owners[key] != prior[key]}
    if {owners[k][0] for k in selected} != descriptors.keys():
        raise ValueError('Changes outside existing module owners')
    paths = module_paths(nodes, descriptors, owners, selected, read)
    skipped = dict.fromkeys(owners.keys() - selected)

    def members(previous, tokens):
        readers = fetch(previous, tokens, skipped)
        if readers.keys() != descriptors.keys() | selected:
            raise ValueError('Incomplete extension snapshot')
        _, decoded, hashes = extension_refresh.prepare_members(readers, tokens)
        return decoded, {key: value.hex() for key, value in hashes.items()}

    before, initial = members(True, prior)
    if any(versions[key] != token for key, token in initial.items()):
        raise ValueError('Previous extension snapshot differs from Git')
    after, current = members(False, owners)
    if any(before[oid].load(oid) != after[oid].load(oid) for oid in descriptors):
        raise ValueError('Extension owner body changed')
    changes = {}
    for path, key in paths.items():
        oid = owners[key][0]
        old = read(path)
        updated = partial_delta.project_module(oid, descriptors[oid]['class_id'], key, path,
                                               old, before[key].load(key), after[key].load(key))
        if not updated.decode('utf-8-sig'):
            raise ValueError('Empty text requires checking the Designer file set')
        if old != updated:
            changes[path] = updated
    if not changes:
        raise ValueError('No changed module text')
    edits = {nodes[key]: token for key, token in current.items() if token != versions[key]}
    dump = xml_metadata_references.replace_values(raw, root, edits, attribute='configVersion')
    if export_snapshot.version_map({DUMP: dump}) != {**versions, **current}:
        raise ValueError('Inconsistent extension dump inventory')
    changes[DUMP] = dump
    return changes


def frozen_tree(config, old):
    source = git_baseline.Tree(git_baseline.Git(config['git_directory']), old['tree'])
    files = source.inventory()
    if len(files) != old['files'] or snapshot.index_hash(files) != old['index_sha256']:
        raise ValueError('Invalid frozen extension inventory')
    snapshot.check_root(source.blob('Configuration.xml'), files, old['root_id'])
    return source, files


def refresh(repository, row, config, folder, *, native_delta=None, indexes=None):
    old = row.get('prior')
    if not old or old['kind'] != 'cfe' or old['coverage'] != 'complete' or not config.get('git_directory'):
        return None
    version = row['repository_version']
    binding = ({key:native_delta[key] for key in ('repository_id','platform','repository_version')}
               if native_delta else repository_cache.repository_binding(repository))
    if (binding != dict(repository_id=row['repository_id'], platform=config['platform'], repository_version=version)
            or any(old[k] != row[k] for k in ('kind', 'path', 'profile', 'repository_id'))
            or old['endpoint'] != snapshot.snapshot_endpoint(config['url']) or old['platform'] != config['platform']
            or old['number'] >= row['number']):
        raise ValueError('Extension binding changed after preview')
    reuse = native_delta and native_delta.get('base_version') == old['repository_version']
    if row.get('historical') and not reuse:
        return None
    if reuse:
        changed, removed, size = (native_delta[key] for key in ('fetched_ids','removed_ids','delta_metadata_bytes'))
    else:
        changed, removed, size = repository.context_delta(old['repository_version'], version, row['number'])
    if removed or not changed or len(changed) > SNAPSHOT_BATCH_SIZE or old['root_id'] in changed:
        return None
    source, files = frozen_tree(config, old)

    def read(name):
        return frozen_bytes(source, name, files[name])

    def fetch(previous, tokens, skipped):
        rows = (prior_descriptors(History(repository.session, folder), descriptors, old['number'])
                if previous else descriptors)
        return extension_refresh.target_records(repository, rows, tokens, skipped, version, folder)[0]

    if reuse:
        cached = extension_refresh.module_inputs(folder, native_delta, indexes)
        if cached is None:
            return None
        changed, fetch = cached
    try:
        descriptors, owners, roots = extension_refresh.descriptor_rows(changed.items())
        if roots:
            return None
        replacements = project(read(DUMP), descriptors, owners, fetch, read)
    except (ValueError, KeyError, ET.ParseError):
        # A partial projection is optional. Recheck the head before a full verified export.
        repository.check_version(row.get('head_version', version))
        return None
    repository.check_version(row.get('head_version', version))
    return files, replacements, size
