"""Publish verified, complete task images for offline Designer comparison."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os

from crs_tools.agent import config as agent_config
from crs_tools.workspace.tasks import task_changes as changes
from functools import partial
from crs_tools.workspace.tasks.worktree import WorktreeError
from crs_tools.changes import commit_artifacts, root_companion
from crs_tools.workspace import environment_export
from crs_tools.changes import extension_image
from crs_tools.formats import native_metadata as native
from crs_tools.cache import repository_cache as cache
from crs_tools.repository import repository_metadata as metadata
from crs_tools.runtime import resource_limits
from crs_tools.cache import shared_native as shared


def _overlay(state, service, artifact, index):
    """Apply only the native records bound by the reviewed packet to this in-memory inventory."""
    base = state['objects']
    packet = artifact['packet']
    if set(packet['new_ids']) & base.keys():
        raise WorktreeError('New object already exists in the native cache')
    for source in artifact['sources']:
        previous = base.get(source['id'])
        if previous is None:
            raise WorktreeError('Packet source absent from the native cache')
        full = bool(metadata.PACKED_VERSION.fullmatch(previous['local']))
        if (full != (packet.get('source_metadata_revision') == 6)
                or metadata.cached_version(source['local'], packed=full) != previous['local']):
            raise WorktreeError('Packet source differs from the native cache')
    packed, headers = {}, []
    for oid, header, body, streams in index.select(None):
        docs = metadata.documents(index.payloads[header], oid)
        headers.append((oid, docs))
        for name, key in [(oid, body), *streams.items()]:
            if name in packed or name in cache.SERVICE:
                raise WorktreeError('Ambiguous native record')
            packed[name] = index.payloads[key]
    root, objects, _ = cache._inventory(headers, base=base, removed=set(packet['removed_ids']))
    # Outgoing packet headers always encode 20-byte tokens. A revision 5 CF
    # references the UUID part even when the packet carries a trailing CRC.
    if packet.get('source_metadata_revision') != 6:
        for oid, _ in headers:
            row = objects[oid]
            for key in ('local', 'original'):
                row[key] = metadata.cached_version(row[key], packed=False)
            row['externals'] = {k:metadata.cached_version(v, packed=False) for k,v in row['externals'].items()}
    if root != state['root_id']:
        raise WorktreeError('Configuration identity changed')
    before, after = cache.record_versions(base), cache.record_versions(objects)
    # A reviewed XML edit cannot authorize losing or replacing an opaque root stream.
    if any(k.endswith('.d') for k in after.keys() - before.keys()):
        raise WorktreeError('Unexpected Configuration .d in task export')
    for key, version in base[root]['externals'].items():
        if not key.endswith('.d'):
            continue
        sibling = key[:-1]+'10'
        if root in packed:
            root_companion.require_owner(native.inflate(packed[root]),root,state['platform'],key)
        if (objects[root]['externals'].get(key) != version or
                key in packed and cache.digest(packed[key]) != state['packed_entries'][key]['sha256'] or
                (sibling in base[root]['externals']) != (sibling in objects[root]['externals']) or
                sibling in packed and cache.digest(native.inflate(packed[sibling])) != state['entries'].get(sibling)):
            raise WorktreeError('Conflicting Configuration .d or related .10 in task export')
    if any(before.get(k) != v and k not in packed for k,v in after.items()):
        raise WorktreeError('Missing changed native bytes')
    for name in before.keys() - after.keys():
        del state['entries'][name], state['packed_entries'][name]
    state['objects'] = objects
    for name, raw in packed.items():
        state['entries'][name] = cache.digest(native.inflate(raw))
        state['packed_entries'][name] = dict(bytes=len(raw), sha256=cache.digest(raw))
    raw = native.compress(cache.advance_versions(service, objects, state['entries']))
    packed['versions'] = raw
    state['packed_entries']['versions'] = dict(bytes=len(raw), sha256=cache.digest(raw))
    cache.validate_inventory(state['entries'], service, root, objects)
    return packed


def _assemble(config, row, target, artifact=None, index=None):
    profile = config['document']['repositories'][row['profile']]
    if not all(profile.get(k) for k in ('cache_directory','shared_native_directory')):
        raise WorktreeError('Export requires a complete shared native cache')
    parent = config['config_path'].parent
    store = shared.SharedCache(parent / profile['cache_directory'], parent / profile['shared_native_directory'])
    with shared.database(store.path) as db:
        state, service = shared._snapshot(db, store.env)
        if any(state[key] != row[key] for key in shared._IDENTITY):
            raise WorktreeError('Native cache does not match the reviewed environment')
        replacements = _overlay(state, service, artifact, index) if artifact else None
        shared._restore(db, store.env, state, target, replacements=replacements)


def _report(row, path, output, edits):
    limit = changes.agent_reports.DIFF_PREVIEW_CHARS
    text = ''
    for name, (before, after) in edits.items():
        if len(text) > limit:
            break
        text = changes.append_preview(text, row['path']+'/'+name, before, after)
    return dict(component=row['path'], version=row['number'], repository_version=row['repository_version'],
                file=str(output/path.name), bytes=path.stat().st_size, sha256=resource_limits.file_digest(path),
                files=sorted(edits), diff=text[:limit], diff_truncated=len(text)>limit)


def _verify_destination(config, task, output):
    protected = [task.directory, task.git.directory, config['tasks_directory']]
    doc = config['document']
    for env in doc['environments'].values():
        protected.extend(env.get(k) for k in ('source_directory','tasks_directory','git_directory'))
    for profile in doc['repositories'].values():
        protected.extend(profile.get(k) for k in ('cache_directory','shared_native_directory'))
    if os.path.lexists(output) or any(output.is_relative_to((config['config_path'].parent / d).resolve())
                                       for d in protected if d):
        raise WorktreeError('Choose a new directory outside managed data')


def run(config, params, sync, invoke):
    reviewed = changes.reviewed_task(config, params, sync)
    task, rows, status, selected = reviewed
    roots = [params['component']] if 'component' in params else sorted(selected)
    if not roots or not set(roots) <= selected.keys() & rows.keys():
        raise WorktreeError('Choose changed components from workspace.diff')
    output = Path(params['output_directory']).resolve()
    _verify_destination(config, task, output)
    from crs_tools.compiler import platform_export
    tools = {}
    for root in roots:
        if root == 'src/cf':
            continue
        settings = agent_config.platform_settings(config['document'], config['config_path'], rows[root]['profile'])
        tool = platform_export.extension_tool(settings)
        if not tool:
            raise WorktreeError('Configure platform_tool or runtime.designer to verify extension compatibility')
        tools[tool] = None
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix='crs-export-', dir=output.parent) as temp:
        scratch = Path(temp)
        release = scratch / 'release'
        release.mkdir()
        main = (release if 'src/cf' in roots else scratch) / 'Configuration.cf'
        if 'src/cf' not in roots:
            _assemble(config, rows['src/cf'], main)
        extensions, reports = [], []
        for i, root in enumerate(roots):
            row = rows[root]
            directory = scratch / str(i)
            options = dict(params, component=root, output_directory=str(directory))
            target = main
            prepare = invoke
            if row['kind'] == 'cfe':
                target = release / (root.split('/')[-1]+'.cfe')
                options['main_cf'] = str(main)
                prepare = partial(invoke, workspace_export=target)
            def verify(stage, artifact):
                consume = partial(_assemble, config, row, target, artifact) if target == main else None
                commit_artifacts.validate_packet_metadata(stage, artifact['packet'], scratch, consume=consume)
            changes.prepare(config, options, sync, prepare, reviewed=reviewed, verify=verify)
            if target != main:
                if extension_image.read(target).manifest.root_id != row['root_id']:
                    raise WorktreeError('Extension identity changed')
                extensions.append((target, row['platform']))
            reports.append(_report(row, target, output, selected[root]))
        if extensions:
            profile = config['document']['repositories'][rows['src/cf']['profile']]
            # Each selected tool must accept the same complete set of extensions.
            for tool in tools:
                environment_export.check_extensions(main, extensions, tool, profile.get('compiler_timeout_seconds', 240))
        changes.reviewed_task(config, params, sync)
        _verify_destination(config, task, output)
        release.rename(output)
    return dict(files=reports, environment_commit=status['commit'], task_commit=status['task_commit'],
                diff_sha256=params['expected_diff_sha256'], captured=False, committed=False)
