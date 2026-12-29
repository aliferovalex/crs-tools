"""Resume the local half of an already published environment under the sync writer lock."""
import json
from pathlib import Path

from crs_tools.cache import repository_cache
from crs_tools.changes import preparation_journal as journal
from crs_tools.workspace import environment, revision_history


def _path(config):
    path = Path(config['initial_cache']) / 'local-publication.json'
    if path.resolve() != path:
        raise ValueError('Unsafe local publication marker')
    return path


def _binding(config, pin):
    link = pin['git_xml']
    generation = pin['cache_generation']
    checksum = repository_cache.Cache(Path(config['initial_cache'])).index_checksum(generation)
    if not checksum or link['environment'] != config['environment'] or Path(link['directory']) != config['git_directory']:
        raise ValueError('Missing or foreign local publication basis')
    return dict(environment=config['environment'], git=str(config['git_directory']),
                sources=str(config['source_directory']), components=config['components'],
                baseline=pin['baseline_id'], coverage=pin.get('kind', 'complete'),
                tree=link['tree'], index=link['index_sha256'], generation=generation, checksum=checksum)


def record(config, pin, previous, commit, mode):
    """Write before ref CAS. An unmatched target is never a successful publication."""
    state = dict(schema=1, previous=previous, commit=commit, mode=mode, binding=_binding(config, pin),
                 checkpoints=config.get('checkpoint_claims', {}))
    journal.atomic(_path(config), dict(state=state, sha256=journal.digest(journal.encoded(state))))


def _read(config):
    path = _path(config)
    if not path.exists():
        return None
    data = json.loads(path.read_bytes())
    state = data['state']
    if (state['schema'] != 1 or state['mode'] not in revision_history.MODES
            or journal.digest(journal.encoded(state)) != data['sha256']):
        raise ValueError('Invalid local publication checkpoint')
    return state


def recover(config, params, main, error_type):
    state = _read(config)
    if not state:
        return None
    from crs_tools.workspace import repository_baseline
    git, head, rows = environment.local_snapshot(config)
    if head != state['commit']:
        if head == state['previous']:
            return None
        raise error_type('workspace_conflict', 'Snapshot branch moved during local recovery')
    if params.get('expected_commit', head) != head:
        raise error_type('workspace_conflict', 'Snapshot branch differs from expected_commit')
    if revision_history.mode(config, params) not in revision_history.MODES:
        raise error_type('invalid_request', 'Invalid commit_mode')
    cache = repository_cache.Cache(Path(config['initial_cache']))
    pin = repository_baseline.header(cache.directory)
    cf = rows['src/cf']
    if (state['binding'] != _binding(config, pin) or rows.keys() != config['components'].keys()
            or cf['coverage'] != state['binding']['coverage'] or cf['tree'] != state['binding']['tree']
            or cf['index_sha256'] != state['binding']['index']
            or config.get('complete_requested') and cf['coverage'] != 'complete'):
        raise error_type('workspace_conflict', 'Local publication basis changed')
    components = []
    for path, prior in sorted(rows.items()):
        row = {k:prior[k] for k in ('path','kind','repository_id','repository_version','number','coverage','files')}
        row.update(profile=config['components'][path], previous_number=row['number'], action='reuse')
        if environment.component_action(row, prior, config['document']['repositories'][row['profile']]) != 'reuse':
            raise error_type('workspace_conflict', 'Local component binding changed')
        components.append(row)
    baseline = repository_baseline.reuse_current(
        cache, None, repository_version=cf['repository_version'], repository_id=cf['repository_id'],
        platform=cf['platform'], allow_partial=cf['coverage'] == 'partial', shared=main.get('shared_native_directory'))
    if not baseline or _binding(config, baseline) != state['binding'] or git.head() != head:
        raise error_type('workspace_conflict', 'Cannot verify published local generation')
    config['checkpoint_claims'] = state.get('checkpoints', {})
    result = dict(environment=config['environment'], branch=git.source_branch, commit=head, previous_commit=head,
                  ready=True, dry_run=False, changed=False, components=components, counts=dict(reuse=len(rows)),
                  local_recovery=True, server=dict(status='not_checked', checked=False, checked_at=None),
                  commit_mode=state['mode'],
                  commits=[], resumed_components=[])
    return (result, repository_baseline.workspace_result(
        cache, baseline, main, main.get('shared_native_directory'), main.get('ibcmd')), state['binding']['checksum'])


def finish(config, commit):
    state = _read(config)
    if state:
        if state['commit'] != commit:
            raise ValueError('Local publication checkpoint changed')
        _path(config).unlink()
