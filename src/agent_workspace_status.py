"""Read published environment markers without exporting, indexing or merging."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

import agent_environment
import agent_worktree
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


def _cache(cache):
    pointer = json.loads((cache / 'current.json').read_bytes())
    generation = pointer['generation']
    if not re.fullmatch('[0-9a-f]{32}', generation) or not re.fullmatch('[0-9a-f]{64}', pointer['state_sha256']):
        raise ValueError('Invalid cache pointer')
    folder = cache / 'generations' / generation
    present = all((folder / name).is_file() for name in ('repository-state.json', 'base.cf'))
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
    if 'git_xml' in manifest:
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


def _rlm(root, base, settings, xml, main, head):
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
        layers['cache'] = _read(_cache, cache)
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
        layers['rlm'] = _read(_rlm, root, base, primary['rlm'], layers['xml'], main, head)
    return layers


def _task(config, params, git, head, rows):
    task, revision, base, origin, committed, dirty = agent_worktree.task_state(config, params, git, head, rows)
    agent_worktree.check_origin(origin, rows)
    if task.head() != revision:
        raise ValueError('Task advanced during inspection')
    return dict(status='behind' if base != head else 'ready', **task.location(),
                task_commit=revision, base_commit=base, committed_files=len(committed), dirty_files=len(dirty))


def _tasks(config, git, head, rows):
    if not head:
        return {}
    found = {}
    for name, _, commit, _ in agent_worktree.registered_tasks(git, config):
        if '/' in name or git.execute('merge-base', commit, head, allowed=(0, 1)).returncode:
            continue
        found[name] = _read(_task, config, dict(task=name), git, head, rows)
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


def status(config, params, preview):
    git, head, rows = agent_environment.local_snapshot(config)
    items = list(_components(config, rows))
    layers = local_layers(config, head, rows)
    tasks = _tasks(config, git, head, rows)
    task = tasks.get(params['task'], dict(status='invalid')) if 'task' in params else None
    local = bool(head) and all(i['status'] == 'ready' for i in items)
    if 'source_directory' in config:
        local = local and all(layer['status'] == 'ready' for layer in layers.values())
    server = (_server(preview, head) if params.get('check_remote')
              else dict(status='not_checked', checked=False, checked_at=None))
    if git.head() != head:
        raise ValueError('Environment changed during inspection')
    action = None
    if any(v['status'] == 'locked' for v in layers.values()):
        action = 'check_lock'
    elif not local or server['status'] in ('blocked', 'needs_sync'):
        action = 'workspace.sync'
    elif task and task['status'] != 'ready':
        action = 'workspace.update' if task['status'] == 'behind' else 'inspect_task'
    return dict(environment=config['environment'], branch=git.source_branch, commit=head,
                git=dict(status='ready' if head else 'missing'), components=items, local_ready=local,
                tasks_directory=str(config['tasks_directory']), task_branch_prefix=config['task_branch_prefix'],
                task=task, tasks=tasks, server=server, next_action=action, **layers)
