"""Shared reading of one snapshot and its matching updateInfo metadata.

Complete-version storage (which can contain duplicate physical records) remains
the responsibility of external_data, not this single-snapshot reader.
"""
import metadata_context
import re,uuid
from dataclasses import dataclass
from typing import Optional
import native_metadata as s


def decode(encoded,error):
    return s.decode_storage(encoded,error)


def has_storage(request):return 'storage' in request or 'storage_file' in request


def storage(request,error='Invalid version storage'):
    """File and base64 inputs have the same checked record interface."""
    from external_data import VersionIndex
    cached=request.get('_version_index')
    if isinstance(cached,VersionIndex):return cached
    if 'storage_file' in request:
        from native_storage_file import FileStorage
        cached=request.get('_storage_file_reader')
        if cached is None:
            cached=FileStorage(request['storage_file']);request['_storage_file_reader']=cached
        return cached
    return decode(request['storage'],error)


@dataclass
class SnapshotContext:
    saved: list
    docs: list
    data: bytes
    context: Optional[bytes] = None

    @property
    def metadata(self):return self.docs[0]


def external_versions(group):
    """Source stream versions form a map; server record order is not stable."""
    if (not isinstance(group,list) or not group or not isinstance(group[0],s.Atom)
            or not s.val(group[0]).isdecimal() or len(group)!=1+int(s.val(group[0]))*2):
        raise ValueError('Invalid external version map')
    result={}
    for index in range(1,len(group),2):
        name,version=group[index:index+2]
        if not isinstance(name,s.Atom) or not isinstance(version,s.Atom) or not s.val(name) or s.val(name) in result:
            raise ValueError('Invalid or duplicate external stream')
        result[s.val(name)]=str(uuid.UUID(s.val(version)))
    return result


def validate_metadata(saved,current,oid,error='Snapshot/context mismatch'):
    """Compare source metadata without exposing object contents in diagnostics."""
    if (len(saved)!=17 or len(current)!=17
            or s.val(saved[0])!='5' or s.val(current[0])!='5'):
        raise ValueError(error+': object='+oid+'; invalid metadata shape')
    fields=[str(index) for index in range(11) if s.render(saved[index])!=s.render(current[index])]
    try:
        if external_versions(saved[11])!=external_versions(current[11]):fields.append('11')
    except ValueError:
        raise ValueError(error+': object='+oid+'; invalid external version map') from None
    if fields:raise ValueError(error+': object='+oid+'; fields='+','.join(fields))


def read(request,oid,size_error='Oversized snapshot input',mismatch_error='Snapshot/context mismatch',snapshot_key='snapshot',*,context_objects=None):
    snapshot=decode(request[snapshot_key],size_error)
    s.validate_storage(snapshot)
    context=None
    if context_objects is None:
        context=metadata_context.context_bytes(request['context'],size_error)
        s.validate_storage(context)
        docs=metadata_context.context_metadata(context,oid)
    else:
        docs=context_objects.get(oid.lower())
        if docs is None:raise ValueError('Object missing or duplicated in updateInfo context')
    raw,pos=s.read_record(snapshot,12);body,pos=s.read_record(snapshot,pos)
    saved=s.Parser(raw.decode('utf-8-sig')).documents()
    if len(saved)!=3 or len(docs)!=3:raise ValueError(mismatch_error+': object='+oid+'; invalid document count')
    validate_metadata(saved[0],docs[0],oid,mismatch_error)
    return SnapshotContext(saved,docs,body,context)


def original_version(value,metadata,error='Source version mismatch'):
    if not isinstance(value,str):raise ValueError(error)
    value=value.lower()
    if not re.fullmatch('[0-9a-f]{40}',value) or uuid.UUID(s.val(metadata[7])).bytes_le.hex()!=value[:32]:raise ValueError(error)
    return value


def bind_cached_version(request, objects):
    """Index the locally synthesized version file for complete preparation."""
    from external_data import VersionIndex

    if (request['cached_version_source'] is not True or not request.get('storage_file')
            or {'storage', 'snapshots', 'originals'} & request.keys()):
        raise ValueError('Cached version source requires only a version file')
    index = VersionIndex(storage(request))
    if index.entries.keys() != objects.keys():
        raise ValueError('Cached version object inventory differs from context')
    request['_version_index'] = index


def cached_version_frames(request, objects, selected=None):
    """Check cached snapshots against their complete source context."""
    from external_data import iter_native

    for oid, saved, data, _ in iter_native(request['_version_index'], selected, stream_filter=lambda *_: False):
        docs = objects[oid]
        if len(saved) != len(docs) or any(s.render(left) != s.render(right) for left, right in zip(saved, docs)):
            validate_metadata(saved[0], docs[0], oid, 'Cached version/context mismatch')
            raise ValueError('Cached version/context mismatch: object='+oid+'; documents differ')
        yield oid, SnapshotContext(saved, docs, data)


def complete_frame(request, oid, objects):
    if request.get('cached_version_source'):
        return next(cached_version_frames(request, objects, {oid}))[1]
    return read(dict(request, snapshot=request['snapshots'][oid]), oid, context_objects=objects)


def complete_original(request, oid, metadata):
    if request.get('cached_version_source'):
        from packet_builder import descriptor_version
        return descriptor_version(metadata, 7)
    return bytes.fromhex(original_version(request['originals'][oid], metadata))
