"""Verify that a local CFE is derived from one complete repository archive."""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
from pathlib import Path

from crs_tools.changes import extension_image
from crs_tools.repository import external_data
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.metadata import native_streams
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits


@dataclass(frozen=True)
class RepositoryBase:
    path: Path
    sha256: str
    root_id: str
    records: dict
    stamp: tuple
    index: external_data.VersionIndex
    owners: dict
    image: extension_image.Image

    def documents(self):
        return {oid:repository_metadata.documents(self.index.payloads[meta],oid)
                for oid,meta,_,_ in self.index.select(None)}

    def report(self, changes):
        if limits.file_digest(self.path)!=self.sha256 or extension_image.stamp(self.path.stat())!=self.stamp:
            raise ValueError('Extension repository archive changed during preparation')
        selected=changes['changed']+changes['removed']
        return dict(archive_sha256=self.sha256,root_id=self.root_id,
                    affected_records={key:self.records[key] for key in selected})


def bind(image, archive, *, source=None):
    """Prove full native content equality and retain the owners' wire versions."""
    path=Path(archive).resolve()
    before=extension_image.stamp(path.stat())
    digest=limits.file_digest(path)
    index=external_data.version_index(FileStorage(path))
    records={}
    roots=[]
    owners={}

    with ExitStack() as resources:
        local = None

        def check(key, payload, data):
            nonlocal local
            expected = image.records.get(key)
            matches = expected == hashlib.sha256(payload).hexdigest()
            if not matches and expected is not None and source is not None:
                # Designer can compress the same native member differently on CFE export.
                if local is None:
                    local = resources.enter_context(extension_image.open_records(source, image))
                matches = local[key] == native.inflate(payload)
            if key in records or not matches:
                raise ValueError('CFE source record differs from repository archive: '+key)
            records[key]=data

        for oid,docs,body,_ in external_data.iter_native(index,stream_filter=lambda *_:False):
            metadata=docs[0]
            if repository_metadata.revision(metadata)!='6':
                raise ValueError('Extension repository archive requires metadata revision 6')
            if native.val(metadata[3])==native.ZERO:
                if native.val(metadata[2])!=metadata_identifiers.class_id('Configuration'):
                    raise ValueError('Invalid extension repository archive root class')
                roots.append(oid)
            owned=native_streams.identities(metadata)
            if owners.keys() & owned:
                raise ValueError('Ambiguous extension repository stream owner identity')
            owners.update(dict.fromkeys(owned,oid))
            versions=repository_metadata.stream_versions(metadata)
            if native_streams.select(metadata,versions)!=versions.keys():
                raise ValueError('Invalid extension repository stream ownership')
            owner=dict(object_id=oid,class_id=native.val(metadata[2]),parent_id=native.val(metadata[3]),
                       owner_id=native.val(metadata[4]),original=repository_metadata.version_bytes(metadata,7).hex(),
                       local=repository_metadata.version_bytes(metadata,8).hex(),
                       version_number=int(native.val(metadata[5])),self_version_number=int(native.val(metadata[6])))
            check(oid,body,owner)
            for key,payload in index.stream_records(oid):
                check(key,payload,dict(owner,stream_version=versions[key]))

    if roots!=[image.manifest.root_id] or records.keys()!=image.records.keys():
        raise ValueError('CFE source inventory differs from repository archive')
    if extension_image.stamp(path.stat())!=before:
        raise ValueError('Extension repository archive changed during validation')
    return RepositoryBase(path,digest,roots[0],records,before,index,owners,image)
