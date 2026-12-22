"""Build a verified, operation-local CF from SQLite and native snapshots."""
import base64
import hashlib
from uuid import UUID

from crs_tools.repository import external_data
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.changes import partial_cf
from crs_tools.runtime import resource_limits as limits
from crs_tools.cache import repository_cache as cache
from crs_tools.repository import repository_metadata
from crs_tools.storage import workspace_index


def _descriptions(repository, directory, state, ids):
    fields = workspace_index.descriptions(directory, state['generation'], ids)
    result = {}
    for oid, row in fields.items():
        source = state['objects'][oid]
        if (not isinstance(row, dict) or set(row) != {'name','pos','owner_id','version','own_version'}
                or not isinstance(row['name'], str) or not isinstance(row['owner_id'], str)
                or str(UUID(row['owner_id'])) != row['owner_id']
                or any(type(row[k]) is not int or not 0 <= row[k] < 10**19
                       for k in ('pos','version','own_version'))):
            raise ValueError('Invalid indexed object description')
        result[oid] = dict(row, id=oid, class_id=source['class_id'], parent_id=source['parent_id'],
                           original=repository_metadata.wire_version(source['original']),
                           local=repository_metadata.wire_version(source['local']), deleted=False)
    missing = ids - fields.keys()
    if missing:
        result.update(repository.descriptions(missing))
    return result, missing


def _check_head(repository, state, ids):
    try:
        repository.check_version(state['repository_version'])
    except ValueError as error:
        current = repository.descriptions(ids, allow_missing=True)
        changed = []
        for oid in sorted(ids):
            old = state['objects'][oid]
            row = current.get(oid)
            if (not row or row.get('deleted') or row['class_id'] != old['class_id']
                    or row['parent_id'] != old['parent_id']
                    or row['local'] != repository_metadata.wire_version(old['local'])):
                changed.append(oid)
        if changed:
            raise ValueError('Indexed source conflict, changed or removed: '+', '.join(changed)) from error
        raise ValueError('Repository advanced. Refresh the XML basis before preparing changes') from error


def _local_records(directory, state, names, headers, shared):
    from crs_tools.cache import shared_native
    local = shared_native.SharedCache(directory, shared).selected(state, names) if shared else {}
    local.update(workspace_index.preparation_sources(directory, state['generation'],
                                                     (names-local.keys()) | set(headers)))
    if missing := names-local.keys():
        local.update(cache.Cache(directory).selected(state, missing))
    return local


def _sources(repository, directory, state, ids, keys, shared, *, budget, prior_headers=None, used=0):
    generation = state['generation']
    metadata = {oid:'metadata/'+oid for oid in ids}
    budget.require(used, len(ids) + len(prior_headers or ()))
    budget.check_index(state, keys | ids, used=used)
    records = _local_records(directory, state, keys | ids, metadata.values(), shared)
    owners = {oid:[name for name in state['objects'][oid]['externals'] if name in keys] for oid in ids}
    requests = []
    for oid in sorted(ids):
        streams = [dict(name=name, version=repository_metadata.wire_version(state['objects'][oid]['externals'][name]))
                   for name in owners[oid] if name not in records]
        if streams or oid not in records or metadata[oid] not in records:
            requests.append(dict(object_id=oid, streams=streams))
    descriptions, missing = _descriptions(repository, directory, state, ids)
    if descriptions.keys() != ids:
        raise ValueError('Missing source description')
    fresh = {}
    if requests:
        selected = {row['object_id']:descriptions[row['object_id']] for row in requests}
        indexes = repository.cache_snapshots(selected, state['repository_version'], requests, repository.work)
        if indexes.keys() != selected.keys():
            raise ValueError('Missing or unexpected addressed snapshot')
        for row in requests:
            oid = row['object_id']
            index = indexes[oid]
            _, (_, meta, body, streams) = index.entries[oid]
            if streams.keys() != {item['name'] for item in row['streams']}:
                raise ValueError('Unexpected addressed stream set')
            fresh[metadata[oid]] = index.payloads[meta]
            fresh[oid] = index.payloads[body]
            fresh.update({key:index.payloads[token] for key,token in streams.items()})
            if oid in records:
                # The wire format always repeats the body with the metadata.
                if cache.digest(native.inflate(fresh.pop(oid))) != state['entries'][oid]:
                    raise ValueError('Addressed record checksum mismatch: '+oid)
    _check_head(repository, state, ids)
    records.update(fresh)
    snapshots = {oid:native.snapshot_storage(oid, records[metadata[oid]], records[oid],
                               {name:records[name] for name in owners[oid]}) for oid in ids}
    indexes = {oid:external_data.VersionIndex(value) for oid,value in snapshots.items()}
    headers, packed, raw = _verified_records(state, indexes, descriptions, keys, prior_headers=prior_headers,
                                             budget=budget, used=used)
    if fresh or missing:
        fields = dict(cache.descriptor_fields(headers))
        workspace_index.remember_sources(directory, generation, fresh, [(oid,fields[oid]) for oid in missing])
    return headers, packed, raw, {oid:base64.b64encode(x).decode('ascii') for oid,x in snapshots.items()}


def _verified_records(state, indexes, descriptions, keys, *, prior_headers=None, budget=None, used=0):
    if indexes.keys() != descriptions.keys():
        raise ValueError('Missing or unexpected addressed snapshot')
    records, headers = {}, {}
    for oid, index in indexes.items():
        _, docs, body, streams = next(external_data.iter_native(index, {oid}, partial_externals=True))
        headers[oid] = docs
        if records.keys() & ({oid} | streams.keys()):
            raise ValueError('Duplicate addressed CF member')
        records[oid] = body
        records.update(streams)
    # Addressed headers may omit children, but must match every cached field.
    for oid, fields in cache.descriptor_fields(headers):
        if any(value != descriptions[oid][key] for key, value in fields.items()):
            raise ValueError('Indexed descriptor differs from native snapshot')
    # Check the combined identities, including embedded stream owners across batches.
    combined = prior_headers | headers if prior_headers else headers
    root, observed, _ = cache._inventory(combined.items())
    if root != state['root_id'] or observed != {oid: state['objects'][oid] for oid in combined}:
        raise ValueError('Native snapshots differ from indexed source versions')
    if records.keys() != keys | descriptions.keys():
        raise ValueError('Unexpected addressed CF records')
    raw = {}
    budget = budget or limits.ContextBudget()
    for key, packed in records.items():
        raw[key] = native.inflate(packed)
        used += len(raw[key])
        budget.require(used)
        if cache.digest(raw[key]) != state['entries'][key]:
            raise ValueError('Addressed record checksum mismatch: '+key)
    for oid, docs in headers.items():
        if repository_metadata.revision(docs[0]) == '6':
            for key, token in observed[oid]['externals'].items():
                if key in records:
                    cache.check_packed_stream(key, token, hashlib.sha1(records[key]).hexdigest())
    return headers, records, raw


def _registration(headers, objects, root):
    groups = {}
    for oid in sorted(headers, key=lambda i:(int(native.val(headers[i][0][10])), i)):
        if oid == root:
            continue
        parent, cls = objects[oid]['parent_id'], objects[oid]['class_id']
        groups.setdefault(parent, {}).setdefault(cls, []).append(oid)
    for parent, by_class in groups.items():
        header = headers[parent][0]
        children = set(metadata_context.children(header))
        if children and any((oid,cls) not in children for cls, ids in by_class.items() for oid in ids):
            raise ValueError('Indexed owner is not registered at its parent')
        header[12] = metadata_context.children_row(by_class)


def fetch(repository, directory, state, data, owners, providers, *, shared=None, anchor=None, expected_version=None):
    root, version = state['root_id'], state['repository_version']
    ids = partial_cf.with_parents(data, owners | providers)
    keys = set()
    for oid in owners:
        entries = set(data['objects'][oid]['entries'])
        if (entries != {oid, *state['objects'][oid]['externals']}
                or any(data['entries'][key]['owner_id'] != oid for key in entries)):
            raise ValueError('Indexed owner and record scope disagree')
        keys.update(entries)
    if repository.repository_id() != state['repository_id']:
        raise ValueError('Repository differs from indexed source')
    _check_head(repository, state, ids)
    budget = limits.ContextBudget()
    headers, packed, raw, snapshots = _sources(repository, directory, state, ids, keys, shared, budget=budget)
    if expected_version is not None and int(native.val(headers[anchor][0][5])) != expected_version:
        raise ValueError('Indexed object differs from expected version')
    def read(key):
        return packed.get(key), raw[key]
    def ensure(required):
        missing = required - headers.keys()
        if not missing:
            return
        extra = _sources(repository, directory, state, missing, set(), shared, prior_headers=headers,
                         budget=budget, used=sum(map(len, raw.values())))
        for target, incoming in zip((headers, packed, raw, snapshots), extra):
            target.update(incoming)

    required = partial_cf.with_parents(data, partial_cf.context(data, keys, read, read) | providers)
    ids = partial_cf.catalog_context(state['objects'], root, required, read, state['platform'], ensure=ensure)
    for key, value in cache.initial_service(root, {}, state['platform']).items():
        if key != 'versions':
            if cache.digest(value) != state['entries'][key]:
                raise ValueError('Indexed CF uses a different service profile')
            raw[key] = value
    image, objects = partial_cf.fragment_image(read, state['objects'], ids, keys, budget=budget)
    cache.validate_image(image, root, objects)
    # Addressed headers may omit child collections. The normal packet verifier
    # additionally checks the registration in the actual native root body.
    _registration(headers, state['objects'], root)
    context = native.storage([native.text_bytes(headers[i]) for i in sorted(ids)],
                             native.text_bytes([[native.atom(0)]]))
    current = dict(repository=repository.session.alias, repository_id=state['repository_id'],
                   platform=state['platform'], repository_version=version, repository_version_after=version,
                   context=base64.b64encode(context).decode('ascii'), snapshots=snapshots)
    return image, packed, current
