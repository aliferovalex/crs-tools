"""Read and verify a frozen baseline without importing publication or compilation."""

from pathlib import Path

from crs_tools.cache import repository_cache
from crs_tools.cache.baseline_state import header
from crs_tools.exports import configuration_export as export


def editable_directory(basis):
    if basis.get('workspace_layout') == 'git':
        raise ValueError('This Git baseline has no editable directory. Use workspace.create and workspace.prepare')
    return Path(basis['working_directory'])


def _file_rows(files):
    """Include verified replacements such as restored standalone settings."""
    rows = {}
    for name in files:
        size, digest = files.identity(name)
        rows[name] = dict(bytes=size, sha256=digest)
    return rows


def complete_inventory(folder, manifest):
    """Use the same full-export fingerprint for frozen files and pinned Git trees."""
    if 'git_xml' in manifest:
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace import environment_snapshot as snapshot
        rows = git_baseline.Source(manifest).inventory()
        if len(rows) != manifest['file_count'] or snapshot.index_hash(rows) != manifest['git_xml']['index_sha256']:
            raise ValueError('Unexpected complete Git inventory')
        files = export.ExportFiles(None, {k:(v['bytes'],v['sha256']) for k,v in rows.items()})
    else:
        files = export.index_files(folder/'xml', file_backed=True)
    if export.fingerprint(files) != manifest['xml_fingerprint']:
        raise ValueError('Frozen baseline XML was modified')
    return rows if 'git_xml' in manifest else _file_rows(files)


def verify_xml(folder, manifest, *, verify_all_files=False, keyed=()):
    if manifest.get('kind')=='partial':
        from crs_tools.exports import partial_baseline
        return partial_baseline.verify(folder,manifest,all_files=verify_all_files,keyed=keyed)
    else:
        complete_inventory(folder, manifest)


def read(directory,*,verify_all_files=False):
    return read_with_coverage(directory,verify_all_files=verify_all_files)[0]


def locate(directory,manifest):
    """Resolve the authenticated header for dispatch, without trusting any payload."""
    cache=repository_cache.Cache(directory)
    folder=cache.directory/'baselines'/manifest['baseline_id']
    generation=manifest['cache_generation']
    if not isinstance(generation,str) or len(generation)!=32 or any(c not in '0123456789abcdef' for c in generation):raise ValueError('Invalid baseline CF generation')
    cf=cache.directory/'generations'/generation/'base.cf'
    return dict(manifest,baseline_directory=str(folder/'xml'),base_cf=str(cf),manifest_file=str(folder/'manifest.json'))


def read_with_coverage(directory,*,verify_all_files=False,keyed=()):
    """Keep the coverage checked against this exact manifest for the current operation."""
    manifest=locate(directory,header(directory))
    folder=Path(manifest['manifest_file']).parent
    coverage=verify_xml(folder, manifest, verify_all_files=verify_all_files,keyed=keyed)
    if repository_cache.cf_digest(Path(manifest['base_cf']))!=manifest['cf_sha256']:raise ValueError('Frozen baseline CF was modified')
    return manifest,coverage
