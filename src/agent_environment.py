"""Local environment registry, component identity and immutable Git snapshot."""
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import environment_snapshot as snapshot
from xml_git import Git, source_reference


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
                protected.extend(profile['rlm'].get(k) for k in ('directory', 'index_directory'))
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
    optional = {'source_directory', 'tasks_directory', 'task_branch_prefix'}
    if not isinstance(entry, dict) or set(entry) - optional != {'git_directory', 'configuration', 'extensions'}:
        raise ValueError('Expected git_directory, configuration and extensions')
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
    if 'source_directory' in entry:
        value = entry['source_directory']
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Expected source_directory')
        result['source_directory'] = Path(os.path.abspath(config_path.parent / value))
    _task_layout(document, entry, result)
    return result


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
