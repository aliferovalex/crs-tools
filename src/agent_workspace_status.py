"""Read published environment markers without exporting, indexing or merging."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from agent_config import rlm_settings
import agent_environment
import agent_worktree
import environment_sources
import repository_baseline


def _read(inspect, *args):
    try:
        return inspect(*args)
    except FileNotFoundError:
        return dict(status='missing')
    except (OSError, KeyError, TypeError, ValueError, AttributeError, subprocess.SubprocessError):
        return dict(status='invalid')


def _marker(path):
    value = json.loads(path.read_bytes())
    if value['schema'] != 1 or value['status'] not in ('ready', 'pending'):
        raise ValueError('Invalid publication marker')
    return value


def _cache(cache, shared=None):
    import shared_native
    pointer = json.loads((cache / 'current.json').read_bytes())
    generation = pointer['generation']
    if not re.fullmatch('[0-9a-f]{32}', generation) or not re.fullmatch('[0-9a-f]{64}', pointer['state_sha256']):
        raise ValueError('Invalid cache pointer')
    folder = cache / 'generations' / generation
    present = (folder/'repository-state.json').is_file() and shared_native.available(cache, generation, shared)
    return dict(status='ready' if present else 'missing', generation=generation)


def _xml(cache, native, main, head=None):
    if not (cache / 'baseline.json').is_file():
        return dict(status='missing')
    manifest = repository_baseline.header(cache)
    bound = all(manifest[key] == main.get(key) for key in ('repository_id','repository_version','root_id','platform'))
    generation = manifest['cache_generation']
    current = native.get('generation') == generation and native['status'] == 'ready'
    result = dict(status='ready' if current and bound else 'stale',
                  baseline_id=manifest['baseline_id'], repository_version=manifest['repository_version'],
                  cache_generation=generation, kind=manifest.get('kind','complete'), layout=manifest.get('workspace_layout', 'xml'))
    if manifest.get('working_directory'):
        result['status'] = 'migration_required'
    elif 'git_xml' in manifest:
        pin = manifest['git_xml']
        result.update(commit=pin['commit'], tree=pin['tree'])
        if pin['commit'] is None:
            result['status'] = 'pending'
        elif (head != pin['commit'] or main.get('tree') != pin['tree']
              or main.get('index_sha256') != pin['index_sha256']):
            result['status'] = 'stale'
    elif result['layout'] != 'git' and not (cache / 'baselines' / result['baseline_id'] / 'xml').is_dir():
        result['status'] = 'missing'
    return result


def _sources(config, head, rows, xml):
    root = config['source_directory']
    state = _marker(root / '.crs-sources.json')
    result = dict(status=state['status'], commit=state['commit'], baseline_id=state['baseline_id'])
    if result['status'] == 'pending':
        return result
    if (state['environment'] != config['environment'] or state['commit'] != head
            or state['baseline_id'] != xml.get('baseline_id')
            or state['components'] != {k: v['tree'] for k, v in rows.items()}):
        result['status'] = 'stale'
    missing = [k for k in rows if not (root / k.removeprefix('src/') / 'Configuration.xml').is_file()]
    if missing:
        result.update(status='missing', missing=missing)
    return result


def _rlm(root, base, settings, xml, rows, head):
    main = rows.get('src/cf', {})
    directory = (base / settings['directory']).resolve()
    if directory != root / 'cf':
        return dict(status='invalid')
    state = _marker(root / '.cf.crs.json')
    result = dict(status=state['status'], baseline_id=state['baseline_id'],
                  commit=state.get('commit'), tree=state.get('tree'))
    if result['status'] == 'pending':
        return result
    index_root = (base / settings['index_directory']).resolve()
    profile = dict(index_directory=str(index_root), executable=str((base / settings['executable']).resolve()),
                   compact=settings.get('compact', False))
    index = Path(state['index_file']).resolve()
    if index_root not in index.parents:
        return dict(status='invalid')
    if (not head or result['commit'] != head or result['tree'] != main.get('tree')
            or state.get('extension_trees', {}) != environment_sources.extension_trees(root, rows)
            or state.get('index_sha256') != main.get('index_sha256')
            or state['profile'] != profile or state['baseline_id'] != xml.get('baseline_id')
            or any(state[k] != main.get(k) for k in ('repository_id','root_id','repository_version'))):
        result['status'] = 'stale'
    elif not index.is_file():
        result['status'] = 'missing'
    else:
        result.update(modules=int(state['counts']['modules']), methods=int(state['counts']['methods']))
    return result


def local_layers(config, head, rows):
    layers = {name: dict(status='not_configured') for name in ('cache','xml','sources','rlm')}
    if 'source_directory' not in config:
        return layers
    primary = config['document']['repositories'].get(config['components']['src/cf'], {})
    base = config['config_path'].parent
    main = rows.get('src/cf', {})
    if primary.get('cache_directory'):
        cache = base / primary['cache_directory']
        shared = primary.get('shared_native_directory')
        layers['cache'] = _read(_cache, cache, base/shared if shared else None)
        layers['xml'] = _read(_xml, cache, layers['cache'], main, head)
        xml = layers['xml']
        if xml['status'] == 'ready':
            xml['number'] = main['number']
        if layers['cache']['status'] == 'ready' and layers['cache']['generation'] == xml.get('cache_generation'):
            layers['cache'].update(repository_version=xml['repository_version'], number=xml.get('number'))
        if (cache / 'write.lock').exists():
            layers['cache']['status'] = 'locked'
    layers['sources'] = _read(_sources, config, head, rows, layers['xml'])
    root = config['source_directory']
    if (root / '.sources.sync' / 'write.lock').exists():
        layers['sources']['status'] = 'locked'
    if primary.get('rlm'):
        settings = rlm_settings(config['document'], primary)
        layers['rlm'] = _read(_rlm, root, base, settings, layers['xml'], rows, head)
    return layers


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
        found[name] = _read(_task, reader, name, rows)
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


def layers_ready(layers):
    """Only an explicitly unconfigured RLM layer may be absent from the publication."""
    return (all(layers.get(name, {}).get('status') == 'ready' for name in ('cache', 'xml', 'sources'))
            and layers.get('rlm', {}).get('status') in ('ready', 'not_configured'))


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
    import generation_retention
    settings = maintenance_settings(config)
    if not settings:
        return dict(status='not_configured')
    if not layers_ready(layers):
        return dict(status='deferred', reason='workspace_not_ready')
    return generation_retention.finish(settings, layers['xml']['baseline_id'], dry_run=True,
                                       inspected=(git, head, layers))


def status(config, params, preview):
    git, head, rows = agent_environment.local_snapshot(config)
    items = list(_components(config, rows))
    layers = local_layers(config, head, rows)
    tasks = _tasks(config, git, head, rows)
    task = tasks.get(params['task'], dict(status='invalid')) if 'task' in params else None
    local = bool(head) and all(i['status'] == 'ready' for i in items)
    if 'source_directory' in config:
        local = local and layers_ready(layers)
    server = (_server(preview, head) if params.get('check_remote')
              else dict(status='not_checked', checked=False, checked_at=None))
    if params.get('preview_cleanup'):
        layers = dict(layers, generation_cleanup=_read(_cleanup_preview, config, git, head, layers))
    if git.head() != head:
        raise ValueError('Environment changed during inspection')
    action = None
    if any(v['status'] == 'locked' for v in layers.values()):
        action = 'check_lock'
    elif layers['xml']['status'] == 'migration_required':
        action = 'workspace.init'
    elif not local or server['status'] in ('blocked', 'needs_sync'):
        action = 'workspace.sync'
    elif task and task['status'] != 'ready':
        action = 'workspace.update' if task['status'] == 'behind' else 'inspect_task'
    return dict(environment=config['environment'], branch=git.source_branch, commit=head,
                git=dict(status='ready' if head else 'missing'), components=items, local_ready=local,
                tasks_directory=str(config['tasks_directory']), task_branch_prefix=config['task_branch_prefix'],
                task=task, tasks=tasks, server=server, next_action=action, **layers)
