"""Confirm supported historical owner groups against both native records and pinned XML."""
from collections import ChainMap

from crs_tools import ibcmd
from crs_tools.changes import partial_cf
from crs_tools.exports import historical_predefined, historical_types, partial_delta_export, partial_rows, row_contents
from crs_tools.metadata import native_asset_owners
from crs_tools.repository.cf_versions import digest
from crs_tools.runtime import resource_limits
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import historical_schema
from crs_tools.workspace.timing import stage as timed


def eligible(owners, keys, records, routes):
    return bool(keys and len(owners) == len(keys)
                and owners <= records.keys()
                and all(routes.get(k, {}).get('codec') in row_contents.CODECS
                        or (routes.get(k, {}).get('codec') == 'Predefined'
                            and routes[k]['owner_id'] in owners
                            and historical_predefined.eligible(records[routes[k]['owner_id']], k))
                        for k in keys)
                and all(r['codec'] != 'Template' or r.get('template_type') in row_contents.TEMPLATES | {'DataCompositionSchema'}
                        for r in (routes[k] for k in keys))
                and {routes[k]['owner_id'] for k in keys} == owners)


def _forms(left, right, records, routes, keys, source, files, index):
    old, new = left.state, right.state
    if (left.number+1 != right.number or left.version == right.version
            or left.header != right.header or left.source_generation != right.source_generation
            or any(old[k] != new[k] for k in ('root_id','platform','repository_id'))
            or old['entries'].keys() != new['entries'].keys()):
        raise ValueError('Foreign historical rows context')
    definitions, entries, paths, expected = {}, {}, {}, {}
    for key in sorted(keys):
        route = routes[key]
        owner = route['owner_id']
        record = records[owner]
        obj = new['objects'][owner]
        previous = old['objects'][owner]
        if (any(obj[k] != previous[k] for k in ('class_id','parent_id'))
                or key not in obj['externals'] or obj['externals'].keys() != previous['externals'].keys()):
            raise ValueError('Historical selection differs from native registration')
        controls = (route['codec']=='ManagedForm' and record['kind']=='Form'
                    and record['path'].startswith('DataProcessors/') and new['platform'].startswith('8.3.27.'))
        if route['codec'] == 'Predefined':
            if obj['local'] != previous['local'] and old['entries'][owner] != new['entries'][owner]:
                return None
        elif set(obj['externals']) != {key}:
            return None
        elif obj['local'] != previous['local'] and (not controls or old['entries'][owner] != new['entries'][owner]):
            return None
        if old['entries'][owner] != new['entries'][owner] or obj['externals'][key] == previous['externals'][key]:
            raise ValueError('Historical stream differs under unchanged version')
        definition = {k:record[k] for k in ('kind','name','path')}
        definitions[owner] = dict(obj, definition=definition)
        entries[key] = entries[owner] = dict(owner_id=owner)
        path = route['path']
        declaration = definition['path']
        if path not in files or declaration not in files:
            raise ValueError('Incomplete historical owner files')
        prefix = path.rsplit('/',1)[0]+'/'
        group = {p:key for p in files if p.startswith(prefix) and native_asset_owners.matches(route,p)}
        group[declaration] = owner
        if index is not None and partial_delta_export.selected_outputs(index, {owner,key}) != group:
            raise ValueError('Historical group differs from covered files')
        if not paths.keys().isdisjoint(group):
            raise ValueError('Overlapping historical owner outputs')
        paths.update(group)
        original = frozen_bytes(source, path, files[path])
        before, after = left(key)[1], right(key)[1]
        if digest(before) != old['entries'][key] or digest(after) != new['entries'][key]:
            raise ValueError('Unverified historical owner stream')
        if route['codec'] == 'ManagedForm':
            xml = row_contents.form_layout(before, after, original, controls=controls)
            if xml is None:
                return None
            expected[path] = xml
    data = dict(root_id=new['root_id'], objects=ChainMap(definitions, new['objects']),
                entries=entries, files=files)
    return data, paths, expected


def project(config, left, right, records, routes, keys, source, files, *, index=None, type_index=None, touched=()):
    coverage = index if index is not None else type_index
    proof = coverage if any(routes[k]['codec'] == 'Predefined' for k in keys) else index
    group = _forms(left, right, records, routes, keys, source, files, proof)
    if not group:
        return None
    data, paths, expected = group
    state = right.state
    try:
        scope = partial_cf.context(data, keys, left, right)
        contexts, bindings, checks = {}, {}, {}
        for key in keys:
            route = routes[key]
            if route['codec'] == 'Predefined':
                path = route['path']
                providers, checks[path] = historical_predefined.context(
                    coverage, source, left, right, records[route['owner_id']], key, path)
                scope.update(providers)
                continue
            if route.get('template_type') != 'DataCompositionSchema':
                continue
            context = historical_schema.context(left, right, records[route['owner_id']], route, key, source, files,
                                                index=coverage, touched=touched)
            if context is None:
                return None
            providers, contexts[key], bindings[key] = context
            scope.update(providers)
        bodies = partial_cf.dependency_context(state['objects'], state['root_id'], scope,
                                               right, state['platform'])
        if any(left.state['entries'][oid] != state['entries'][oid] for oid in bodies):
            return None
        options = dict(compiler=dict(backend='ibcmd', executable=config['ibcmd']),
                       compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
        label = 'history.form_rows' if all(routes[k]['codec'] == 'ManagedForm' for k in keys) else 'history.asset_rows'
        with timed(label), ibcmd.Driver(options, base_free=True) as driver:
            def check_schema(record, route, key, raw, outputs):
                return historical_schema.verify(driver, state['platform'], contexts[key],
                                                record, route, key, raw, outputs, types=bindings[key])

            selected = keys
            if contexts and coverage is not None:
                selected = partial_delta_export._fragment_keys(coverage, state['objects'], bodies, keys)
            pair = partial_rows.project(driver, data, source, left.state, state,
                                        left.fragment_record, right.fragment_record,
                                        bodies, selected, paths, header=right.header, expected=expected,
                                        check_schema=check_schema if contexts else None)
    except (resource_limits.ContextCapacityExceeded, partial_cf.ContextLimit, historical_types.Unavailable):
        return None
    if pair is None:
        return None
    for path, check in checks.items():
        check(pair[1][path])
    return pair[1]
