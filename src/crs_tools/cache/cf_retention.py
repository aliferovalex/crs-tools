"""Retire verified workspace assemblies and superseded CF payloads."""
import json
import re
import stat

from crs_tools.cache import baseline_state as baseline, repository_cache as native, shared_native


def _transition(before, after):
    return (all(before[k] == after[k] for k in ('repository_id', 'platform', 'root_id'))
            and before['repository_version'] != after['repository_version']
            and before['cache_generation'] != after['cache_generation'])


def schedule(cache, pointer, manifest):
    """The pending list and the new XML pointer become visible in one atomic replace."""
    previous = json.loads((cache.directory/'baseline.json').read_bytes())
    old = baseline.manifest_for(cache, previous)
    if not _transition(old, manifest):
        return
    if 'git_xml' in old and not _payload(cache, old['cache_generation']).exists():
        if previous.get('pending_cf'):
            pointer['pending_cf'] = previous['pending_cf']
        return
    record = {k: previous[k] for k in ('baseline_id', 'manifest_sha256', 'manifest') if k in previous}
    pointer['pending_cf'] = [*previous.get('pending_cf', []), record]


def _payload(cache, generation):
    if not isinstance(generation, str) or not re.fullmatch('[0-9a-f]{32}', generation):
        raise ValueError('invalid_generation')
    path = cache.directory / 'generations' / generation / 'base.cf'
    if path.resolve() != path:
        raise ValueError('unsafe_cf_path')
    return path


def _checked_file(path, digest):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & 0x400):
        raise ValueError('unsafe_cf_file')
    stamp = native.cf_stamp(path)
    if native.cf_digest(path) != digest or stamp != native.cf_stamp(path):
        raise ValueError('cf_changed')
    return stamp


def _current_state(cache, current):
    state = cache.load_index()
    if (state['generation'] != current['cache_generation']
            or any(state[k] != current[k] for k in
                   ('repository_id','repository_version','root_id','platform','cf_sha256'))):
        raise ValueError('native_and_xml_differ')
    return state


def _check_current(cache, current, shared=None):
    active = _payload(cache, current['cache_generation'])
    state = _current_state(cache, current)
    if shared and 'git_xml' in current and not active.exists():
        store = shared_native.SharedCache(cache.directory, shared)
        stamp = native.cf_stamp(store.path)
        with store.reader(state):
            return store.path, stamp
    return active, _checked_file(active, current['cf_sha256'])


def _retire(cache, pointer, current, active, active_stamp, record):
    previous = baseline.manifest_for(cache, record)
    if not _transition(previous, current):
        raise ValueError('not_a_previous_generation')
    path = _payload(cache, previous['cache_generation'])
    try:
        stamp = _checked_file(path, previous['cf_sha256'])
    except FileNotFoundError:
        # A previous attempt may have unlinked the file just before a crash.
        if not path.exists() and not path.is_symlink():
            return 0
        raise
    if (json.loads((cache.directory/'baseline.json').read_bytes()) != pointer
            or cache.index_checksum(current['cache_generation']) is None
            or active.resolve(strict=True) != active or native.cf_stamp(active) != active_stamp
            or path.resolve(strict=True) != path or native.cf_stamp(path) != stamp):
        raise ValueError('generation_changed')
    path.unlink()
    return stamp[2]


def finish_temporary(config, baseline_id, commit):
    """Reclaim only a workspace-owned assembly, including one left by a failed run."""

    cache = native.Cache(config['cache_directory'])
    index = cache.directory/'current.json'
    try:
        if not index.is_file() or 'temporary_cf' not in json.loads(index.read_bytes()):
            return
        with cache.locked():
            if (cache.directory/'initial-xml').exists():
                raise ValueError('initial_export_pending')
            pointer = json.loads(index.read_bytes())
            if 'temporary_cf' not in pointer:
                return
            current = baseline.header(cache.directory)
            if (not commit or current['baseline_id'] != baseline_id
                    or current.get('git_xml', {}).get('commit') != commit):
                raise ValueError('baseline_changed')
            state = _current_state(cache, current)
            if not state.get('shared_generation') or index.resolve(strict=True) != index:
                raise ValueError('native_and_xml_differ')
            protected = baseline.retained_inputs(cache.directory, current)
            if baseline_id in protected.baselines or state['repository_version'] in protected.versions:
                raise ValueError('pending_receipt')
            path = _payload(cache, state['generation'])
            store = shared_native.SharedCache(cache.directory, config['shared_native_directory'])
            # A crash can leave just the ownership record after a successful unlink.
            removed = path.exists()
            with store.reader(state, verify_chunks=removed):
                if removed:
                    stamp = pointer['temporary_cf']
                    if stamp != list(native.cf_stamp(path)):
                        raise ValueError('cf_replaced')
                    if (list(_checked_file(path, state['cf_sha256'])) != stamp
                            or json.loads(index.read_bytes()) != pointer or path.resolve(strict=True) != path):
                        raise ValueError('generation_changed')
                    path.unlink()
            del pointer['temporary_cf']
            cache.write_pointer(pointer)
            return dict(status='removed', removed=int(removed), bytes_removed=stamp[2] if removed else 0)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(status='deferred', removed=0, bytes_removed=0,
                    reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)


def finish(config, baseline_id):
    """Only call after all requested local projections have succeeded."""
    report = dict(status='unchanged', removed=0, bytes_removed=0)
    if config.get('auto_remove_previous_cf') is not True:
        return report
    cache = native.Cache(config['cache_directory'])
    try:
        with cache.locked(), native.verified_generations():
            if (cache.directory/'initial-xml').exists():
                raise ValueError('initial_export_pending')
            pointer = json.loads((cache.directory/'baseline.json').read_bytes())
            if pointer['baseline_id'] != baseline_id:
                raise ValueError('baseline_changed')
            if not pointer.get('pending_cf'):
                return report
            current = baseline.manifest_for(cache, pointer)
            protected = baseline.retained_inputs(cache.directory, current)
            if protected.versions and any(
                    row['baseline_id'] in protected.baselines or
                    baseline.manifest_for(cache, row)['repository_version'] in protected.versions
                    for row in pointer['pending_cf']):
                raise ValueError('pending_receipt')
            active, stamp = _check_current(cache, current, config.get('shared_native_directory'))
            while pointer.get('pending_cf'):
                pending = pointer['pending_cf']
                if not isinstance(pending, list):
                    raise ValueError('invalid_pending_cf')
                size = _retire(cache, pointer, current, active, stamp, pending[0])
                if size:
                    report['removed'] += 1
                    report['bytes_removed'] += size
                    report['status'] = 'removed'
                if len(pending) > 1:
                    pointer['pending_cf'] = pending[1:]
                else:
                    del pointer['pending_cf']
                baseline.activate(cache, pointer)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report.update(status='deferred', reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    return report
