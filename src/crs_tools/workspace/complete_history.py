"""Replay complete CF receipts. Only the selected owners may contribute XML."""
from hashlib import sha1, sha256
from xml.etree import ElementTree as ET

from crs_tools.cache import repository_cache, shared_native
from crs_tools.exports import object_rows, partial_vendor_support as vendor
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import native_asset_owners
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.storage.frozen_inputs import checked_bytes, frozen_bytes
from crs_tools.workspace import complete_delta as delta, environment_snapshot as snapshot
from crs_tools.workspace import git_baseline, partial_delta
from crs_tools.workspace.complete_delta import blocks, merge_blocks
from crs_tools.workspace.timing import stage as timed


def preflight(directory, prior, settings):
    from crs_tools.cache.baseline_state import header
    tree = git_baseline.Tree(git_baseline.Git(directory), prior['tree'])
    try:
        raw = tree.blob(delta.DUMP)
    except ValueError:
        return 'missing_historical_inventory'
    try:
        blocks(raw)
    except (ValueError, ET.ParseError):
        return 'unsupported_historical_inventory'
    try:
        pin = header(settings['cache_directory'])
        if (pin.get('kind') != 'complete' or 'git_xml' not in pin or pin.get('version_evidence')
                or any(pin[k] != prior[k] for k in ('platform','repository_id','root_id'))):
            return 'incompatible_historical_baseline'
    except (ValueError, OSError, KeyError):
        return 'incompatible_historical_baseline'
    try:
        delta.exporter(settings)
    except (ValueError, OSError):
        return 'missing_historical_exporter'
    return None


def _read(repository, row, folder, records, state, rows):
    """Read only streams that are not proved by the pinned end generation."""
    selected, objects, values = {}, {}, {}
    for oid, docs, body, _ in records(repository, rows, row['head_version'], folder):
        ref = state['objects'].get(oid)
        meta = docs[0]
        streams = repository_metadata.cached_stream_versions(meta)
        if (not ref or any(ref[k] != rows[oid][k] for k in ('class_id','parent_id'))
                or streams.keys() != ref['externals'].keys()):
            raise ValueError('Historical registration differs from the verified CF')
        local = repository_metadata.cached_version(repository_metadata.version_bytes(meta,8).hex(),
                                                    packed=repository_metadata.revision(meta)=='6')
        objects[oid] = dict(ref, local=local, externals=streams)
        if native.inflated_fingerprint(body)[1] != state['entries'][oid]:
            values[oid] = body
        for key, token in streams.items():
            if token != ref['externals'][key]:
                selected.setdefault(oid,{})[key] = repository_metadata.wire_version(token)
    pending = set(selected)
    for oid, docs, body, streams in records(repository, {k:rows[k] for k in selected},
                                           row['head_version'], folder, selected):
        if (oid not in pending or streams.keys() != selected[oid].keys()
                or repository_metadata.cached_stream_versions(docs[0]) != objects[oid]['externals']
                or native.inflated_fingerprint(body)[1] != (
                    native.inflated_fingerprint(values[oid])[1] if oid in values else state['entries'][oid])):
            raise ValueError('Inconsistent complete historical snapshot')
        pending.remove(oid)
        for key, raw in streams.items():
            token = objects[oid]['externals'][key]
            if repository_metadata.PACKED_VERSION.fullmatch(token):
                repository_cache.check_packed_stream(key, token, sha1(raw).hexdigest())
        values.update(streams)
    if pending or objects.keys() != rows.keys():
        raise ValueError('Incomplete selected historical owners')
    return objects, values


def _previous_bodies(repository, history, row, folder, records, objects, values, previous, data):
    """Reuse the last verified body per owner. Bound recovery reads to two receipts."""
    prior = previous[4]
    needed = values.keys() & objects.keys() & prior.keys()
    saved = data.get('bodies', {})
    result = {k:saved[k][1] for k in needed if k in saved and saved[k][0]==prior[k]}
    missing = needed - result.keys()
    if not missing:
        return result
    boundary = row['preceding']['number']
    candidates = sorted({boundary, row['prior']['number']}, reverse=True)
    rows = history.descriptions_at(missing, boundary, candidates, include_deleted=True)
    # A missing descriptor is a reason to use the platform, not to scan all history.
    rows = {k:r for k,r in rows.items() if not r['deleted'] and r['local']==prior[k]}
    if not rows:
        return result
    for k, docs, body, _ in records(repository, rows, row['head_version'], folder):
        if (k not in rows or k in result or rows[k]['id']!=k or rows[k]['version'] not in candidates
                or any(rows[k][f]!=objects[k][f] for f in ('class_id','parent_id'))
                or repository_metadata.version_bytes(docs[0],8).hex()!=prior[k]):
            raise ValueError('Historical predecessor differs from pinned inventory')
        result[k] = body
    return result


def _direct(result, files, declarations, allowed, streams, state, cf, other, routes,
            objects, before, bodies, added, *, render=None, reader=None):
    """Reuse the pinned end tree only for records proved for this receipt."""
    if not declarations:
        return {}, {}
    changes, decoded = delta.verified_outputs(result, files, declarations, allowed, streams, state, cf, reader=reader)

    def inputs(key, path):
        if key in objects:
            if key not in bodies or path not in files:
                return None
            return frozen_bytes(before, path, files[path]), native.inflate(bodies[key]), native.inflate(other[key])
        if path not in changes:
            return None
        return changes[path], decoded[key], native.inflate(other[key])

    direct = {}
    for oid, obj in objects.items():
        keys = other.keys() & (obj['externals'].keys() | {oid})

        def convert(raw):
            if render and oid not in added:
                return render(oid, declarations[oid], raw)
            return None

        edits = delta.project_owner(declarations[oid], obj, keys, routes, inputs,
                                    partial_delta.project_module, render=convert)
        if edits is not None:
            direct[oid] = edits
    # A new registration and its parent must be verified by the same exporter.
    while True:
        split = set()
        for oid in added:
            parent = objects[oid]['parent_id']
            if (oid in direct) != (parent in direct):
                split.update((oid, parent))
        if not split:
            break
        for oid in split:
            direct.pop(oid, None)
    if not direct:
        return {}, {}
    pending, missing = delta.remaining(set(objects), streams, objects, direct)
    for oid in pending:
        changes.pop(declarations[oid]['path'])
    for key in missing:
        for path in list(changes):
            if native_asset_owners.matches(routes[key], path):
                del changes[path]
    for edits in direct.values():
        changes.update(edits)
    return direct, changes


def _root_history(data, state, prior, cf=None):
    """Check compact source evidence even after native generation cleanup."""
    pin = data['pin']
    link = pin['git_xml']
    proof = link.get('history_source')
    if (not proof or not link.get('origin_commit') or not proof.get('generation')
            or any(proof[k] != prior[k] for k in ('tree', 'index_sha256', 'repository_version', 'root_id'))):
        raise ValueError('Missing source generation for historical root streams')
    published = snapshot.read_snapshot(git_baseline.Git(link['directory']), link['origin_commit'], link['environment'])
    if snapshot.projection_identity(published['src/cf']) != snapshot.projection_identity(prior):
        raise ValueError('Historical root source differs from the original Git commit')
    keys = data['permitted'] | set(data['bindings'].values())
    current = delta.root_records(state, keys)
    origin = proof['records']
    if (origin.keys() != current.keys() or any(origin[k] != current[k] for k in data['permitted'])
            or any(keys.intersection(obj['externals']) for oid,obj in state['objects'].items()
                   if oid != state['root_id'])):
        raise ValueError('Historical root stream ownership or checksum mismatch')
    feature = pin.get('root_feature')
    if feature:
        key = feature['key']
        if (not key.endswith('.d') or any(feature[k] != state[k] for k in ('root_id','generation','repository_version'))
                or any(feature[k] != current[key][k] for k in ('version','sha256'))):
            raise ValueError('Unverified historical root .d')
        if 'native' in data:
            packed, raw = data['native'](key)
        else:
            with cf_records.open_cf_records(cf, expected_names=state['entries'], file_backed=True) as read:
                packed, raw = read(key)
        if (cf_versions.digest(raw) != feature['sha256']
                or dict(bytes=len(packed), sha256=cf_versions.digest(packed)) != current[key]['packed']):
            raise ValueError('Historical root .d checksum mismatch')
        native.require_root_companion(raw)
    return origin


def _root_changes(data, state, objects, values, previous, files, before, read):
    """Versioned .4 has a Git output. Verified inventory gaps never have one."""
    root = state.get('root_id')
    if root not in objects or not (data['permitted'] or data.get('bindings')):
        return {}
    origin = data['origin']
    streams = objects[root]['externals']
    final = state['objects'][root]['externals']
    for k in data['permitted']:
        if (not streams.get(k) or streams[k] != final[k] or k in values or k in previous[4]
                or k in data['dump'][4]):
            raise ValueError('Changed or ambiguous historical root attachment: '+k)
    bindings = data['bindings']
    if not bindings:
        return {}
    path = vendor.LIST_PATH
    key = bindings[path]
    token = streams[key]
    if (token != final[key]) != (key in values):
        raise ValueError('Unverified historical support list version')
    end = read(path)
    if sha256(end).hexdigest() != state['entries'][key]:
        raise ValueError('Final vendor support differs from native data')
    raw = native.inflate(values[key]) if key in values else end
    wire = cf_versions.expected_versions(dict(objects={root:objects[root]}))[key]
    old = frozen_bytes(before, path, files[path])
    first = repository_metadata.wire_version(repository_metadata.compiler_uuid(origin[key]['version']))
    if (key not in previous[4] or previous[4][key] == first and sha256(old).hexdigest() != origin[key]['sha256']
            or token == origin[key]['version'] and sha256(raw).hexdigest() != origin[key]['sha256']
            or previous[4].get(key) == wire and old != raw):
        raise ValueError('Historical vendor support differs under the same version')
    node = vendor.metadata_xml(frozen_bytes(before, 'Configuration.xml', files['Configuration.xml']), root)
    vendor.verified_list(node, bindings, old, raw, streams)
    return {path:raw} if old != raw else {}


def _project(source, files, state, cf, previous, objects, values, config, folder, data,
             *, before=None, bodies=None, recover=None):
    versions = cf_versions.expected_versions(dict(objects=objects))
    prior = previous[4]
    target = data['dump']
    names = target[3]
    owners = set(objects)
    added = owners - prior.keys()
    def read(name):
        return frozen_bytes(source, name, data['files'][name])
    root = state.get('root_id')
    omitted = versions.keys() - names.keys()
    if omitted and (root not in owners or not omitted <= data['permitted']
                    or not omitted <= objects[root]['externals'].keys()):
        raise ValueError('Historical change outside the platform inventory')
    support = _root_changes(data, state, objects, values, previous, files, before, read)
    versions = {k:v for k,v in versions.items() if k in names}
    streams = {k for k in versions.keys() - owners if prior.get(k) != versions[k]}
    if root in owners:
        streams.difference_update(data.get('bindings', {}).values())
    paths = [delta.declaration(names[oid])[0] for oid in owners]
    result = {path: read(path) for path in paths}
    declarations, allowed = delta._declarations(result, files, names, owners, state, added)
    routes = native_asset_owners.routes(declarations)
    if not streams <= routes.keys():
        raise ValueError('Missing historical stream route')
    for key in streams:
        route = routes[key]
        prefix = route['path'].rsplit('/',1)[0]+'/'
        for name in data['files']:
            if name.startswith(prefix) and native_asset_owners.matches(route, name):
                result[name] = read(name)
    # The pinned tree is a source of individual verified records, never an intermediate tree.
    other = {k:v for k,v in values.items() if k in owners or k in streams}
    rendered = {}
    reader = data['native'] if isinstance(cf, shared_native.SharedCache) else None

    def render(oid, record, raw):
        if (not config.get('ibcmd') or not isinstance(cf, shared_native.SharedCache)
                or not object_rows.eligible(objects[oid], state['root_id'])):
            return None
        if raw is None:
            raw = native.inflate(other[oid])
        with timed('history.object_rows'):
            converted = object_rows.render(config, record, objects[oid], raw, previous, before,
                                           files, state, reader, owners, end=(target, read))
        if converted is None:
            # Preserve the old bounded text projection if the row converter declined.
            if recover and (not bodies or oid not in bodies):
                prior_body = recover(oid)
                if prior_body is not None:
                    path = record['path']
                    original = frozen_bytes(before, path, files[path])
                    return delta.try_declaration(native.inflate(prior_body), raw, original, record)
            return None
        xml, rendered[oid] = converted
        return xml

    direct, changes = _direct(result, files, declarations, allowed, streams, state, cf, other, routes,
                              objects, before, bodies or {}, added, render=render, reader=reader)
    if direct.keys() != owners:
        pending, missing = delta.remaining(owners, streams, objects, direct)
        # The platform needs a registration context. Only this receipt's records
        # and declarations are exported from it, even if later objects exist.
        context = dict(state, objects={**state['objects'], **objects}, entries=dict(state['entries']))
        context['entries'].update({k:native.inflated_fingerprint(v)[1] for k,v in values.items()})
        temp = folder/'context.cf'
        with timed('history.context'):
            if reader is not None:
                reader.restore_context(temp, context['objects'], values)
            else:
                service = cf_records.read_records(cf, ('root','version'), expected_names=state['entries'])
                table = cf_versions.service_versions(service, context['objects'])
                cf_records.replace_records(cf, temp, {'versions':table}, packed_updates=values,
                                           expected_source=state['packed_entries'], file_backed=True)
        proof = data['permitted']
        settings = None
        if root in pending and support:
            path = vendor.LIST_PATH
            settings = (data['bindings'][path], support.pop(path))
        exported = delta.project(files, None, None, context, temp, config, proof,
                                 selection=(pending, missing, added & pending), support=settings)
        target = blocks(exported.pop(delta.DUMP))
        delta.combine(changes, exported)
        if any(target[4].get(k) != v for k,v in versions.items()):
            raise ValueError('Platform changed historical version identities')
    if root in owners and data.get('bindings'):
        node = vendor.metadata_xml(changes.get('Configuration.xml', result['Configuration.xml']), root)
        if vendor.root_identity(node) != (root, data['bindings'][vendor.LIST_PATH]):
            raise ValueError('Historical vendor feature changed')
    delta.combine(changes, support)
    retained = other.keys() & direct.keys()
    if retained:
        # The end generation may already have removed inline children.
        sections = dict(target[1])
        sections.update({k:rendered.get(k, previous[1][k]) for k in retained})
        target = (target[0], sections, *target[2:])
    changes[delta.DUMP], merged = merge_blocks(previous, target, versions)
    return changes, merged


def _prior_dump(before, file, series):
    cached = series.pop('prior_dump', None)
    if cached is not None:
        tree, raw, sections = cached
        if tree == before.tree:
            checked_bytes(delta.DUMP, file, raw)
            before.verify_blob(delta.DUMP, raw)
            return sections
    return blocks(frozen_bytes(before, delta.DUMP, file), history=True)


def project(repository, history, row, config, folder, args, records, source, data, state, cf):
    previous = row['preceding']
    series = row['series']
    stream = series['git_history']
    if source.git.directory != stream.git.directory:
        raise ValueError('Historical CF belongs to another Git repository')
    source = stream.view(source.tree)
    before = stream.view(previous['tree'])
    if 'dump' not in data:
        raw = frozen_bytes(source, delta.DUMP, data['files'][delta.DUMP])
        data['permitted'], data['bindings'] = delta.permitted_gaps(source, data['files'], data['pin'])
        target = blocks(raw)
        delta.check_inventory(target[4], state, data['permitted'])
        data['dump'] = target
    restored = series.pop('restored_inventory', None)
    if restored is not None or data.get('tree') != before.tree:
        series.pop('index_blocks', None)
        data['bodies'] = {}
        files = restored[1] if restored and restored[0] == before.tree else before.inventory()
        if len(files) != previous['files'] or snapshot.index_hash(files) != previous['index_sha256']:
            raise ValueError('Historical CF inventory differs from Git')
        data['previous'] = files
    files = data['previous']
    prior = _prior_dump(before, files[delta.DUMP], series)
    rows = {}
    for item in history.objects(row['number']):
        oid = item['id']
        if (item['version'] != row['number'] or item['deleted'] or oid in rows
                or (item['own_version']==1) != (oid not in prior[4])):
            raise ValueError('Unsupported historical membership change')
        rows[oid] = item
    if (state['root_id'] in rows and 'origin' not in data and (data['permitted'] or data['bindings'])):
        data['origin'] = _root_history(data, state, row['prior'], cf)
    objects, values = _read(repository, row, folder, records, state, rows)
    # Render a whole supported declaration before requesting a missing predecessor.
    needed = {k:v for k,v in objects.items() if not (
        config.get('ibcmd') and isinstance(cf, shared_native.SharedCache)
        and object_rows.eligible(v, state['root_id']) and k not in data.get('bodies', {}))}
    bodies = _previous_bodies(repository, history, row, folder, records, needed, values, prior, data)

    def recover(oid):
        return _previous_bodies(repository, history, row, folder, records, {oid:objects[oid]},
                                values, prior, data).get(oid)

    changes, merged = _project(source, files, state, cf, prior, objects, values, config, folder, data,
                               before=before, bodies=bodies, recover=recover)
    entries = {p:dict(bytes=len(raw), sha256=sha256(raw).hexdigest()) for p,raw in changes.items()}
    updates = {p:raw for p,raw in changes.items() if files.get(p,{}).get('sha256') != entries[p]['sha256']}
    projected = stream.project(before.tree, updates)
    files.update({p:entries[p] for p in updates})
    saved = data.setdefault('bodies', {})
    versions = cf_versions.expected_versions(dict(objects=objects))
    for k in objects:
        if k in values:
            saved[k] = versions[k], values[k]
        else:
            saved.pop(k, None)
    if 'index_blocks' not in series:
        series['index_blocks'] = snapshot.IndexBlocks()
    result = git_baseline.component(**args, binding=dict(previous, repository_version=row['repository_version']),
                                    directory=projected, files=dict(files), coverage='complete',
                                    index_blocks=series['index_blocks'])
    data['tree'] = projected.tree
    series['prior_dump'] = projected.tree, changes[delta.DUMP], merged
    return result, {}
