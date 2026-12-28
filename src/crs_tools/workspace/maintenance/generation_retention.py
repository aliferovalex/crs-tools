"""Retire index-only generations of a successfully published Git workspace."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace import layers as workspace_layers
from crs_tools.workspace import baseline_reader
from crs_tools.workspace.maintenance import checkpoint_retention
from crs_tools.cache import baseline_state
from crs_tools.cache import repository_cache
from crs_tools.storage import workspace_index


def _physical(path, *, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if not valid or getattr(info, 'st_file_attributes', 0) & 0x400 or path.resolve(strict=True) != path:
        raise ValueError('unsafe_generation_path')
    return path


def _candidates(root, active):
    directory = _physical(root/'generations', directory=True)
    for folder in directory.iterdir():
        if folder.name == active or not re.fullmatch('[a-f0-9]{32}', folder.name):
            continue
        files = list(_physical(folder, directory=True).iterdir())
        if len(files) == 1 and (files[0].name == workspace_index.NATIVE
                                or re.fullmatch(r'\.retiring-[a-f0-9]{64}', files[0].name)):
            yield _physical(files[0])


def _check_binding(cache, current, expected, git, head):
    root = cache.directory
    pointer = json.loads((root/'baseline.json').read_bytes())
    if (pointer.get('pending_cf') or pointer.get('xml_history') or os.path.lexists(root/'baselines')
            or 'manifest' not in pointer or baseline_state.manifest_for(cache, pointer) != current
            or cache.index_checksum(current['cache_generation']) != expected or git.head() != head):
        raise ValueError('generation_in_use_or_changed')


def _inspect(path, current):
    stamp = repository_cache.cf_stamp(path)
    raw = path.read_bytes()
    signature = repository_cache.digest(raw)
    if path.name != workspace_index.NATIVE:
        # Only a verified, renamed pointer may outlive its SQLite transaction.
        if path.name != '.retiring-' + signature:
            raise ValueError('retirement_changed')
        ref = json.loads(raw)
        if ref.get('format') and ref.get('snapshot') == 'generations/' + path.parent.name:
            return stamp, signature, None
    state = workspace_index.decode(path.parent/workspace_index.NATIVE, raw,
                                   keyed=('objects','entries','packed_entries'))
    if (state['schema'] != 1 or state['generation'] != path.parent.name
            or any(state[k] != current[k] for k in ('repository_id','platform','root_id'))
            or not all(k in state for k in ('repository_version','cf_sha256','objects','entries'))):
        raise ValueError('foreign_generation')
    return stamp, signature, state['repository_version']


def _retire(root, plan, candidates, current, protected, report):
    retiring = []
    with workspace_index.release_generations(root, candidates, current, protected) as count:
        for path, stamp, signature in plan:
            folder = _physical(path.parent, directory=True)
            if list(folder.iterdir()) != [path] or repository_cache.cf_stamp(_physical(path)) != stamp:
                raise ValueError('generation_changed')
            target = folder / ('.retiring-' + signature)
            if path != target:
                path.rename(target)
            retiring.append((target, stamp))
    report['released_snapshots'] += count
    for target, stamp in retiring:
        if repository_cache.cf_stamp(_physical(target))[:4] != stamp[:4]:
            raise ValueError('generation_changed')
        target.unlink()
        report['bytes_removed'] += stamp[2]
        report['removed'] += 1
        target.parent.rmdir()


def _check_idle(root, env):
    if os.path.lexists(root/'initial-xml'):
        raise ValueError('initial_export_pending')
    if (os.path.lexists(root/'write.lock') or
            os.path.lexists(Path(env['source_directory'])/'.sources.sync'/'write.lock')):
        raise ValueError('workspace_locked')


def finish(config, baseline_id, *, dry_run=False, inspected=None, expected_plan=None):
    """Check all consumers first. The cache lock serializes publication and collection."""
    report = dict(status='unchanged', removed=0, bytes_removed=0, released_snapshots=0)
    env = config.get('environment_sync') or {}
    if not (env.get('source_directory') and config.get('shared_native_directory')):
        return report
    try:
        root = _physical(Path(config['cache_directory']).absolute(), directory=True)
        cache = repository_cache.Cache(root)
        current = baseline_state.header(root)
        generation = current['cache_generation']
        if current['baseline_id'] != baseline_id or not current.get('git_xml', {}).get('commit'):
            raise ValueError('baseline_not_published')
        manual = (dry_run or expected_plan is not None) and env.get('git_directory')
        generations = any(_candidates(root, generation))
        if not generations and not manual:
            if expected_plan is not None:
                raise ValueError('cleanup_plan_changed')
            return report
        if dry_run and inspected is not None:
            git, head, layers = inspected
        else:
            git, head, rows = agent_environment.local_snapshot(env)
            layers = workspace_layers.local_layers(env, head, rows)
        if os.path.lexists(root/'local-publication.json'):
            raise ValueError('local_publication_pending')
        if (not workspace_layers.layers_ready(layers)
                or layers['xml']['baseline_id'] != baseline_id or layers['cache']['generation'] != generation
                or current['git_xml']['commit'] != head):
            raise ValueError('workspace_not_ready')
        if dry_run:
            _check_idle(root, env)
        with nullcontext() if dry_run else cache.locked():
            if os.path.lexists(root/'initial-xml'):
                raise ValueError('initial_export_pending')
            expected = cache.index_checksum(generation)
            _check_binding(cache, current, expected, git, head)
            checkpoints = None
            if manual:
                checkpoints = checkpoint_retention.pending(git, env['environment'], head, current, expected)
                if checkpoints[0]:
                    report['checkpoint_cleanup'] = checkpoint_retention.collect(
                        config, git, head, current, checkpoints, dry_run=True)
                elif not generations:
                    if expected_plan is not None:
                        raise ValueError('cleanup_plan_changed')
                    return report
            _physical(root/workspace_index.DATABASE)
            _physical(root/'generations'/generation, directory=True)
            _physical(root/'generations'/generation/workspace_index.NATIVE)
            state = cache.load_index(keyed=True)
            if any(state[k] != current[k] for k in
                   ('repository_id','platform','repository_version','root_id','cf_sha256')):
                raise ValueError('native_and_xml_differ')
            if current.get('kind') == 'partial' or 'inventory_schema' in current:
                coverage = baseline_reader.lookup(root/'baselines'/baseline_id, current)
                if coverage.get('cache_index_sha256', expected) != expected:
                    raise ValueError('coverage_and_native_differ')
            protected = baseline_state.retained_inputs(root, current)
            plan = []
            for path in _candidates(root, generation):
                stamp, signature, version = _inspect(path, current)
                if version in protected.versions:
                    raise ValueError('pending_receipt')
                plan.append((path, stamp, signature))
            candidates = [(path.parent.name, signature) for path, _, signature in plan]
            if dry_run or expected_plan is not None:
                sizes = workspace_index.preview_generations(root, candidates, current, protected)
                proof = [str(root), head, baseline_id, generation, expected, sorted(candidates),
                         sorted(protected.baselines), sorted(protected.versions), sizes]
                if 'checkpoint_cleanup' in report:
                    proof.extend((checkpoints[0], report['checkpoint_cleanup']))
                token = repository_cache.digest(json.dumps(proof, sort_keys=True).encode())
                if expected_plan is not None and token != expected_plan:
                    raise ValueError('cleanup_plan_changed')
            if dry_run:
                if baseline_state.retained_inputs(root, current) != protected:
                    raise ValueError('pending_receipts_changed')
                _check_binding(cache, current, expected, git, head)
                for path, stamp, _ in plan:
                    if repository_cache.cf_stamp(_physical(path)) != stamp:
                        raise ValueError('generation_changed')
                _check_idle(root, env)
                return dict(report, status='preview', plan_sha256=token, candidates=sorted(key for key, _ in candidates),
                            bytes_planned=sum(stamp[2] for _, stamp, _ in plan), **sizes)
            _check_binding(cache, current, expected, git, head)
            if 'checkpoint_cleanup' in report:
                checkpoint_retention.collect(config, git, head, current, checkpoints,
                                             expected=report['checkpoint_cleanup'])
            if plan:
                _retire(root, plan, candidates, current, protected, report)
            if report['removed'] or 'checkpoint_cleanup' in report:
                report['status'] = 'removed'
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        report.update(status='deferred', reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    return report
