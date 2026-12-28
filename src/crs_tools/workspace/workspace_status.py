"""Read published environment markers without exporting, indexing or merging."""
from datetime import datetime, timezone

from crs_tools.workspace import layers as workspace_layers
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace.tasks import worktree as agent_worktree


def _task(reader, name, rows):
    task, revision, base, origin, committed, dirty = reader.read(dict(task=name))
    agent_worktree.check_origin(origin, rows)
    if task.head() != revision:
        raise ValueError('Task advanced during inspection')
    return dict(status='behind' if base != reader.initial else 'ready', **task.location(),
                task_commit=revision, base_commit=base, committed_files=len(committed), dirty_files=len(dirty))


def _tasks(config, git, head, rows):
    if not head or 'tree' not in rows['src/cf']:
        return {}
    found = {}
    reader = agent_worktree.TaskReader(config, git, head, rows)
    for name, _, commit, _ in reader.registrations:
        if '/' in name or not reader.base(commit):
            continue
        found[name] = workspace_layers.inspect_status(_task, reader, name, rows)
    return found


def _components(config, rows):
    registry = config['components']
    sources = config['document']['repositories']
    for path in sorted(registry.keys() | rows.keys()):
        profile = registry.get(path)
        old = rows.get(path)
        item = dict(path=path, profile=profile, number=old and old['number'],
                    repository_version=old and old['repository_version'])
        if profile not in sources:
            yield dict(item, status='unresolved' if path in registry else 'unregistered')
        elif not old:
            yield dict(item, status='missing')
        else:
            probe = dict(old, profile=profile)
            action = agent_environment.component_action(probe, old, sources[profile])
            yield dict(item, status='ready' if action == 'reuse' else probe.get('reason', 'stale'))


def _server(preview, head):
    plan = preview()
    if plan['commit'] != head or not plan['dry_run']:
        raise ValueError('Unexpected synchronization preview')
    current = all(row['action'] == 'reuse' for row in plan['components'])
    return dict(status=('current' if current else 'needs_sync') if plan['ready'] else 'blocked',
                checked=plan['ready'], checked_at=datetime.now(timezone.utc).isoformat() if plan['ready'] else None,
                components=[{k: row[k] for k in ('path','action','number','repository_version','reason') if k in row}
                            for row in plan['components']])


def maintenance_settings(config):
    if 'source_directory' not in config:
        return None
    profile = config['document']['repositories'][config['components']['src/cf']]
    if not (profile.get('cache_directory') and profile.get('shared_native_directory')):
        return None
    base = config['config_path'].parent
    return dict(cache_directory=base/profile['cache_directory'],
                shared_native_directory=base/profile['shared_native_directory'], environment_sync=config)


def _cleanup_preview(config, git, head, layers):
    from crs_tools.workspace.maintenance import generation_retention
    settings = maintenance_settings(config)
    if not settings:
        return dict(status='not_configured')
    if not workspace_layers.layers_ready(layers):
        return dict(status='deferred', reason='workspace_not_ready')
    return generation_retention.finish(settings, layers['xml']['baseline_id'], dry_run=True,
                                       inspected=(git, head, layers))


def status(config, params, preview):
    from crs_tools.workspace import sync_report
    reports = sync_report.status(config)
    if params.get('last_sync_only'):
        return dict(environment=config['environment'], **reports)
    git, head, rows = agent_environment.local_snapshot(config)
    items = list(_components(config, rows))
    layers = workspace_layers.local_layers(config, head, rows)
    tasks = _tasks(config, git, head, rows)
    task = tasks.get(params['task'], dict(status='invalid')) if 'task' in params else None
    local = bool(head) and all(i['status'] == 'ready' for i in items)
    if 'source_directory' in config:
        local = local and workspace_layers.layers_ready(layers)
    server = (_server(preview, head) if params.get('check_remote')
              else dict(status='not_checked', checked=False, checked_at=None))
    if params.get('preview_cleanup'):
        layers = dict(layers, generation_cleanup=workspace_layers.inspect_status(_cleanup_preview, config, git, head, layers))
    if git.head() != head:
        raise ValueError('Environment changed during inspection')
    action = None
    if (any(item['status'] == 'running' for item in reports['sync_progress'])
            or config.get('source_directory') and sync_report.writer_path(config).exists()):
        action = 'wait_for_sync'
    elif any(v['status'] == 'locked' for v in layers.values()):
        action = 'check_lock'
    elif layers['xml']['status'] == 'migration_required':
        action = 'workspace.init'
    elif not local or server['status'] in ('blocked', 'needs_sync'):
        advice = (reports.get('last_sync') or {}).get('next_action')
        action = advice if advice and advice != 'wait_for_sync' else 'workspace.sync'
    elif task and task['status'] != 'ready':
        action = 'workspace.update' if task['status'] == 'behind' else 'inspect_task'
    return dict(environment=config['environment'], branch=git.source_branch, commit=head, **reports,
                git=dict(status='ready' if head else 'missing'), components=items, local_ready=local,
                tasks_directory=str(config['tasks_directory']), task_branch_prefix=config['task_branch_prefix'],
                task=task, tasks=tasks, server=server, next_action=action, **layers)
