"""Compiled object contents before the final repository graph is assembled."""
import base64
import copy
import hashlib
from typing import NamedTuple

import native_metadata as s
import native_streams


class ObjectContent(NamedTuple):
    docs: list
    body: bytes
    streams: list
    externals: list


class BoundChanges(NamedTuple):
    contents: dict
    after: dict
    source_files: dict
    target_files: dict
    review: dict


def stream_proof(externals,image):
    """Use content hashes for writes and native versions for retained streams."""
    return [dict(name=row['name'],sha256=hashlib.sha256(image[row['name']]).hexdigest()) if row['action']==1
        else dict(name=row['name'],version=row['version']) for row in externals]


def body_change(docs,saved,raw,oid):
    """Replace a verified definition while retaining every external stream."""
    import packet_builder
    refs={s.val(value) for value in docs[0][11][1::2]}
    externals=packet_builder.preserve_external_versions(docs,oid,native_streams.select(docs[0],refs))
    docs[0][15:17]=copy.deepcopy(saved[0][15:17]);docs[1]=copy.deepcopy(saved[1])
    return ObjectContent(docs,raw,[],externals)


def compiled_stream_changes(docs,saved,body,oid,before,after,names):
    """Reconcile already compiled streams; retain versions of untouched data."""
    import serialization_context
    previous=serialization_context.external_versions(docs[0][11])
    all_names=set(names)|set(previous)
    if all_names!=native_streams.select(docs[0],all_names)|native_streams.select(saved[0],all_names):
        raise ValueError('Invalid compiled stream ownership')
    for name in sorted(set(previous)|names):
        old=before.get(name);new=after.get(name)
        if old is not None and name not in previous:raise ValueError('Source CF stream is absent from repository metadata')
        if name in previous and old is None:raise ValueError('Missing source compiled stream')
        if old!=new and name not in names:raise ValueError('Unrequested compiled stream change')
    updates={name:after.get(name) for name in names if before.get(name)!=after.get(name)}
    return compiled_stream_updates(docs,saved,body,oid,updates)


def compiled_stream_updates(docs,saved,body,oid,updates):
    """Apply verified stream deltas; absent keys preserve server versions.

    Callers prove the source payload and ownership of each actual delta. None
    explicitly deletes a stream; an omitted payload never implies deletion.
    """
    import packet_builder
    import serialization_context
    import uuid
    previous=serialization_context.external_versions(docs[0][11])
    all_names=set(updates)|set(previous)
    owned=native_streams.select(docs[0],all_names)|native_streams.select(saved[0],all_names)
    if all_names!=owned:raise ValueError('Invalid compiled stream ownership')
    native_streams.validate_writes(docs[0],updates,body=body)
    refs=[];cache=[];streams=[];externals=[]
    for name in sorted(all_names):
        if name in updates and updates[name] is None:
            if name not in previous:raise ValueError('Cannot delete an absent compiled stream')
            continue
        if name not in updates:version=uuid.UUID(previous[name]).bytes_le+bytes(4);action=0
        else:
            if not isinstance(updates[name],bytes):raise ValueError('Expected compiled stream bytes')
            version=packet_builder.external_version();action=1;streams.append((name,s.compress(updates[name])))
            cache.append([s.atom(name,True),s.atom(base64.b64encode(version).decode()),s.atom(1)])
        refs.extend([s.atom(name,True),s.atom(base64.b64encode(version).decode())])
        externals.append(dict(name=name,version=version.hex(),action=action))
    docs[0][11]=[s.atom(len(externals))]+refs;docs[2]=[s.atom(len(cache))]+cache
    docs[0][15:17]=copy.deepcopy(saved[0][15:17]);docs[1]=copy.deepcopy(saved[1])
    return ObjectContent(docs,body,streams,externals)
