"""Inspect local publication markers independently of task and cleanup commands."""
import json
from pathlib import Path
import re
import subprocess

from .settings import rlm_settings
from crs_tools.workspace import environment_sources, rlm_recovery
from crs_tools.cache import baseline_state


def inspect_status(inspect, *args):
    try:
        return inspect(*args)
    except FileNotFoundError:
        return dict(status='missing')
    except (OSError, KeyError, TypeError, ValueError, AttributeError, subprocess.SubprocessError):
        return dict(status='invalid')


def read_marker(path):
    value = json.loads(path.read_bytes())
    if value['schema'] != 1 or value['status'] not in ('ready', 'pending'):
        raise ValueError('Invalid publication marker')
    return value


def _cache(cache, shared=None):
    from crs_tools.cache import shared_native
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
    manifest = baseline_state.header(cache)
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
    state = read_marker(root / '.crs-sources.json')
    result = dict(status=state['status'], commit=state['commit'], baseline_id=state['baseline_id'])
    if result['status'] == 'pending':
        if state.get('projection') != 'started':
            return result
        result.update(publication='pending', components={})
        for path, row in rows.items():
            cf = path == 'src/cf'
            marker = '.cf.crs.json' if cf else '.cfe-' + path.split('/')[-1] + '.crs.json'
            data = read_marker(root / marker) if (root / marker).is_file() else {}
            projected = (not data.get('replacing') and
                         (data.get('status') == 'ready' or cf and data.get('source_status') == 'ready')
                         and all(data.get(k) == row[k] for k in ('tree','repository_id','repository_version','root_id'))
                         and (not cf or (data.get('commit') == head and data.get('baseline_id') == state['baseline_id']
                                         and data.get('index_sha256') == row['index_sha256'])))
            result['components'][path] = 'ready' if projected else 'pending'
        if rows and all(value == 'ready' for value in result['components'].values()):
            result['status'] = 'ready'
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
    state = read_marker(root / '.cf.crs.json')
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
    elif state.get('managed') and not rlm_recovery.confirmed(index, directory, state):
        result['status'] = 'invalid'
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
        layers['cache'] = inspect_status(_cache, cache, base/shared if shared else None)
        layers['xml'] = inspect_status(_xml, cache, layers['cache'], main, head)
        xml = layers['xml']
        if xml['status'] == 'ready':
            xml['number'] = main['number']
        if layers['cache']['status'] == 'ready' and layers['cache']['generation'] == xml.get('cache_generation'):
            layers['cache'].update(repository_version=xml['repository_version'], number=xml.get('number'))
        if (cache / 'write.lock').exists():
            layers['cache']['status'] = 'locked'
    layers['sources'] = inspect_status(_sources, config, head, rows, layers['xml'])
    root = config['source_directory']
    if (root / '.sources.sync' / 'write.lock').exists():
        layers['sources']['status'] = 'locked'
    if primary.get('rlm'):
        settings = rlm_settings(config['document'], primary)
        layers['rlm'] = inspect_status(_rlm, root, base, settings, layers['xml'], rows, head)
    return layers


def layers_ready(layers):
    """Only an explicitly unconfigured RLM layer may be absent from the publication."""
    return (all(layers.get(name, {}).get('status') == 'ready' for name in ('cache', 'xml', 'sources'))
            and layers.get('sources', {}).get('publication') != 'pending'
            and layers.get('rlm', {}).get('status') in ('ready', 'not_configured'))
