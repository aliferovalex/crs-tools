"""Validate the XML-invisible root record separately for CF and packet views."""
from crs_tools.changes import compiled_image
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import native_configuration_reader as configuration
from crs_tools.repository import cf_versions, repository_metadata


def require_owner(body, root, platform, key):
    docs = native.Parser(body.decode('utf-8-sig')).documents()
    groups = configuration.contained_objects(docs,root,platform)
    if groups[configuration.ROOT_FEATURE_CLASS]+'.d' != key:
        raise ValueError('Configuration .d owner changed')


def _keys(names):
    return {k for k in names if k.endswith('.d')}


def coverage(image, root, platform, *, externals=None):
    """Prove the pair in this image only. XML compilation may legitimately omit it."""
    keys = _keys(image)
    if externals is not None and keys != _keys(externals):
        raise ValueError('Missing or unexpected source Configuration .d')
    if not keys and b'.d"' not in image['versions']:
        return None
    versions = cf_versions.versions(image['versions'])
    if len(keys) > 1 or keys != _keys(versions):
        raise ValueError('Ambiguous or incomplete Configuration .d pair')
    if not keys:
        return None
    key, = keys
    cf_records.require_root(image['root'],root)
    require_owner(image[root],root,platform,key)
    if externals is not None and versions[key] != repository_metadata.compiler_uuid(externals[key]):
        raise ValueError('Source Configuration .d version mismatch')
    raw = image[key]
    native.require_root_companion(raw)
    return dict(root_id=root,key=key,sha256=cf_versions.digest(raw))


def packet_view(before, compiled, root, platform):
    """Project only XML-addressable changes onto the source. Never write this view to target.cf."""
    keys = _keys(before)
    generated = _keys(compiled)
    if not keys and not generated:
        return compiled
    if not keys:
        return compiled_image.install_versioned_streams(compiled,{}, {},removed=generated)
    key, = keys
    require_owner(compiled[root],root,platform,key)
    version = cf_versions.versions(before['versions'])[key]
    return compiled_image.install_versioned_streams(compiled,{key:before[key]},{key:version})
