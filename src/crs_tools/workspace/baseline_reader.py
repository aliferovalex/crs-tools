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


def complete_inventory(folder, manifest, *, observe=None, audit=False, coverage=None):
    """Use a pinned inventory for normal reads. Explicit audits reread all Git blobs."""
    if 'git_xml' in manifest:
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.exports import complete_types, xml_inventory
        source = git_baseline.Source(manifest)
        if coverage is None and folder is not None and 'inventory_schema' in manifest:
            coverage = complete_types.read(folder, manifest, keyed=('objects','entries'))
        if coverage is not None:
            rows = xml_inventory.identities(coverage['files'])
            if audit:
                with git_baseline.inventory_scope():
                    if rows != source.inventory():
                        raise ValueError('Frozen complete baseline XML was modified')
        else:
            rows = source.inventory(observe=observe) if observe else source.inventory()
        if len(rows) != manifest['file_count'] or snapshot.index_hash(rows) != manifest['git_xml']['index_sha256']:
            raise ValueError('Unexpected complete Git inventory')
        files = export.ExportFiles(None, {k:(v['bytes'],v['sha256']) for k,v in rows.items()})
    else:
        files = export.index_files(folder/'xml', file_backed=True)
    if export.fingerprint(files) != manifest['xml_fingerprint']:
        raise ValueError('Frozen baseline XML was modified')
    return rows if 'git_xml' in manifest else _file_rows(files)


def complete_index(folder, manifest, state):
    """Migrate older Git snapshots while verifying the original fingerprint."""
    from crs_tools.exports import complete_types, partial_baseline, partial_vendor_support
    from crs_tools.workspace import git_baseline
    data = complete_types.read(folder, manifest)
    if data is not None and 'files' in data:
        complete_inventory(folder, manifest, coverage=data)
        return data
    parsed = complete_types.Declarations(state['objects'])
    files = complete_inventory(folder, manifest, observe=(complete_types.declaration, parsed.collect))
    owners = partial_baseline.replace_types({}, state['objects'], parsed.types)
    if data is not None and owners != data['type_owners']:
        raise ValueError('Type owners differ from the frozen baseline')
    vendor = partial_vendor_support.frozen_bindings(git_baseline.Source(manifest), files)
    return dict(parsed.finish(state, files, vendor), type_owners=owners)


def lookup(folder, manifest, *, verify_complete=()):
    """Addressed access to the same three sections for both Git coverage modes."""
    from crs_tools.exports import complete_types, partial_baseline
    if manifest.get('kind') == 'partial':
        return partial_baseline.lookup(folder, manifest)
    if 'inventory_schema' not in manifest:
        raise ValueError('Complete baseline requires inventory migration')
    from crs_tools.workspace import git_baseline
    source = git_baseline.Source(manifest)
    data = complete_types.read(folder, manifest, keyed=('objects','entries','files'))
    if verify_complete:
        source.verify_files(data['files'], verify_complete)
    return data


def verify_xml(folder, manifest, *, verify_all_files=False, keyed=()):
    if manifest.get('kind')=='partial':
        from crs_tools.exports import partial_baseline
        return partial_baseline.verify(folder,manifest,all_files=verify_all_files,keyed=keyed)
    if 'type_index_ref' in manifest and 'inventory_schema' not in manifest:
        from crs_tools.exports import complete_types
        complete_types.load(folder, manifest)
    complete_inventory(folder, manifest, audit=verify_all_files)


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
