"""Project versioned resource removals from a complete XML submission."""

from pathlib import PurePosixPath

from configuration_export import file_identity
from object_resources import has_companions, matches, routes
from partial_resource_files import (ROOT_OPTIONS, ROOT_RESOURCE_PLAN, nonroot_module_requests,
                                    parse_resource_removal_requests, root_resource_plan)
from repository_metadata import cached_stream_versions, matches_cached_version


def plan(old_files, new_files, old, target, objects):
    if ROOT_RESOURCE_PLAN in old_files:
        raise ValueError('Frozen XML contains a resource removal control')
    if ROOT_RESOURCE_PLAN not in new_files:
        return {}, {}

    raw = new_files[ROOT_RESOURCE_PLAN]
    requested = parse_resource_removal_requests(raw)
    modules = nonroot_module_requests(requested)
    root_requests = {path: version for path, version in requested.items() if path not in modules}
    root_resource_plan(raw, root_requests)

    codecs = set(ROOT_OPTIONS)
    original_routes = routes(old, codecs=codecs)
    target_routes = routes(target, codecs=codecs)
    target_keys = {}
    for key, route in target_routes.items():
        if route['path'] in requested:
            target_keys.setdefault(route['path'], set()).add(key)
    candidates = {}
    for key, route in original_routes.items():
        path = route['path']
        if path not in requested or (path in modules and route['codec'] != 'Module'):
            continue
        if path in candidates:
            raise ValueError('Resource removal has ambiguous native ownership: '+path)
        candidates[path] = key, route

    expected = {}
    cleanup = {ROOT_RESOURCE_PLAN: file_identity(new_files, ROOT_RESOURCE_PLAN)[1]}
    for path, version in requested.items():
        if path not in candidates:
            if path in modules and path.endswith('/Ext/Form/Module.bsl'):
                raise ValueError('Embedded form module shares its layout stream: '+path)
            raise ValueError('Unknown resource removal path: '+path)
        key, route = candidates[path]
        oid = route['owner_id']
        before = {name for name in old[oid]['files'] if matches(route, name)}
        future = target_routes.get(key, route)
        if (future['owner_id'] != oid
                or (future['path'] != path and any(matches(future, name) for name in target[oid]['files']))):
            raise ValueError('Resource removal has competing local changes: '+path)
        if has_companions(route):
            submitted = {name for name in new_files if matches(route, name)}
        else:
            choices = {path}
            if route['codec'] == 'Module':
                choices.add(str(PurePosixPath(path).with_suffix('.bin')))
            submitted = choices & new_files.keys()
        for name in submitted:
            fingerprint = file_identity(new_files, name)
            if name not in before or fingerprint != file_identity(old_files, name):
                raise ValueError('Resource removal has competing local changes: '+path)
            if target_keys.get(path, set()) - {key}:
                raise ValueError('Resource removal has competing target ownership: '+path)
            cleanup[name] = fingerprint[1]
        current = cached_stream_versions(objects[oid][0]).get(key)
        if current is None and not submitted and not before:
            continue
        if not matches_cached_version(current,version):
            raise ValueError('Resource version changed since removal was requested: '+path)
        expected[key] = dict(route, version=current, source_files=sorted(before))
    return expected, cleanup
