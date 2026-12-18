"""Shared native commit assembly; XML converters supply object bodies.

Record order, graph order and external actions are protocol data, not inferred
from a metadata class. Full repository-version reading has a separate validator.
"""
import base64
import copy
import hashlib
from pathlib import Path
import struct
import tempfile
import uuid
import re
import zlib
from dataclasses import dataclass
from itertools import chain
from crs_tools.formats import native_metadata as s
from crs_tools.formats import native_storage_file
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits


def content_version(raw, identifier=None):
    # Experimental client version, retained from the existing serializers.
    return (identifier or uuid.uuid4()).bytes_le + struct.pack('<I', zlib.crc32(raw))


def external_version():
    return uuid.uuid4().bytes_le + bytes(4)


def descriptor_version(metadata,slot,supplied=None):
    """Keep a complete witnessed version including its four CRC bytes."""
    value=repository_metadata.version_bytes(metadata,slot)
    if supplied is None:return value
    if (not isinstance(supplied,str) or not re.fullmatch('[0-9a-f]{40}',supplied)
            or not repository_metadata.matches_version(metadata,slot,supplied)):
        raise ValueError('Source descriptor version differs from snapshot')
    return bytes.fromhex(supplied)


def preserve_external_versions(docs,oid,owned=()):
    """Keep server streams by version; no payload is supplied for action zero."""
    refs=docs[0][11];count=int(s.val(refs[0]));cache=docs[2]
    if count<0 or len(refs)!=1+count*2 or len({s.val(n) for n in refs[1::2]})!=count:
        raise ValueError('Unsupported external object map')
    if any(not s.val(n).startswith(oid+'.') and s.val(n) not in owned for n in refs[1::2]):
        raise ValueError('Unsupported external object map')
    if s.render(cache)!='{0}' and (len(cache)!=count+1 or s.val(cache[0])!=str(count)
            or any(len(row)!=3 or s.val(row[0])!=s.val(refs[1+i*2]) or s.val(row[1])!=s.val(refs[2+i*2]) or s.val(row[2])!='1' for i,row in enumerate(cache[1:]))):
        raise ValueError('Unsupported external context')
    result=[];revision=repository_metadata.revision(docs[0])
    for index in range(count):
        slot=2+index*2;version=repository_metadata.version_token(revision,refs[slot])
        refs[slot]=s.atom(base64.b64encode(version).decode())
        result.append(dict(name=s.val(refs[slot-1]),version=version.hex(),action=0))
    docs[2]=[s.atom(0)]
    return result


def commit_metadata(metadata, original, local):
    a=s.atom
    metadata[0],metadata[5],metadata[6]=a(6),a(4294967295),a(0)
    metadata[7],metadata[8]=a(base64.b64encode(original).decode()),a(base64.b64encode(local).decode())


def retained_header(source):
    """Convert only the fields needed by a retained packet descriptor."""
    original=repository_metadata.version_bytes(source,7)
    local=repository_metadata.version_bytes(source,8)
    header=list(source)
    commit_metadata(header,original,local)
    return header,original,local


def descriptor(metadata):
    m=metadata
    versions = m[7:9]
    if s.val(m[0]) == '5':
        # Snapshot headers hold UUID text, but commit graph descriptors require 20-byte versions.
        versions = [s.atom(base64.b64encode(descriptor_version(m, slot)).decode('ascii'))
                    for slot in (7, 8)]
    return [m[1],m[2],m[3],m[9],m[10],m[5],m[6],m[3],m[4],*versions,s.atom(0)]


def description(metadata, original, local):
    m=metadata
    return dict(id=s.val(m[1]),class_id=s.val(m[2]),name=s.val(m[9]),pos=int(s.val(m[10])),
                parent_id=s.val(m[3]),owner_id=s.val(m[4]),original=original.hex(),local=local.hex())


def describe_header(metadata):
    return description(metadata,repository_metadata.version_bytes(metadata,7),
                       repository_metadata.version_bytes(metadata,8))


def project_request(kept, written, *, deleted=(), omitted=(), order=None):
    """Project the request from verified headers and normalize kept graph descriptors in place."""
    descriptions={oid:describe_header(kept[oid][0]) for oid in written}
    deleted={row['id']:row for row in deleted}
    requested=[]
    for oid in chain(kept,deleted) if order is None else order:
        if oid in descriptions:
            row=descriptions[oid]
        elif oid in deleted:
            row=deleted[oid]
        else:
            docs=kept[oid]
            header,original,local=retained_header(docs[0])
            kept[oid]=[header,*docs[1:]]
            row=description(header,original,local)
        if oid not in omitted:
            requested.append(row)
    return list(descriptions.values()),requested


@dataclass
class ObjectRecord:
    object_id: str
    metadata: bytes
    body: bytes
    externals: tuple = ()  # Ordered (name, compressed payload) pairs.


def assemble(graph, objects, *, output=None):
    """Build one commit, preserving caller-supplied object and stream order."""
    if len(graph)!=15:raise ValueError('Invalid commit graph')
    a=s.atom;manifest=[a(0),a(0)]

    def records():
        seen=set()
        for obj in objects:
            oid=str(uuid.UUID(obj.object_id))
            if oid in seen:raise ValueError('Duplicate commit object')
            seen.add(oid)
            manifest.extend([a(oid),a(hashlib.sha1(obj.metadata).hexdigest(),True),a(hashlib.sha1(obj.body).hexdigest(),True),a(len(obj.externals))])
            yield obj.metadata
            yield obj.body
            names=set()
            for name,data in obj.externals:
                if name in names:raise ValueError('Duplicate external stream')
                names.add(name)
                manifest.extend([a(name,True),a(hashlib.sha1(data).hexdigest(),True)])
                yield data
        if not seen:raise ValueError('Empty commit object set')
        manifest[1]=a(len(seen))

    prefix=s.record(s.text_bytes([graph]))+bytes(4)
    if output is not None:
        return _assemble_file(Path(output),prefix,records(),lambda:s.text_bytes([manifest]))
    items=list(records())
    storage=s.storage(items,s.text_bytes([manifest]));s.validate_storage(storage)
    return s.SERIALIZER+s.compress(prefix+s.record(storage))


def _assemble_file(output, prefix, records, manifest):
    if output.exists():raise ValueError('Packet output already exists')
    budget=limits.get('packet_bytes',file_backed=True)
    with tempfile.TemporaryDirectory(prefix='crs-package-',dir=output.parent) as tmp:
        storage=Path(tmp)/'storage.bin';packet=Path(tmp)/'packet.bin'
        native_storage_file.write(storage,records,manifest,file_backed=True)
        space=limits.OutputSpace(output.parent,purpose='prepared commit packet')
        encoder=zlib.compressobj(wbits=-15)
        with packet.open('xb') as sink, storage.open('rb') as source:
            def write(chunk):
                if budget is not None and sink.tell()+len(chunk)>budget:
                    raise ValueError('Prepared packet exceeds packet_bytes')
                space.consume(len(chunk))
                sink.write(chunk)
            write(s.SERIALIZER)
            write(encoder.compress(prefix+struct.pack('<Q',storage.stat().st_size)))
            for chunk in iter(lambda:source.read(1024*1024),b''):
                write(encoder.compress(chunk))
            write(encoder.flush())
        native_storage_file.publish_new(packet,output)
    return output.resolve()


def preparation_payload(graph, records, output, *, enforce_limit=True):
    """Return the serializer fields and the binary source for a local receipt."""
    if output is not None:
        payload=assemble(graph,records,output=output)
        return dict(packet_file=str(payload),packet_sha256=payload_digest(payload)),payload
    payload=assemble(graph,list(records))
    if enforce_limit and len(payload)>limits.get('packet_bytes'):
        raise ValueError('Prepared packet exceeds packet_bytes')
    return dict(data=base64.b64encode(payload).decode('ascii')),payload


def payload_digest(payload):
    return limits.file_digest(payload) if isinstance(payload,Path) else hashlib.sha256(payload).hexdigest()


def child_map(pairs):
    pairs=list(pairs);result=[s.atom(len(pairs))]
    for oid,cls in pairs:result.extend([s.atom(oid),s.atom(cls)])
    return result


def graph_record_rows(oid, metadata):
    """Project the graph sections duplicated in an object's native header."""
    from crs_tools.repository.metadata_context import children

    return {
        1: metadata[13],
        2: s.graph_relations(oid, metadata[14])[1:],
        5: child_map(children(metadata)),
        7: metadata[11],
    }


def final_graph(objects,kept,changed,removed,new_ids=(),*,requested_only=()):
    """Build the final native graph from ordered, verified object records."""
    a=s.atom;order=list(kept);graph=[[a(0)] for _ in range(15)]
    graph[0]=[a(len(order))];graph[3]=[a(len(order))];graph[4]=[a(len(objects)+len(new_ids))]
    for oid in order:
        graph[0].extend([a(oid),descriptor(kept[oid][0])]);graph[3].extend([a(oid),kept[oid][0][3]])
    for oid in objects:graph[4].extend([a(oid),a(int(oid not in removed))])
    for oid in new_ids:graph[4].extend([a(oid),a(1)])
    graph[1]=[a(len(changed))];graph[2]=[a(len(changed))]
    for index in (5,7,8,9):graph[index]=[a(len(changed))]
    for oid in changed:
        rows=graph_record_rows(oid,kept[oid][0])
        graph[1].append([a(oid),*copy.deepcopy(rows[1])])
        graph[2].append([a(oid),*rows[2]])
        graph[5].extend([a(oid),rows[5]])
        graph[7].extend([a(oid),rows[7]])
        for index in (8,9):graph[index].extend([a(oid),a(1)])
    for index in (8,9):
        graph[index][0]=a(len(changed)+len(requested_only))
        for oid in requested_only:
            graph[index].extend([a(oid),a(1)])
    if new_ids:
        from crs_tools.repository.metadata_context import children

        graph[6]=[a(len(changed))]
        for oid in changed:
            descendants=[]
            seen=set()
            def collect(key):
                if key in seen:raise ValueError('Cyclic final creation tree')
                seen.add(key)
                descendants.append(key)
                for child,_ in children(kept[key][0]):collect(child)
            collect(oid);row=[a(len(descendants))]
            for key in descendants:row.extend([a(key),descriptor(kept[key][0])])
            graph[6].extend([a(oid),row])
    graph[10]=a(int(bool(removed)));graph[12]=a(0);graph[14]=[a(1),[a(0)]]
    if removed:graph[11]=[a(len(objects))]+[s.graph_relations(oid,d[0][14]) for oid,d in objects.items()]
    return graph
