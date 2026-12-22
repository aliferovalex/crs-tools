"""Local environment registry, component identity and immutable Git snapshot."""
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from crs_tools.workspace.settings import rlm_settings
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace.git_repository import Git, source_reference


DEFAULT_TASK_PREFIX = 'codex/'


def _task_layout(document, entry, config):
    prefix = entry.get('task_branch_prefix', DEFAULT_TASK_PREFIX)
    if not isinstance(prefix, str) or not re.fullmatch(r'(?:[\w][\w.-]*/)*[\w][\w.-]*/?', prefix):
        raise ValueError('Expected task_branch_prefix such as feature/')
    prefix = prefix.rstrip('/') + '/'
    if prefix.split('/')[0].casefold() in ('storage', 'refs') or prefix.casefold().startswith('codex/crs-work/'):
        raise ValueError('Reserved task branch prefix')
    source_reference(prefix + 'task')
    base = config['config_path'].parent
    value = entry.get('tasks_directory')
    if 'tasks_directory' in entry:
        if (not isinstance(value, str) or not value.strip() or '\0' in value
                or (Path(value).anchor and not Path(value).is_absolute())):
            raise ValueError('Expected tasks_directory')
        root = base / value
    else:
        root = config['git_directory'].parent / 'tasks'
    root = Path(os.path.abspath(root))
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise ValueError('Expected a physical tasks_directory')
    protected = [config['config_path']]
    for env in document['environments'].values():
        if isinstance(env, dict):
            protected.extend(env.get(k) for k in ('git_directory', 'source_directory'))
    for profile in document.get('repositories', {}).values():
        if isinstance(profile, dict):
            protected.extend(profile.get(k) for k in ('cache_directory', 'shared_native_directory'))
            if isinstance(profile.get('rlm'), dict):
                settings = rlm_settings(document, profile)
                protected.extend(settings.get(k) for k in ('directory', 'index_directory'))
    for path in protected:
        if isinstance(path, (str, Path)) and path:
            other = Path(os.path.abspath(base / path))
            if root == other or root in other.parents or other in root.parents:
                raise ValueError('tasks_directory overlaps configuration or managed data')
    config.update(tasks_directory=root, task_branch_prefix=prefix)


def settings(document, config_path, environment):
    environments = document.get('environments')
    if not isinstance(environments, dict) or environment not in environments:
        raise ValueError('Unknown workspace environment')
    entry = environments[environment]
    from crs_tools.workspace.revision_history import MODES
    optional = {'diagnostics', 'commit_mode', 'source_directory', 'tasks_directory', 'task_branch_prefix'}
    if not isinstance(entry, dict) or set(entry) - optional != {'git_directory', 'configuration', 'extensions'}:
        raise ValueError('Expected git_directory, configuration and extensions')
    if entry.get('commit_mode', 'per_revision') not in MODES:
        raise ValueError('Invalid environment commit_mode')
    if not isinstance(entry['extensions'], dict) or not isinstance(entry['git_directory'], str) or not entry['git_directory'].strip():
        raise ValueError('Invalid environment settings')
    components = {'src/cf': snapshot.snapshot_name(entry['configuration'])}
    for name, profile in entry['extensions'].items():
        components[snapshot.component_path(name)] = None if profile is None else snapshot.snapshot_name(profile)
    if len(set(p.casefold() for p in components)) != len(components):
        raise ValueError('Duplicate component path')
    profiles = [name.casefold() for name in components.values() if name is not None]
    if len(set(profiles)) != len(profiles):
        raise ValueError('Duplicate component profile')
    result = dict(limits={}, config_path=config_path, document=document,
                git_directory=config_path.parent / Path(entry['git_directory']),
                environment=snapshot.snapshot_name(environment), components=components)
    if 'diagnostics' in entry:
        from crs_tools.workspace.diagnostic_analysis import settings as diagnostics_settings
        result['diagnostics'] = diagnostics_settings(entry['diagnostics'], config_path.parent)
        if not result['diagnostics'] and entry['diagnostics'].get('exclude_vendor_locked'):
            result['exclude_vendor_locked'] = True  # Offline reports without a configured analyzer.
    if 'commit_mode' in entry:
        result['commit_mode'] = entry['commit_mode']
    if 'source_directory' in entry:
        value = entry['source_directory']
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Expected source_directory')
        result['source_directory'] = Path(os.path.abspath(config_path.parent / value))
    _task_layout(document, entry, result)
    return result


def bootstrap_selection(path, document, components):
    """Validate the entire requested scope before initializing any mirror."""
    if not isinstance(components, dict) or not components:
        raise ValueError('Expected environments and their extension names')
    selected = []
    directories = set()
    for name, extensions in components.items():
        env = settings(document, path, name)
        expected = document['environments'][name]['extensions']
        if (not isinstance(extensions, list) or not all(isinstance(x, str) for x in extensions)
                or sorted(extensions) != sorted(expected) or 'source_directory' not in env
                or any(p not in document['repositories'] for p in env['components'].values())):
            raise ValueError('Unexpected component selection')
        primary = document['repositories'][env['components']['src/cf']]
        if not isinstance(primary, dict) or primary.get('sync_environment') != name:
            raise ValueError('Missing workspace binding')
        if primary.get('cache_directory'):
            directories.add((path.parent / primary['cache_directory']).resolve())
        directories.add(env['source_directory'].resolve())
        selected.append(env)
    if (len({e['git_directory'].resolve() for e in selected}) != 1
            or len({e['environment'].casefold() for e in selected}) != len(selected)
            or len(directories) != 2 * len(selected)
            or any(parent in directories for d in directories for parent in d.parents)):
        raise ValueError('Expected one mirror and separate source and cache directories')
    return selected


def component_action(row, prior, source):
    if not prior:
        return 'initialize'
    legacy = prior['coverage'] == 'selected-objects-only'
    endpoint = snapshot.snapshot_endpoint(source['url'])
    if (row['repository_id'] != prior['repository_id'] or source['platform'] != prior['platform']
            or (legacy and prior['repo_path'] != urlsplit(endpoint).path.strip('/'))
            or (not legacy and (prior['endpoint'] != endpoint or prior['profile'] != row['profile']))):
        row['reason'] = 'binding_changed'
        return 'blocked'
    same_id = row['repository_version'] == prior['repository_version']
    if row['number'] < prior['number'] or same_id != (row['number'] == prior['number']):
        row['reason'] = 'revision_conflict'
        return 'blocked'
    if legacy:
        return 'initialize'
    return 'reuse' if same_id else 'refresh'


def local_snapshot(config):
    environment = config['environment']
    git = Git(config['git_directory'], 'storage/' + environment)
    if git.execute('rev-parse', '--is-bare-repository').stdout.strip() != b'true':
        raise ValueError('Expected a bare repository')
    head = git.head()
    return git, head, snapshot.read_snapshot(git, head, environment)
