"""Preserve a verified Configuration stream omitted by hierarchical XML."""
from dataclasses import dataclass
from typing import Optional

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


@dataclass(frozen=True)
class Companion:
    root: str
    platform: str
    key: str
    version: str
    raw: bytes
    related_sha: Optional[str]

    @property
    def coverage(self):
        return dict(root_id=self.root,key=self.key,sha256=cf_versions.digest(self.raw))

    def write(self, path, image, original, *, packed=None):
        """Keep the compiler's .10 representation when writing the verified image."""
        self.restore(image,verify_only=True)
        preserved = {}
        sibling = self.key[:-1]+'10'
        if self.related_sha is not None:
            preserved[sibling] = b''.join(original.members[sibling].data)
            if native.inflate(preserved[sibling])!=image[sibling]:
                raise ValueError('Different packed Configuration .10')
        if packed is not None:
            if native.inflate(packed)!=self.raw:
                raise ValueError('Different packed Configuration .d')
            preserved[self.key] = packed
        cf_records.write_cf(path,image,file_backed=True,packed_members=preserved)

    def restore(self, image, *, verify_only=False):
        """Install only a missing pair. Never reconcile contradictory evidence."""
        cf_records.require_root(image['root'],self.root)
        require_owner(image[self.root],self.root,self.platform,self.key)
        versions = cf_versions.versions(image['versions'])
        sibling = self.key[:-1]+'10'
        if ((sibling in versions) != (sibling in image) or
                (cf_versions.digest(image[sibling]) if sibling in image else None) != self.related_sha):
            raise ValueError('Cannot retain Configuration .d after a .10 change')
        records = _keys(image)
        if records != _keys(versions) or records - {self.key}:
            raise ValueError('Ambiguous or incomplete Configuration .d pair')
        if records:
            if versions[self.key] != self.version or image[self.key] != self.raw:
                raise ValueError('Conflicting Configuration .d bytes or version')
            return image
        if verify_only:
            raise ValueError('Missing expected Configuration .d')
        return compiled_image.install_versioned_streams(image,{self.key:self.raw},{self.key:self.version})


def bind(image, root, platform, externals, *, expected_sha=None):
    """Use only the already verified CF or snapshot reader and its owner metadata."""
    keys = _keys(externals)
    if not keys and not _keys(image):
        return None
    if len(keys)!=1 or keys!=_keys(image):
        raise ValueError('Missing or ambiguous source Configuration .d')
    key, = keys
    raw = image[key]
    native.require_root_companion(raw)
    if expected_sha is not None and cf_versions.digest(raw)!=expected_sha:
        raise ValueError('Source Configuration .d checksum mismatch')
    sibling = key[:-1]+'10'
    if (sibling in externals)!=(sibling in image):
        raise ValueError('Source Configuration .10 ownership mismatch')
    if sibling in externals and cf_versions.versions(image['versions']).get(sibling)!=repository_metadata.compiler_uuid(externals[sibling]):
        raise ValueError('Source Configuration .10 version mismatch')
    proof = Companion(root,platform,key,repository_metadata.compiler_uuid(externals[key]),raw,
                      cf_versions.digest(image[sibling]) if sibling in image else None)
    proof.restore(image,verify_only=True)
    return proof
