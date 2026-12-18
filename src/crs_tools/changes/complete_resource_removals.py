"""Project versioned resource removals from a complete XML submission."""

from pathlib import PurePosixPath
import re
import uuid

from crs_tools.changes.native_owner_paths import ROOT_OPTIONS
from crs_tools.exports.configuration_inventory import ROOT_RESOURCE_PLAN, file_identity
from crs_tools.metadata import native_streams
from crs_tools.metadata.native_asset_owners import has_companions, matches, routes
from crs_tools.repository.repository_metadata import cached_stream_versions, matches_cached_version


def parse_resource_removal_requests(raw):
    from crs_tools.changes import commit_artifacts
    from crs_tools.metadata import native_identity

    value=commit_artifacts.decode(raw)
    if (not isinstance(value,dict) or value.keys()!={'schema','remove'} or type(value['schema']) is not int
            or value['schema']!=1 or not isinstance(value['remove'],dict)):
        raise ValueError('Invalid resource removal plan')
    requested={}
    for name,version in value['remove'].items():
        if isinstance(version,str) and re.fullmatch('[0-9a-f]{32}00000000',version):
            version=str(uuid.UUID(bytes_le=bytes.fromhex(version[:32])))
        if not isinstance(version,str) or not (re.fullmatch('[0-9a-f]{40}',version) or native_identity.identifier(version)==version):
            raise ValueError('Invalid resource version: '+name)
        requested[name]=version
    return requested


def root_resource_plan(raw,requested):
    """Bind the root subset of a verified input manifest to supported routes."""
    if raw is None:return None,{},{}
    candidates={row['path']:(suffix,row) for suffix,row in native_streams.routes('Configuration').items() if row['codec'] in ROOT_OPTIONS}
    if requested.keys()-candidates.keys():raise ValueError('Invalid root resource removal plan')
    return raw,candidates,requested


def nonroot_module_requests(removals):
    return {name:version for name,version in removals.items()
            if not name.startswith('Ext/') and native_streams.module_source_path(name)}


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
