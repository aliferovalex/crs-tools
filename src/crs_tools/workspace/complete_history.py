"""Replay adjacent CF receipts for both XML coverage modes. Only the selected owners may contribute XML."""
from hashlib import sha256
from xml.etree import ElementTree as ET

from crs_tools.cache import shared_native
from crs_tools.changes import native_owner_paths
from crs_tools.exports import historical_exchange, object_rows, partial_delta_export, partial_vendor_support as vendor
from crs_tools.formats import cf_records, native_metadata as native, schema_content
from crs_tools.metadata import native_asset_owners
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.storage.frozen_inputs import checked_bytes, frozen_bytes
from crs_tools.workspace import complete_delta as delta, environment_snapshot as snapshot
from crs_tools.workspace import git_baseline, native_revision, partial_delta
from crs_tools.workspace import historical_rows, structural_history, timing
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
    return None


def _previous_bodies(repository, history, row, folder, records, objects, values, previous, data, *, view=None):
    """Reuse the last verified body per owner. Bound recovery reads to two receipts."""
    prior = previous[4] if view is None else cf_versions.expected_versions(view.state)
    needed = objects.keys() & values & prior.keys()
    saved = data.get('bodies', {})
    result = {k:saved[k][1] for k in needed if k in saved and saved[k][0]==prior[k]}
    missing = needed - result.keys()
    if view is not None:
        if (view.number != row['preceding']['number'] or view.version != row['preceding']['repository_version']):
            raise ValueError('Foreign predecessor body version')
        for k in needed:
            if k not in result:
                result[k] = view(k)[0]
            if sha256(result[k]).hexdigest() != view.state['packed_entries'][k]['sha256']:
                raise ValueError('Cached predecessor differs from native view')
        return result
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
                                    partial_delta.project_module, render=convert, form_outputs=changes)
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
             *, before=None, bodies=None, recover=None, context_at=None, previous_at=None, inventory_at=None):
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

    historical = None

    def render(oid, record, raw):
        nonlocal historical
        if (not isinstance(cf, shared_native.SharedCache)
                or not object_rows.available(config,objects[oid],state['root_id'])):
            return None
        if raw is None:
            raw = native.inflate(other[oid])
        view = context_at()
        if historical is None and previous_at and inventory_at:
            left = previous_at(view)
            historical = left, view, inventory_at(left)
        with timing.reserve(view.number, {oid}, {oid}, 'declaration_conversion'), timed('history.object_rows'):
            converted = object_rows.render(config, record, objects[oid], raw, previous, before,
                                           files, view.state, view.fragment_record,
                                           owners, end=(target, read), history=historical)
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
        view = context_at()
        # A later addition can change head membership after this stable form pair.
        stable_head = view.state['entries'].keys() == state['entries'].keys() - cf_versions.SERVICE
        processor_forms = {oid for oid in pending if previous[3].get(oid,'').startswith('DataProcessor.')
                           and declarations[oid]['kind']=='Form' and oid+'.0' in missing
                           and routes[oid+'.0']['codec']=='ManagedForm'}
        reason = 'unsupported_owner' if not missing else 'unsupported_stream'
        if added:
            reason = 'new_registration'
        elif missing and all(routes[k]['codec'] == 'ManagedForm' for k in missing):
            reason = 'unproven_form_projection'
        with timing.reserve(view.number, pending, missing or pending, reason):
            if (previous_at and config.get('ibcmd') and pending == owners and not added
                    and (stable_head or pending == processor_forms)
                    and all(previous[3][oid].split('.')[0] in (
                        'Document','Catalog','CommonForm','CommonModule','CommonPicture','CommonTemplate','XDTOPackage')
                            or (previous[3][oid].startswith('ChartOfCharacteristicTypes.')
                                and oid+'.7' in missing)
                            or oid in processor_forms
                            or (previous[3][oid].startswith('Report.') and declarations[oid]['kind'] == 'Template'
                                and routes.get(oid+'.0', {}).get('template_type') == 'DataCompositionSchema')
                            for oid in pending)
                    and historical_rows.eligible(pending, missing, declarations, routes)):
                left = previous_at(view)
                index = None
                if inventory_at and any(routes[k]['codec'] == 'Predefined'
                                        or routes[k].get('template_type') == 'DataCompositionSchema'
                                        and any(schema_content.type_ids(raw) or schema_content.named_types(raw)
                                                for raw in (left(k)[1],view(k)[1]))
                                        for k in missing):
                    index = inventory_at(left)
                outputs = historical_rows.project(config, left, view, declarations, routes, missing, before, files,
                                                  type_index=index, touched=owners)
                if outputs is not None:
                    options = {}
                    if all(routes[k]['codec'] == 'Predefined' for k in missing):
                        options['predefined'] = {oid:declarations[oid]['name'] for oid in owners}
                    raw, merged = delta.revision_blocks(previous, left, view, permitted=data['permitted'], **options)
                    if any(merged[4].get(k) != v for k,v in versions.items()):
                        raise ValueError('Historical rows differ from selected versions')
                    outputs[delta.DUMP] = raw
                    return outputs, merged
            if not stable_head:
                raise ValueError('Historical platform context requires stable membership')
            values = view.packed
            context = dict(state, objects=view.state['objects'], entries={**state['entries'],**view.state['entries']})
            temp = folder/'context.cf'
            with timed('history.context'):
                if reader is not None:
                    timing.history_call("restore_context")
                    reader.restore_context(temp, context['objects'], values)
                else:
                    service = cf_records.read_records(cf, ('root','version'), expected_names=state['entries'])
                    table = cf_versions.service_versions(service, context['objects'])
                    timing.history_call("replace_records")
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
        structural_history.verify_support_owner(changes.get('Configuration.xml', result['Configuration.xml']),
                                                root, data['bindings'][vendor.LIST_PATH])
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


def _inventory(before, files, series, source, data, state):
    if 'dump' not in data:
        raw = frozen_bytes(source, delta.DUMP, data['files'][delta.DUMP])
        data['permitted'], data['bindings'] = delta.permitted_gaps(source, data['files'], data['pin'])
        target = blocks(raw)
        delta.check_inventory(target[4], state, data['permitted'])
        data['dump'] = target
    return _prior_dump(before, files[delta.DUMP], series)


def _complete(repository, history, row, config, folder, records, source, data, state, cf,
              before, files, prior, step):
    series = row['series']
    objects, values = step.objects, step.packed
    if 'native_point' in series and (objects.keys() & values.keys() or objects.keys() - prior[4].keys()):
        data['bodies'] = native_revision.resume(row, state, data.get('native'))
    view = None
    cached = series.get('native_view')

    def previous_at(selected):
        return native_revision.adjacent(repository, history, row, folder, records, selected, cached)

    def context_at():
        nonlocal view
        if view is None:
            expected = dict(prior[4])
            expected.update({k:v for k,v in cf_versions.expected_versions(dict(objects=objects)).items()
                             if k not in data['permitted']})
            view = native_revision.context(
                repository, history, row, folder, records, state, data.get('native'), step,
                verify=lambda selected: delta.check_inventory(expected, selected, data['permitted']))
        return view

    # Render a whole supported declaration before requesting a missing predecessor.
    needed = {k:v for k,v in objects.items() if not (
        isinstance(cf, shared_native.SharedCache)
        and object_rows.available(config,v,state['root_id']) and k not in data.get('bodies', {}))}
    bodies = _previous_bodies(repository, history, row, folder, records, needed, values, prior, data)

    def recover(oid):
        return _previous_bodies(repository, history, row, folder, records, {oid:objects[oid]},
                                values, prior, data).get(oid)

    def inventory_at(left):
        seed = structural_history.seed_for(row, config, data, state)
        return structural_history.inventory_at(row, left, source, seed, data['permitted'], checked_files=files)[1]

    return _project(source, files, state, cf, prior, objects, values, config, folder, data,
                               before=before, bodies=bodies, recover=recover, context_at=context_at, previous_at=previous_at,
                               inventory_at=inventory_at)


def _partial_files(data, files, source, step, store, state, series):
    """Only self-contained BSL and verified unchanged head records skip a native context."""
    # A head list matching this receipt may still replace a different predecessor.
    if state.get('root_id') in step.objects and vendor.LIST_PATH in files:
        return None
    if step.packed.keys() & step.objects.keys():
        return None
    outputs = {}
    for oid, obj in step.objects.items():
        for key in (oid, *obj['externals']):
            entry = data['entries'][key]
            if entry['owner_id'] != oid:
                raise ValueError('Foreign historical stream owner')
            if key in step.packed:
                if len(entry['outputs']) != 1 or not entry['outputs'][0].endswith('.bsl'):
                    return None
                continue
            for path in entry['outputs']:
                info = data['files'][path]
                if info['owner_ids'] != [oid] or path not in files:
                    raise ValueError('Ambiguous historical XML ownership: ' + path)
                if info['sha256'] != files[path]['sha256']:
                    # A stream or body identical to the pinned head may restore
                    # its checked output in a stable series. A structural step
                    # or retained view requires comparison in its own context.
                    if not path.endswith('.bsl') and (
                            entry['status'] != 'supported' or series.get('membership')
                            or 'native_view' in series or 'native_point' in series):
                        return None
                    outputs[path] = frozen_bytes(source, path, info)
    if step.packed:
        packed = store.selected(state, step.packed)
        if packed.keys() != step.packed.keys():
            raise ValueError('Missing verified module source')
        for key, value in step.packed.items():
            name, raw = partial_delta.module_file(data, key, native.inflate(packed[key]), native.inflate(value), source)
            if name in outputs:
                raise ValueError('Overlapping historical XML outputs')
            outputs[name] = raw
    return outputs


def _partial(repository, history, row, config, folder, records, source, data, state, cf,
             files, rows, step):
    updates = _partial_files(data, files, source, step, cf, state, row['series'])
    if updates is not None:
        return updates
    if any(not data['objects'][oid].get('definition') for oid in step.objects):
        raise ValueError('Unverified historical CF body or registration')
    left, right = structural_history.views(repository, history, row, folder, records,
                                           state, data, cf, rows, step=step)
    before, index, links, candidates = structural_history.inputs(
        row, left, right, source, data, rows, (), files)
    if links.before != links.after:
        raise ValueError('Changed historical owner or stream membership')
    changed = {key for key in candidates if left.state['entries'][key] != right.state['entries'][key]}
    result = {}
    root = state['root_id']
    support = None
    if root in step.objects and vendor.LIST_PATH in files:
        bindings = data.get('vendor_support', {})
        key = bindings.get(vendor.LIST_PATH)
        if not key or key not in step.objects[root]['externals']:
            raise ValueError('Unverified partial vendor support')
        if candidates.intersection(vendor.protected_records(data)):
            if data.get('opaque_vendor_streams'):
                raise ValueError('Unverified opaque vendor attachment')
            structural_history.require_same_source(left, right)
            if right.source_generation != state['generation']:
                raise ValueError('Historical support differs from the pinned generation')
            support, raw = structural_history.support_change(before, index, left, right, candidates, pinned=bindings)
            if not support:
                raise ValueError('Missing historical vendor support change')
            result[vendor.LIST_PATH] = raw
            changed.discard(support)
    covered = partial_delta_export.selected_outputs(index, changed)
    owners = {links.after[key] for key in changed}
    declarations = {}
    for oid in owners:
        definition = index['objects'][oid]['definition']
        path = definition['path']
        xml = frozen_bytes(before, path, files[path])
        node = delta.declaration_node(ET.fromstring(xml), oid, definition['kind'], definition['name'])
        declarations[oid] = dict(definition, id=oid, node=node)
    routes = native_asset_owners.routes(declarations)
    bodies = _previous_bodies(repository, history, row, folder, records, step.objects, changed,
                              None, data, view=left)

    def inputs(key, path):
        if covered.get(path) != key:
            raise ValueError('Unverified partial historical output: '+path)
        prior = native.inflate(bodies[key]) if key in bodies else left(key)[1]
        return frozen_bytes(before, path, files[path]), prior, right(key)[1]

    for oid, record in declarations.items():
        obj = step.objects[oid]

        def render(raw):
            if not object_rows.eligible(obj, state['root_id']):
                return None
            names = {oid:native_owner_paths.stored_qualified_name(index['objects'],state['root_id'],oid)}
            with timing.reserve(right.number, {oid}, {oid}, 'declaration_conversion'), timed('history.object_rows'):
                return object_rows.render_partial(
                    config, record, obj, raw, names, cf_versions.expected_versions(left.state), before, files,
                    right.state, right.fragment_record, set(rows), prior_body=native.inflate(bodies[oid]),
                    type_owners=index['type_owners'], history=(left,right,index))

        keys = changed & ({oid} | obj['externals'].keys())
        edits = delta.project_owner(record, obj, keys, routes, inputs, partial_delta.project_module,
                                    render=render, form_outputs=covered)
        if edits is None:
            eligible = historical_rows.eligible({oid}, keys, declarations, routes)
            reason = 'unsupported_owner'
            if eligible:
                reason = ('unproven_form_projection' if all(routes[k]['codec'] == 'ManagedForm' for k in keys)
                          else 'unsupported_stream')
            with timing.reserve(right.number, {oid}, keys, reason):
                if eligible and config.get('ibcmd'):
                    edits = historical_rows.project(config, left, right, declarations, routes, keys,
                                                     before, files, index=index, touched=rows)
                if edits is None:
                    raise ValueError('Unverified historical CF body or stream: '+oid)
        delta.combine(result, edits)
    if support and 'Configuration.xml' in result:
        structural_history.verify_support_owner(result['Configuration.xml'], root, support)
    return result


def _support_documents(step, state, data):
    """A later root body can differ even when only the list changed at this step."""
    root = state['root_id']
    bindings = data.get('bindings') or data.get('vendor_support', {})
    owners = step.objects.keys() - {root}
    return (root in step.objects and bindings.get(vendor.LIST_PATH) in step.packed and bool(owners)
            and object_rows.document_owners(step.objects, owners))


def project(repository, history, row, config, folder, args, records, source, data, state, cf):
    previous = row['preceding']
    series = row['series']
    stream = series['git_history']
    before, files = git_baseline.history_inventory(row, source, data, stable=False)
    mode = previous['coverage']
    source = stream.view(source.tree)
    prior = _inventory(before, files, series, source, data, state) if mode == 'complete' else None
    rows = native_revision.changes(history, row['number'], row['number'])
    if prior and state['root_id'] in rows and 'origin' not in data and (data['permitted'] or data['bindings']):
        data['origin'] = _root_history(data, state, row['prior'], cf)
    if structural_history.requires_projection(row, rows, data, state, files, prior[3] if prior else None):
        return structural_history.replay(repository, history, row, config, folder, args, records,
                                         source, data, state, cf, files, rows)
    step = native_revision.read(repository, row, folder, records, state, rows, stable=False)
    if (structural_history.changed_streams(row, step, state, data, files, prior)
            or (config.get('ibcmd') and _support_documents(step, state, data))
            or historical_exchange.standalone(step, series.get('native_view'))):
        return structural_history.replay(repository, history, row, config, folder, args, records,
                                         source, data, state, cf, files, rows, step=step)
    objects, values = step.objects, step.packed
    if prior:
        changes, merged = _complete(repository, history, row, config, folder, records,
                                    source, data, state, cf, before, files, prior, step)
    else:
        if not series.get('membership') and not series.get('stable_paths'):
            if files.keys() != data['files'].keys():
                raise ValueError('Historical CF membership changed')
            # Only carry the proof through consecutive, immutable, path-preserving steps.
            if type(files) is snapshot.HistoryInventory:
                series['stable_paths'] = True
        changes = _partial(repository, history, row, config, folder, records,
                           source, data, state, cf, files, rows, step)
    # Only complete coverage can prove a new output of an existing stream via the platform inventory.
    additions = {p for p in changes if p not in files} if prior else ()
    result, proof = structural_history.finish(row, args, files, changes, additions=additions)
    saved = data.setdefault('bodies', {})
    versions = cf_versions.expected_versions(dict(objects=objects))
    for k in objects:
        if k in values:
            saved[k] = versions[k], values[k]
        else:
            saved.pop(k, None)
    if prior:
        series['prior_dump'] = result[1].oid, changes[delta.DUMP], merged
    return result, proof
