"""Publish verified baseline candidates and bind the active snapshot to Git."""

import json

from crs_tools.cache import repository_cache
from crs_tools.cache.baseline_state import activate, git_pointer, manifest_for


def store(cache,folder,manifest):
    """Freeze a candidate manifest without making it the active baseline."""
    raw=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    (folder/'manifest.json').write_bytes(raw)
    return dict(manifest,baseline_directory=str(folder/'xml'),base_cf=str(cache.directory/'generations'/manifest['cache_generation']/'base.cf'),manifest_file=str(folder/'manifest.json'))


def publish_initial_git(cache, folder, manifest, settings, xml, files, *, types=None, inventory=None):
    from crs_tools.workspace import git_baseline
    identity = manifest['baseline_id']
    manifest['git_xml'] = git_baseline.initial(settings, identity, xml, files)
    try:
        if types is not None:
            from crs_tools.exports import complete_types
            manifest['cache_index_sha256'] = cache.index_checksum(manifest['cache_generation'])
            complete_types.save(folder, manifest, types, inventory=inventory)
        return publish(cache, folder, manifest)
    except Exception:
        git_baseline.discard(identity, manifest['git_xml'])
        if types is not None and 'type_index_ref' in manifest:
            from crs_tools.storage import workspace_index
            workspace_index.release_xml(cache.directory, identity)
        raise


def upgrade_inventory(cache, folder, manifest, state):
    """Preserve existing type-only snapshots until the new pointer is durable."""
    from uuid import uuid4
    from crs_tools.workspace import baseline_reader, git_baseline
    from crs_tools.exports import complete_types
    from crs_tools.storage import workspace_index
    data = baseline_reader.complete_index(folder, manifest, state)
    checksum = cache.index_checksum(state['generation'])
    if manifest.get('cache_index_sha256', checksum) != checksum:
        raise ValueError('Frozen native index checksum mismatch')
    candidate = dict(manifest, cache_index_sha256=checksum)
    previous = manifest['git_xml']
    staged = None
    if 'type_index_ref' in manifest:
        candidate['baseline_id'] = uuid4().hex
        folder = folder.parent/candidate['baseline_id']
        if previous['commit'] is None:
            source = git_baseline.Source(manifest)
            staged = git_baseline.stage(source, manifest, data['files'], {}, data['files'],
                                        folder.name, manifest['repository_version'])
            candidate['git_xml'] = staged
    try:
        complete_types.save(folder, candidate, data.pop('type_owners'), inventory=data)
        pointer = json.loads((cache.directory/'baseline.json').read_bytes())
        if manifest_for(cache, pointer) != manifest:
            raise ValueError('Active baseline changed during inventory upgrade')
        pointer.pop('git_xml', None)
        pointer.update(git_pointer(candidate))
        activate(cache, pointer)
    except Exception:
        if staged:
            git_baseline.discard(folder.name, staged)
        if candidate.get('type_index_ref') != manifest.get('type_index_ref'):
            workspace_index.release_xml(cache.directory, folder.name)
        raise
    if staged:
        git_baseline.discard(manifest['baseline_id'], previous)
    return candidate


def pin_git(cache, manifest, git, environment, commit, row):
    """Only switch the pointer after a successful managed source refresh."""
    from crs_tools.workspace import git_baseline
    if manifest.get('workspace_layout') != 'git' or (manifest.get('kind') != 'partial' and 'git_xml' not in manifest):
        return
    previous = manifest.get('git_xml')
    link = dict(directory=str(git.directory), environment=environment, commit=commit,
                tree=row['tree'], index_sha256=row['index_sha256'])
    if previous and any(previous[k] != link[k] for k in link if k != 'commit'):
        raise ValueError('Published Git tree differs from staged XML')
    local = repository_cache.Cache(cache)
    with local.locked():
        pointer = json.loads((cache / 'baseline.json').read_bytes())
        if previous == link and 'manifest' in pointer:
            return
        if manifest_for(local, pointer) != manifest or git.head() != commit:
            raise ValueError('Git or XML changed before binding')
        git_baseline.Source(dict(manifest, git_xml=link))
        if manifest.get('kind') == 'partial' and 'coverage_ref' not in manifest:
            folder = cache/'baselines'/manifest['baseline_id']
            raw = (folder/'coverage.json').read_bytes()
            if repository_cache.digest(raw) != manifest['coverage_sha256']:
                raise ValueError('Partial coverage map was modified')
            if len(raw) < 1024 and json.loads(raw).get('format'):
                frozen = dict(manifest, git_xml=link, coverage_ref=raw.decode())
                frozen.pop('coverage_file', None)
                pointer.update(git_pointer(frozen))
            elif previous == link:
                return
        pointer['git_xml'] = link
        activate(local, pointer)
    if previous and previous.get('commit') is None:
        git_baseline.discard(manifest['baseline_id'], previous)


def publish(cache,folder,manifest):
    if 'git_xml' in manifest and ('coverage_ref' in manifest or manifest.get('kind') != 'partial'):
        pointer = git_pointer(manifest)
        result = dict(manifest)
    else:
        result=store(cache,folder,manifest)
        raw=(folder/'manifest.json').read_bytes()
        pointer = dict(baseline_id=manifest['baseline_id'],manifest_sha256=repository_cache.digest(raw))
    if cache.auto_remove_previous_cf and (cache.directory/'baseline.json').is_file():
        from crs_tools.cache import cf_retention
        cf_retention.schedule(cache, pointer, manifest)
    if cache.track_xml and manifest.get('xml_retention') is not None:
        from crs_tools.workspace import xml_retention
        xml_retention.schedule(cache, pointer, manifest)
    activate(cache, pointer)
    return result


class WorkspaceBindingError(ValueError):
    """A requested change of workspace would orphan an existing working copy."""
