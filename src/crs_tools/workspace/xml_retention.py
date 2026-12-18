"""Collect only registered immutable XML deltas, newest consumers before providers."""
import json
import os
import shutil
import stat

from crs_tools.exports import partial_baseline as partial
from crs_tools.storage.frozen_inputs import is_link, require_link, snapshot_id
from crs_tools.cache import baseline_state as baseline
from crs_tools.cache import repository_cache as native
from crs_tools.storage import workspace_index


def _folders(cache):
    root = cache.directory/'baselines'
    if root.resolve(strict=True) != root:
        raise ValueError('unsafe_baselines')
    return {entry.name for entry in root.iterdir() if snapshot_id(entry.name)}


def schedule(cache, pointer, manifest):
    previous = json.loads((cache.directory/'baseline.json').read_bytes())
    # Pre-policy snapshots may be fixtures or sources of external readers.
    history = previous.get('xml_history')
    if history is None:
        history = dict(protected=sorted(_folders(cache) - {manifest['baseline_id']}), records=[])
    if history['records'] and history['records'][-1]['baseline_id'] != previous['baseline_id']:
        raise ValueError('XML history does not end at the previous baseline')
    history['records'].append({k: pointer[k] for k in ('baseline_id','manifest_sha256')})
    pointer['xml_history'] = history


def _manifest(root, record):
    if root.resolve(strict=True) != root:
        raise ValueError('unsafe_xml_directory')
    path = root/'manifest.json'
    if path.resolve(strict=True) != path:
        raise ValueError('unsafe_xml_manifest')
    return baseline.checked_manifest(path.read_bytes(), record)


def _plan(cache, pointer):
    history = pointer['xml_history']
    records = history['records']
    if not records or any(records[-1][k] != pointer[k] for k in ('baseline_id','manifest_sha256')):
        raise ValueError('xml_history_mismatch')
    known = set(history['protected'])
    graph = {}
    root = cache.directory/'baselines'
    for row in records:
        key = partial.key(row['baseline_id'])
        if key in known:
            raise ValueError('duplicate_snapshot')
        known.add(key)
        if row.get('retiring'):
            continue
        manifest = _manifest(root/key, row)
        origins = set(manifest['xml_retention']['origins'])
        if key in origins or not origins <= known:
            raise ValueError('invalid_xml_dependency')
        graph[key] = origins
    if _folders(cache) - known:
        raise ValueError('unknown_snapshot')
    keep = {pointer['baseline_id']} | {item['baseline_id'] for item in pointer.get('pending_cf', [])}
    protected, _ = baseline.retained_inputs(cache.directory, baseline.header(cache.directory))
    keep.update(protected)
    for key in reversed(graph):
        if key in keep:
            keep.update(graph[key])
    return [row for row in reversed(records) if row['baseline_id'] not in keep]


def _audit(folder, row, active, *, resume=False):
    manifest = _manifest(folder, row)
    if (manifest.get('kind') != 'partial' or
            any(manifest[k] != active[k] for k in ('repository_id','platform','root_id'))):
        raise ValueError('foreign_snapshot')
    if {p.name for p in folder.iterdir()} != {'manifest.json','coverage.json','xml'}:
        raise ValueError('unexpected_snapshot_contents')
    for p in (folder/'coverage.json', folder/'xml'):
        if p.resolve(strict=True) != p:
            raise ValueError('unsafe_snapshot_contents')
    if resume:
        raw = (folder/'coverage.json').read_bytes()
        if native.digest(raw) != manifest['coverage_sha256']:
            raise ValueError('coverage_changed')
        data = workspace_index.decode(folder.parent/row['baseline_id']/workspace_index.XML,raw)
    else:
        marker = folder/'xml'/partial.MARKER
        if marker.resolve(strict=True) != marker:
            raise ValueError('unsafe_snapshot_marker')
        data = partial.verify(folder, manifest)
    links = data.get('shared_directories', {})
    if sorted(set(links.values())) != manifest['xml_retention']['origins']:
        raise ValueError('xml_sources_changed')
    # Never descend through directory junctions, including on Windows.
    def walk(directory, prefix):
        with os.scandir(directory) as entries:
            for entry in entries:
                name = prefix + entry.name
                info = entry.stat(follow_symlinks=False)
                if name in links:
                    if not is_link(info):
                        raise ValueError('missing_snapshot_link')
                    if not resume:
                        require_link(folder/'xml', name, links[name])
                elif is_link(info):
                    raise ValueError('unexpected_snapshot_link')
                elif stat.S_ISDIR(info.st_mode):
                    walk(entry.path, name+'/')
                elif not stat.S_ISREG(info.st_mode) or name != partial.MARKER and name not in data['files']:
                    raise ValueError('unexpected_snapshot_file')
    walk(folder/'xml', '')


def _collect(cache, pointer, row, active):
    root = cache.directory/'baselines'
    key = partial.key(row['baseline_id'])
    folder = root/key
    retired = root/('.retiring-'+key)
    resume = not folder.exists()
    if folder.exists():
        if retired.exists() or retired.is_symlink():
            raise ValueError('retirement_path_occupied')
        _audit(folder, row, active)
        if json.loads((cache.directory/'baseline.json').read_bytes()) != pointer:
            raise ValueError('baseline_changed')
        info = folder.stat()
        row['retiring'] = [info.st_dev, info.st_ino]
        baseline.activate(cache, pointer)
        folder.rename(retired)
    elif not row.get('retiring'):
        raise ValueError('missing_snapshot')
    if retired.exists():
        info = retired.stat()
        if retired.resolve(strict=True) != retired or row['retiring'] != [info.st_dev, info.st_ino]:
            raise ValueError('unsafe_retirement_path')
        if (retired/'xml').exists():
            if resume:
                _audit(retired, row, active, resume=True)
            shutil.rmtree(retired/'xml')
        for name in ('coverage.json', 'manifest.json'):
            (retired/name).unlink(missing_ok=True)
        retired.rmdir()
    workspace_index.release_xml(cache.directory, key)
    pointer['xml_history']['records'].remove(row)
    baseline.activate(cache, pointer)


def finish(config, baseline_id):
    report = dict(status='unchanged', removed=0)
    if not config.get('xml_compact_interval'):
        return report
    cache = native.Cache(config['cache_directory'])
    try:
        with cache.locked():
            pointer = json.loads((cache.directory/'baseline.json').read_bytes())
            if pointer['baseline_id'] != baseline_id:
                raise ValueError('baseline_changed')
            if not pointer.get('xml_history'):
                return report
            plan = _plan(cache, pointer)
            if plan:
                active = baseline.header(cache.directory)
                if cache.index_checksum(active['cache_generation']) is None:
                    raise ValueError('generation_changed')
                for row in plan:
                    _collect(cache, pointer, row, active)
                    report.update(status='removed', removed=report['removed']+1)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report.update(status='deferred', reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    return report
