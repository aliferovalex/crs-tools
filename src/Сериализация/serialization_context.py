"""Shared reading of one snapshot and its matching updateInfo metadata.

Complete-version storage (which can contain duplicate physical records) remains
the responsibility of external_data, not this single-snapshot reader.
"""
import metadata_context
import repository_metadata
import uuid
from dataclasses import dataclass
from typing import Optional
import native_metadata as s


def decode(encoded,error):
    return s.decode_storage(encoded,error)


def has_storage(request):return any(key in request for key in ('storage','storage_file','_version_index'))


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
    return {name:str(uuid.UUID(s.val(version))) for name,version in repository_metadata.stream_values(group)}


def validate_metadata(saved,current,oid,error='Snapshot/context mismatch'):
    """Compare source metadata without exposing object contents in diagnostics."""
    try:
        saved_revision=repository_metadata.revision(saved)
        current_revision=repository_metadata.revision(current)
    except ValueError:
        raise ValueError(error+': object='+oid+'; invalid metadata shape') from None
    if saved_revision!=current_revision:
        raise ValueError(error+': object='+oid+'; metadata revisions differ')
    fields=[str(index) for index in range(11) if s.render(saved[index])!=s.render(current[index])]
    try:
        if repository_metadata.stream_versions(saved)!=repository_metadata.stream_versions(current):
            fields.append('11')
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
    if not repository_metadata.matches_version(metadata,7,value):raise ValueError(error)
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


def _check_cf_record(image, name, packed, kind):
    if image.get(name) != s.inflate(packed):
        raise ValueError(f'Stale or foreign ibcmd {kind}: {name}')


def _check_cf_streams(image, index, oid):
    for name, packed in index.stream_records(oid):
        _check_cf_record(image, name, packed, 'base CF stream')


def bind_cf_records(request, image, snapshot_ids, objects, changes):
    """Verify the complete source before compiling and retain only descriptor paths."""
    from external_data import iter_native, version_index

    if 'cached_version_source' in request:
        bind_cached_version(request, objects)
        for oid, frame in cached_version_frames(request, objects):
            _check_cf_record(image, oid, frame.data, 'base CF object')
            _check_cf_streams(image, request['_version_index'], oid)
        return {}

    descriptors = {}
    stream_owners = set()
    for oid in snapshot_ids:
        frame = complete_frame(request, oid, objects)
        complete_original(request, oid, frame.metadata)
        _check_cf_record(image, oid, frame.data, 'base CF object')
        descriptors[oid] = s.val(frame.saved[0][15])
        if s.val(frame.metadata[11][0]) != '0':
            stream_owners.add(oid)

    # A form can depend on an unchanged owner absent from the XML change list.
    forms = [row for row in changes if row['kind'].endswith('Form')]
    if forms or stream_owners:
        owners = {row['_record']['parent_id'] if row.get('_new') else s.val(objects[row['object_id']][0][3])
                  for row in forms} & objects.keys()
        index = version_index(storage(request, 'Oversized version storage'))
        request['_version_index'] = index
        for oid, docs, body, _ in iter_native(index, stream_owners | owners, stream_filter=lambda *_: False):
            validate_metadata(docs[0], objects[oid][0], oid, 'Version storage/context mismatch')
            if oid in owners:
                _check_cf_record(image, oid, body, 'form owner CF')
            if oid in stream_owners:
                _check_cf_streams(image, index, oid)
    return descriptors
