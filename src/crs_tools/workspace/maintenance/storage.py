"""Environment-scoped, offline accounting and maintenance for CLI and MCP."""
import os
from pathlib import Path
import sqlite3
import subprocess

from crs_tools.workspace.layers import read_marker
from crs_tools.workspace.maintenance import usage
from crs_tools.workspace.maintenance import checkpoint_retention
from crs_tools.workspace.settings import rlm_settings
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace import workspace_status as agent_workspace_status
from crs_tools.workspace.tasks import worktree as agent_worktree
from crs_tools.workspace.maintenance import generation_retention
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.workspace.maintenance import workspace_compact
from crs_tools.cache import shared_native
from crs_tools.storage import workspace_index

LOCAL_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error, subprocess.SubprocessError)


class StorageError(ValueError):
    pass


def _environments(config, scope):
    if scope == 'environment':
        yield config
        return
    document = config['document']
    path = config['config_path']
    for name, row in sorted(document['environments'].items()):
        if (path.parent/row['git_directory']).absolute() == config['git_directory'].absolute():
            yield agent_environment.settings(document, path, name)


def _primary(config):
    return config['document']['repositories'][config['components']['src/cf']]


def _database_files(roots, name, database):
    roots.setdefault(database, name)
    for suffix in ('-wal','-shm','-journal'):
        side = database.with_name(database.name + suffix)
        if side.exists():
            roots.setdefault(side, name+suffix)


def storage(config, scope):
    git, _, _ = agent_environment.local_snapshot(config)
    base = config['config_path'].parent
    roots = {config['git_directory']:'git'}
    sources = set()
    databases = {}
    unresolved = []
    checkpoints = []
    history = []
    for env in _environments(config, scope):
        name = env['environment']
        try:
            history.append(checkpoint_retention.inspect(git, name))
        except LOCAL_ERRORS:
            unresolved.append(name+'/checkpoints')
        primary = _primary(env)
        if primary.get('cache_directory'):
            cache = base/primary['cache_directory']
            if (cache/'initial-xml').exists():
                checkpoints.append(name)
            roots.setdefault(cache, name+'/cache')
            db = cache/workspace_index.DATABASE
            databases.setdefault(db, (name, 'workspace'))
        if primary.get('shared_native_directory'):
            db = base/primary['shared_native_directory']/shared_native.DATABASE
            _database_files(roots, 'shared/native', db)
            databases.setdefault(db, (name, 'native'))
        source = env.get('source_directory')
        if not source:
            continue
        sources.add(source.parent)
        for part in ('cf','cfe'):
            roots.setdefault(source/part, name+'/'+part)
        for marker in (source/'.cf.crs.json',source/'.crs-sources.json',
                       source.parent/'.crs-snapshot.json',source.parent/'.git'):
            if marker.is_file():
                roots.setdefault(marker, name+'/'+marker.name)
        if primary.get('rlm'):
            settings = rlm_settings(config['document'], primary)
            try:
                state = read_marker(source/'.cf.crs.json')
                index = Path(state['index_file'])
                if (base/settings['index_directory']).resolve() not in index.resolve().parents:
                    raise ValueError('unbound_index')
                _database_files(roots, name+'/rlm', index)
            except LOCAL_ERRORS:
                unresolved.append(name+'/rlm')
    if scope == 'project':
        for fields in agent_worktree.registered_worktrees(git):
            path = Path(fields['worktree'])
            if path not in sources:
                roots.setdefault(path, 'worktree/'+path.name)
    result = usage.measure((name, path) for path,name in roots.items())
    details = [dict(environment=name, **workspace_compact.inspect(db, kind))
               for db,(name,kind) in databases.items()]
    if unresolved or any(r['status']=='unavailable' for r in details):
        result['status'] = 'partial'
    return dict(result, environment=config['environment'], scope=scope, databases=details,
                unresolved=unresolved, initial_exports=checkpoints, sync_checkpoints=history)


def run(config, action, params):
    if action == 'workspace.storage':
        return storage(config, params['scope'])
    dry_run = params['dry_run']
    expected = None if dry_run else params['plan_sha256']
    if not dry_run and not expected:
        raise StorageError('missing_plan')
    if action == 'workspace.cleanup':
        settings = agent_workspace_status.maintenance_settings(config)
        if not settings:
            return dict(status='not_configured', dry_run=dry_run)
        current = repository_baseline.header(Path(settings['cache_directory']))
        result = generation_retention.finish(settings, current['baseline_id'], dry_run=dry_run,
                                             expected_plan=expected)
        if result.get('reason') == 'cleanup_plan_changed':
            raise StorageError('cleanup_plan_changed')
    elif action == 'workspace.compact':
        primary = _primary(config)
        base = config['config_path'].parent
        kind = params['database']
        settings = {k:base/primary[k] for k in ('cache_directory','shared_native_directory') if primary.get(k)}
        if 'cache_directory' not in settings or kind == 'native' and 'shared_native_directory' not in settings:
            return dict(status='not_configured', dry_run=dry_run)
        root = settings['cache_directory']
        if os.path.lexists(root/'write.lock'):
            raise StorageError('workspace_locked')
        try:
            if dry_run:
                result = workspace_compact.compact(settings, kind)
            else:
                generation_retention._physical(root.absolute(), directory=True)
                with repository_cache.Cache(root).locked():
                    result = workspace_compact.compact(settings, kind, expected)
        except ValueError as exc:
            raise StorageError(str(exc)) from exc
        except sqlite3.OperationalError as exc:
            raise StorageError('database_busy_or_unavailable') from exc
    else:
        raise StorageError('unknown_operation')
    return dict(result, environment=config['environment'], dry_run=dry_run)
