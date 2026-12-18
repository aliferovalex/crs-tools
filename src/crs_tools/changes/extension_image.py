"""Verify the native CFE manifest and fingerprint its packed records."""
import base64
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import uuid
import zlib
from typing import Optional

from crs_tools.formats import cf_container
from crs_tools.changes import compiled_image
from crs_tools.formats.cf_records import RecordUpdate, primary_container_offset, replace_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.runtime import resource_limits as limits


MANIFEST='configinfo'
PALETTE_FEATURE='2dd2d9e1-40c8-430b-a433-a81ec6856ab0'
ROOT_COLLECTION_FEATURES={'PaletteColor':PALETTE_FEATURE}
SUPPORTED_COMPILER_FEATURES=frozenset(ROOT_COLLECTION_FEATURES.values())


@dataclass(frozen=True)
class Manifest:
    root_id: str
    storage_format: int
    descriptor: Optional[bytes]
    entries: dict
    required_features: tuple = ()

    @property
    def identity(self):
        return self.root_id,self.storage_format,self.descriptor


@dataclass(frozen=True)
class Image:
    manifest: Manifest
    records: dict
    stamp: tuple
    collection_features: frozenset

    def target_features(self, target):
        cleared=self.collection_features-target.collection_features
        introduced=target.collection_features-self.collection_features
        retained=tuple(feature for feature in self.manifest.required_features if feature not in cleared)
        return retained+tuple(sorted(introduced-set(retained)))


def stamp(info):
    return info.st_size,info.st_mtime_ns,info.st_ino,info.st_dev


def scalar(value, *, quoted=False):
    if not isinstance(value,native.Atom) or value.quoted!=quoted:
        raise ValueError('Invalid CFE scalar')
    return native.val(value)


def unsigned(value):
    text=scalar(value)
    if len(text)>10 or not text.isascii() or not text.isdecimal():
        raise ValueError('Invalid CFE count or format number')
    return int(text)


def parse_manifest(raw):
    try:
        header,identity,mapping=native.Parser(raw.decode('utf-8-sig')).documents()
        if not isinstance(header,list) or len(header)!=2 or scalar(header[0])!='0':
            raise ValueError('Unsupported header')
        version=header[1]
        if not isinstance(version,list) or len(version)!=3 or scalar(version[1])!='0':
            raise ValueError('Unsupported storage header')
        revision=scalar(version[0])
        layout=version[2]
        if not isinstance(layout,list) or len(layout)!={'216':2,'217':3}.get(revision):
            raise ValueError('Unsupported storage format record')
        storage_format=unsigned(layout[0])
        count=unsigned(layout[1])
        features=()
        if revision=='217':
            rows=layout[2]
            if not isinstance(rows,list) or not count or len(rows)!=count:
                raise ValueError('Invalid required feature count')
            features=tuple(str(uuid.UUID(scalar(row))) for row in rows)
            if len(set(features))!=count or native.ZERO in features:
                raise ValueError('Duplicate or zero required feature')
        elif count:
            raise ValueError('Invalid required feature count')
        if not isinstance(identity,list) or len(identity) not in (2,3) or scalar(identity[0])!='2':
            raise ValueError('Unsupported identity record')
        root_id=str(uuid.UUID(scalar(identity[1])))
        if root_id==native.ZERO:
            raise ValueError('Zero configuration identity')
        descriptor=base64.b64decode(''.join(scalar(identity[2]).split()),validate=True) if len(identity)==3 else None
        if not isinstance(mapping,list) or not mapping or len(mapping)!=1+2*unsigned(mapping[0]):
            raise ValueError('Invalid manifest entry count')
        entries={}
        for name,value in zip(mapping[1::2],mapping[2::2]):
            key=scalar(name,quoted=True)
            if not key or any(ord(char)<32 or ord(char)==127 for char in key) or key in entries:
                raise ValueError('Invalid or duplicate manifest entry')
            digest=base64.b64decode(''.join(scalar(value).split()),validate=True)
            if len(digest)!=20:
                raise ValueError('Invalid packed SHA-1')
            entries[key]=digest
        if root_id not in entries or (compiled_image.SERVICE_RECORDS|{MANIFEST}) & entries.keys():
            raise ValueError('Invalid extension root or mixed CF service records')
        return Manifest(root_id,storage_format,descriptor,entries,features)
    except ValueError as error:
        raise ValueError('Invalid CFE configinfo: '+str(error)) from None


def decoded(item):
    if item.size>limits.get('record_bytes',native.MAX_BYTES):
        raise ValueError('Oversized CFE record')
    try:
        return native.inflate(b''.join(item.data))
    except zlib.error as error:
        raise ValueError('Invalid compressed CFE record: '+str(error)) from None


def validate_root(raw, identity):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(documents)!=1 or not isinstance(documents[0],list) or len(documents[0])<2:
        raise ValueError('Invalid native CFE root')
    root,body=documents[0][:2]
    if scalar(root)!='2' or not isinstance(body,list) or len(body)!=1 or scalar(body[0])!=identity:
        raise ValueError('Native CFE root differs from configinfo')
    return documents


def container_at(handle):
    try:
        offset=primary_container_offset(handle)
        container=cf_container.detect_format(handle,offset)
        container.read(handle,offset)
        return container
    except (BufferError,EOFError,OverflowError) as error:
        raise ValueError('Invalid CFE container: '+str(error)) from None


def read_manifest(path):
    with Path(path).open('rb') as handle:
        members=container_at(handle).files
        if MANIFEST not in members:
            raise ValueError('Incomplete or unsupported CFE container')
        return parse_manifest(decoded(members[MANIFEST]))


def collection_features(documents):
    collections=native_object_reader.stored_collections(documents,'Configuration')
    return frozenset(feature for kind,feature in ROOT_COLLECTION_FEATURES.items()
                     if collections.get(metadata_identifiers.class_id(kind)))


def read(path):
    path=Path(path)
    budget=limits.get('cf_bytes',file_backed=True)
    with path.open('rb') as handle:
        source=stamp(os.fstat(handle.fileno()))
        size=source[0]
        if not size or budget is not None and size>budget:
            raise ValueError('Missing or oversized CFE image')
        container=container_at(handle)
        members=container.files
        if not container.size or MANIFEST not in members:
            raise ValueError('Incomplete or unsupported CFE container')
        manifest=parse_manifest(decoded(members[MANIFEST]))
        if members.keys()!={MANIFEST}|manifest.entries.keys():
            raise ValueError('CFE records differ from configinfo')
        documents=validate_root(decoded(members[manifest.root_id]),manifest.root_id)
        features=collection_features(documents)
        records={}
        for key,expected in manifest.entries.items():
            sha1,sha256=hashlib.sha1(),hashlib.sha256()
            for chunk in members[key].data:
                sha1.update(chunk)
                sha256.update(chunk)
            if sha1.digest()!=expected:
                raise ValueError('CFE packed SHA-1 differs from configinfo: '+key)
            records[key]=sha256.hexdigest()
    if stamp(path.stat())!=source:
        raise ValueError('CFE changed during validation')
    return Image(manifest,records,source,features)


def write_required_features(source,output,features):
    """Rewrite only the compiler interoperability header of a verified CFE."""
    before=read(source)
    required=set(before.manifest.required_features)|set(features)
    if not required<=SUPPORTED_COMPILER_FEATURES:
        raise ValueError('Unsupported CFE required feature for compiler projection')
    with Path(source).open('rb') as handle:
        if stamp(os.fstat(handle.fileno()))!=before.stamp:
            raise ValueError('CFE changed before writing its required features')
        raw=decoded(container_at(handle).files[MANIFEST])
    storage_format=before.manifest.storage_format
    manifest=manifest_with_features(raw,storage_format,features)
    replace_records(source,output,{MANIFEST:manifest},file_backed=True,required={MANIFEST})
    after=read(output)
    if stamp(Path(source).stat())!=before.stamp:
        raise ValueError('CFE changed while writing its required features')
    if (after.manifest.identity!=before.manifest.identity or after.manifest.entries!=before.manifest.entries
            or after.manifest.required_features!=features or after.records!=before.records):
        raise ValueError('CFE projection changed native records')
    return after


def manifest_with_features(raw,storage_format,features):
    text=raw.decode('utf-8-sig')
    header=native.Parser(text).documents()[0]
    if features:
        layout=f'{{{storage_format},{len(features)},{{'+','.join(features)+'}}'
        replacement=f'{{0,{{217,0,{layout}}}}}'
    else:
        replacement=f'{{0,{{216,0,{{{storage_format},0}}}}}}'
    bom=b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    return bom+(text[:header.start]+replacement+text[header.end:]).encode('utf-8')


class VerifiedRecords(Mapping):
    """Decode only requested CFE records after verifying the packed bytes."""

    def __init__(self, members, checksums):
        self.members = members
        self.checksums = checksums

    def __iter__(self):
        return iter(self.checksums)

    def __len__(self):
        return len(self.checksums)

    def __contains__(self, name):
        return name in self.checksums

    def __getitem__(self, name):
        return native.inflate(self.packed(name))

    def packed(self, name):
        digest = self.checksums[name]
        member = self.members[name]
        if member.size > limits.get('record_bytes', native.MAX_BYTES):
            raise ValueError('Oversized CFE record')
        packed = b''.join(member.data)
        if hashlib.sha256(packed).hexdigest() != digest:
            raise ValueError('CFE record changed before packaging: '+name)
        return packed


@contextmanager
def open_records(path, image):
    with Path(path).open('rb') as handle:
        if stamp(os.fstat(handle.fileno()))!=image.stamp:
            raise ValueError('CFE changed before packaging')
        yield VerifiedRecords(container_at(handle).files, image.records)


def read_packed(path,image,names):
    with open_records(path,image) as records:
        for name in sorted(names):
            yield name,records.packed(name)


def root_storage_format(documents,root,platform,*,designer_export=False):
    from crs_tools.metadata import native_configuration_reader
    from crs_tools.metadata.native_configuration_reader import COMPATIBILITY_MODE, ROOT_SCALARS

    retained=native_configuration_reader.retained_properties(documents,root,include_extension=True)
    props=retained if retained is not None else native_configuration_reader.configuration_properties(documents,platform)
    slots,_=ROOT_SCALARS[COMPATIBILITY_MODE]
    formats={unsigned(props[slot]) for slot in slots if slot<len(props)}
    if len(formats)!=1:
        # A retained extension can have distinct base and extension modes.
        # Only a temporary Designer export can use the latter as a candidate:
        # its XML must independently confirm the extension mode.
        if designer_export and len(formats)==2 and retained is not None:
            return unsigned(props[43])
        raise ValueError('Addressed extension root compatibility fields disagree')
    storage_format,=formats
    return storage_format


def initial_manifest(root, storage_format, checksums, *, compiler_scope=False):
    # ibcmd load locates the digest block at the start of its own line.
    entries=','.join(native.render(native.atom(name,True))+','+base64.b64encode(digest).decode('ascii')
                     for name,digest in sorted(checksums.items()))
    identity = '{2,' + root + (',}' if compiler_scope else '}')
    return (f'{{0,{{216,0,{{{storage_format},0}}}}}},\r\n{identity},\r\n'
            f'{{{len(checksums)},{entries}}}').encode('utf-8-sig')


def write_compiler_scope(path, members, root, platform):
    """Write a temporary extension container around verified addressed bodies."""
    from crs_tools.formats.cf_records import write_container_image

    storage_format=root_storage_format(validate_root(members[root],root),root,platform)
    packed={name:native.compress(raw) for name,raw in members.items()}
    checksums={name:hashlib.sha1(raw).digest() for name,raw in packed.items()}
    manifest=initial_manifest(root,storage_format,checksums,compiler_scope=True)
    write_container_image(path,{**members,MANIFEST:manifest},{MANIFEST},packed_members=packed)


def install_records(source,image,target,updates,*,omitted=(),storage_format=None,new_owners=()):
    """Install verified records and refresh their CFE manifest entries."""
    replacements={key:updates[key] for key in updates.keys()&image.records.keys()}
    additions={key:updates[key] for key in updates.keys()-image.records.keys()}
    return restore_packed(source,image,source,image,set(),target,replacements=replacements,
                          omitted=omitted,additions=additions,storage_format=storage_format,new_owners=new_owners)


def restore_packed(source,before,candidate,after,names,output,*,replacements=None,root_body=None,storage_format=None,
                   omitted=(),additions=None,export_donor=None,new_owners=()):
    """Restore packed source records and apply verified record changes to a CFE."""
    replacements=replacements or {}
    additions=additions or {}
    selected=names|replacements.keys()
    omitted=set(omitted)
    inventory=delta(before,after,storage_format=storage_format)
    missing=names&set(inventory['removed'])
    if ((not (selected or omitted or additions) and root_body is None) or not names<=set(inventory['changed'])|missing
            or not replacements.keys()<=after.records.keys()
            or not omitted<=after.records.keys() or selected&omitted
            or after.manifest.root_id in (selected|omitted) or names&replacements.keys()):
        raise ValueError('CFE can only rewrite verified candidate records outside the root')
    introduced=additions.keys()|missing
    new_owners=set(new_owners)
    if ({key for key in introduced if '.' not in key}!=new_owners
            or any(owner not in additions or owner==native.ZERO or str(uuid.UUID(owner))!=owner for owner in new_owners)):
        raise ValueError('Added CFE declarations differ from the verified new owners')
    owners=after.records.keys()|new_owners
    if additions.keys()&(after.records.keys()|missing) or any(not key.partition('.')[2]
            or key.partition('.')[0] not in owners or key.partition('.')[0] in omitted for key in introduced-new_owners):
        raise ValueError('Added CFE stream requires a verified owner and an unused native key')
    if export_donor is not None:
        # A stock export can look up an auxiliary declaration outside the root's collections.
        identity,body=export_donor
        if (source!=candidate or before is not after or names or additions or omitted or root_body is not None
                or storage_format is not None or identity in after.records or str(uuid.UUID(identity))!=identity
                or identity==native.ZERO):
            raise ValueError('Invalid auxiliary CFE export declaration')
        additions={identity:body}
        introduced=additions.keys()
    if root_body is not None:
        root=after.manifest.root_id
        validate_root(root_body,root)
        with open_records(source,before) as original:
            kept=root_body==original[root]
        if kept:
            if root in inventory['changed']:
                names=names|{root}
        else:
            replacements={**replacements,root:root_body}
    payloads={name:native.compress(body) for name,body in {**replacements,**additions}.items()}
    checksums={name:before.manifest.entries[name] for name in names}
    checksums.update({name:hashlib.sha1(payload).digest() for name,payload in payloads.items()})
    with Path(candidate).open('rb') as handle:
        if stamp(os.fstat(handle.fileno()))!=after.stamp:
            raise ValueError('Candidate CFE changed before restoration')
        raw=decoded(container_at(handle).files[MANIFEST])
    manifest=updated_manifest(raw,checksums,omitted,added=introduced)
    with Path(source).open('rb') as handle:
        if stamp(os.fstat(handle.fileno()))!=before.stamp:
            raise ValueError('Source CFE changed before restoration')
        files=container_at(handle).files
        packed={name:RecordUpdate(files[name].size,before.records[name],
                                  lambda name=name:b''.join(files[name].data)) for name in names}
        packed.update({name:RecordUpdate(len(payload),hashlib.sha256(payload).hexdigest(),lambda payload=payload:payload)
                       for name,payload in payloads.items()})
        replace_records(candidate,output,{MANIFEST:manifest},removed=omitted,file_backed=True,
                        packed_updates=packed,required={MANIFEST})
    restored=read(output)
    expected={name:digest for name,digest in after.records.items() if name not in omitted}
    expected.update({name:update.sha256 for name,update in packed.items()})
    if (restored.manifest.identity!=after.manifest.identity
            or restored.manifest.required_features!=after.manifest.required_features or restored.records!=expected):
        raise ValueError('Restored CFE differs from the verified records')
    return restored


def updated_manifest(raw,checksums,omitted,*,added=()):
    text=raw.decode('utf-8-sig')
    mapping=native.Parser(text).documents()[2]
    bom=b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    if omitted or added:
        retained={}
        for name,value in zip(mapping[1::2],mapping[2::2]):
            key=scalar(name,quoted=True)
            if key not in omitted:
                checksum=native.atom(base64.b64encode(checksums[key]).decode('ascii')) if key in checksums else value
                retained[key]=name,checksum
        for key in added:
            retained[key]=native.atom(key,True),native.atom(base64.b64encode(checksums[key]).decode('ascii'))
        order=sorted(retained) if added else retained
        revised=native.render([native.atom(len(retained)),*(atom for key in order for atom in retained[key])])
        return bom+(text[:mapping.start]+revised+text[mapping.end:]).encode('utf-8')
    parts=[]
    cursor=0
    for name,value in zip(mapping[1::2],mapping[2::2]):
        key=scalar(name,quoted=True)
        if key in checksums:
            parts.extend((text[cursor:value.start],base64.b64encode(checksums[key]).decode('ascii')))
            cursor=value.start+len(text[value.start:value.end].rstrip())
    parts.append(text[cursor:])
    return bom+''.join(parts).encode('utf-8')


def delta(before,after,*,storage_format=None):
    original=before.manifest
    target=after.manifest
    expected=original.storage_format if storage_format is None else storage_format
    if (original.root_id,expected,original.descriptor)!=target.identity:
        raise ValueError('Compiler changed CFE identity or format')
    if before.target_features(after)!=target.required_features:
        raise ValueError('CFE required features differ from the verified root collections')
    old,new=before.records,after.records
    return dict(added=sorted(new.keys()-old.keys()),removed=sorted(old.keys()-new.keys()),
                changed=sorted(key for key in old.keys()&new.keys() if old[key]!=new[key]))
