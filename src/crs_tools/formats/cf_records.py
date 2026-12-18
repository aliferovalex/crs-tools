"""Bounded CF and CFE member I/O above the native container block reader.

The caller supplies the service record set for extensions and fragments.
Retained records keep their packed bytes, including revision-six stream hashes.
"""
import base64
from collections.abc import Mapping
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import mmap
import os
from pathlib import Path
import struct
import tempfile
from typing import Callable
import uuid
import zlib

from crs_tools.formats import cf_container
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits as limits


SERVICE_RECORDS = frozenset(('root', 'version', 'versions'))
MAX_CF_BYTES = limits.DEFAULTS['cf_bytes']
MAX_IMAGE_BYTES = limits.DEFAULTS['image_bytes']
FORMAT15_OFFSET_LIMIT = 2**31-1
CF_IO_CHUNK_BYTES = 1024*1024
FORMAT16_BASE_OFFSET = 0x1359


def format16_preamble():
    """Retain the platform's fixed compatibility envelope, including its marker.

    This service-only Format15 prefix is not the configuration being compiled.
    Native 1C rejects a placeholder containing absent root/version payloads.
    The primary storage version is written separately by the container writer.
    """
    profile=json.loads(Path(__file__).with_name('cf_format16_envelope.json').read_text(encoding='utf-8'))
    raw=base64.b64decode(profile['data'],validate=True)
    if (profile.get('schema')!=1 or profile.get('kind')!='native-format16-compatibility-envelope'
            or len(raw)!=FORMAT16_BASE_OFFSET or profile['bytes']!=len(raw)
            or hashlib.sha256(raw).hexdigest()!=profile['sha256']):raise ValueError('Invalid native Format16 compatibility envelope')
    return raw


class _OffsetWriter:
    """Keep primary-container offsets relative while writing after a preamble."""
    def __init__(self,stream,offset):self.stream,self.offset=stream,offset
    def write(self,data):return self.stream.write(data)
    def tell(self):return self.stream.tell()-self.offset
    def seek(self,position,whence=0):
        self.stream.seek(position+self.offset if whence==0 else position,whence)
        return self.tell()


def primary_container_offset(source):
    source.seek(0);header=source.read(20)
    if header[:4]==bytes.fromhex('ffffff7f'):
        # mmap forbids seeking beyond EOF, unlike ordinary file objects.
        source.seek(0,2)
        if source.tell()<FORMAT16_BASE_OFFSET+20:return 0
        source.seek(FORMAT16_BASE_OFFSET);wide=source.read(20)
        if len(wide)==20 and wide[:8]==bytes.fromhex('ffffffffffffffff'):
            preamble=cf_container.Container();preamble.allow_absent=True;preamble.read(source)
            if preamble.size>FORMAT16_BASE_OFFSET:raise ValueError('Overlapping Format16 preamble')
            for item in preamble.files.values():
                for _ in item.data:pass
            return FORMAT16_BASE_OFFSET
    return 0


def read_cf(path):
    return read_container_image(path, SERVICE_RECORDS)


def root_identity(raw):
    """Read the identity slot of a CF root, preserving any opaque service value."""
    docs = s.Parser(raw.decode('utf-8-sig')).documents()
    if (len(docs) != 1 or not isinstance(docs[0], list) or len(docs[0]) not in (2, 3)
            or any(not isinstance(atom, s.Atom) or atom.quoted for atom in docs[0])
            or s.val(docs[0][0]) != '2'):
        raise ValueError('Invalid canonical CF root record')
    if len(docs[0]) == 3:
        token = ''.join(s.val(docs[0][2]).split())
        try:
            if not token:
                raise ValueError
            base64.b64decode(token, validate=True)
        except ValueError:
            raise ValueError('Invalid CF root service value') from None
    return uuid.UUID(s.val(docs[0][1]))


def require_root(raw, expected):
    """Match the declared CF identity, never an arbitrary substring of the record."""
    if root_identity(raw) != uuid.UUID(expected):
        raise ValueError('CF root differs from repository context')


def require_resource_root(raw, expected):
    """Resource donors must match the canonical root string from the source snapshot."""
    if str(root_identity(raw)) != expected:
        raise ValueError('resource_cf belongs to another configuration root')


def record_fingerprints(path, *, required=SERVICE_RECORDS):
    """Hash packed members incrementally; decode only the requested service records.

    The cached source is a complete single primary container. Physical headers
    may move on overlay; untouched compressed contents must remain identical.
    """
    path=Path(path);before=path.stat()
    cf_budget=limits.get('cf_bytes',file_backed=True)
    if before.st_size<=0 or cf_budget is not None and before.st_size>cf_budget:raise ValueError('Missing or oversized CF')
    entries={};service={}
    with path.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as source:
        offset=primary_container_offset(source);container=cf_container.detect_format(source,offset);container.read(source,offset)
        for name,item in container.files.items():
            digest=hashlib.sha256();parts=[];size=0
            for part in item.data:
                size+=len(part);digest.update(part)
                if name in required:
                    if size>limits.get('record_bytes',s.MAX_BYTES):raise ValueError('Oversized CF service record')
                    parts.append(part)
            entries[name]=dict(bytes=size,sha256=digest.hexdigest())
            if name in required:
                packed=b''.join(parts)
                try:service[name]=s.inflate(packed)
                except (ValueError,zlib.error):service[name]=packed
    if set(service)!=required:raise ValueError('Incomplete CF service records')
    after=path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
        raise ValueError('CF changed while hashing records')
    return entries,service


def read_fragment(path):
    """An explicit compiler fragment is not a complete configuration image."""
    return read_container_image(path, {'versions'})


_catalog = ContextVar('cf_source_catalog', default=None)


@contextmanager
def source_catalog(path):
    """Keep offsets only for the immutable input. Never hold a file across stages."""
    token = _catalog.set((Path(path), {}) if path else None)
    try:
        yield
    finally:
        _catalog.reset(token)


def _read_catalog(source, cached, fingerprint):
    if cached:
        if cached['fingerprint'] != fingerprint:
            raise ValueError('CF changed between selected reads')
        return cached['container']
    offset = primary_container_offset(source)
    container = cf_container.detect_format(source, offset)
    container.read(source, offset, index_only=True)
    container.file = None
    if cached is not None:
        cached.update(fingerprint=fingerprint, container=container)
    return container


@contextmanager
def open_cf_records(path, *, expected_names=None, file_backed=False, required=SERVICE_RECORDS):
    """Read packed and decoded members through one primary CF index."""
    path = Path(path)
    before = path.stat()
    fingerprint = (before.st_size, before.st_mtime_ns, before.st_ino)
    cf_budget=limits.get('cf_bytes',file_backed=True)
    if before.st_size<=0 or cf_budget is not None and before.st_size>cf_budget:
        raise ValueError('Missing or oversized CF')
    with path.open('rb') as source, ExitStack() as stack:
        opened = os.fstat(source.fileno())
        if (opened.st_size, opened.st_mtime_ns, opened.st_ino) != fingerprint:
            raise ValueError('CF changed while opening selected records')
        scope = _catalog.get()
        cached = scope[1] if scope and scope[0] == path else None
        if file_backed or cached is not None:
            source = stack.enter_context(mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ))
        container = _read_catalog(source, cached, fingerprint)
        names = container.files.keys()
        if expected_names is not None and names != set(expected_names):
            raise ValueError('CF member inventory differs from expected state')
        if not required <= names:
            raise ValueError('Selected CF records are absent from complete primary container')
        total = 0
        checked = set()
        image_budget=limits.get('image_bytes',MAX_IMAGE_BYTES,file_backed=file_backed)

        def read(name):
            nonlocal total
            if name not in names:
                raise ValueError('Selected CF records are absent from complete primary container')
            size, offset = container.files[name]
            if size > limits.get('record_bytes', s.MAX_BYTES):
                raise ValueError('Oversized selected CF record: '+name)
            packed = b''.join(cf_container.MemberData(container, source, offset))
            try:
                raw = s.inflate(packed)
            except (ValueError, zlib.error):
                if name not in required:
                    raise ValueError('Invalid compressed selected CF record: '+name) from None
                raw = packed
            if name not in checked:
                total += len(raw)
                if image_budget is not None and total>image_budget:
                    raise ValueError('Oversized selected CF image')
                checked.add(name)
            return packed, raw

        yield read
    after = path.stat()
    if (after.st_size, after.st_mtime_ns, after.st_ino) != fingerprint:
        raise ValueError('CF changed while reading selected records')


def read_records(path, names, *, expected_names=None):
    """Decode explicitly selected members of a cached complete primary CF."""
    with open_cf_records(path, expected_names=expected_names) as read:
        return {name: read(name)[1] for name in sorted(set(names))}


@dataclass(frozen=True)
class RecordUpdate:
    size: int
    sha256: str
    read: Callable[[], bytes]

    def matches(self, raw):
        return len(raw)==self.size and hashlib.sha256(raw).hexdigest()==self.sha256

    def load(self, name):
        raw=self.read()
        if not self.matches(raw):raise ValueError('CF replacement input changed: '+name)
        return raw


def replace_records(source_path,target_path,updates,removed=(),*,expected_source=None,file_backed=False,
                    packed_updates=None,required=SERVICE_RECORDS):
    """Copy packed untouched CF members; encode and verify only replacements.

    Temporary members live on disk. No unchanged application record is decoded
    or materialized as a complete in-memory compressed payload.
    Packed replacements are verified and written without decoding.
    """
    source_path=Path(source_path).resolve();target_path=Path(target_path);removed=set(removed)
    if target_path.exists() or target_path.is_symlink() or target_path.resolve()==source_path:
        raise ValueError('CF replacement output must be new and separate')
    packed_updates=packed_updates or {}
    replacements=set(updates)|packed_updates.keys()
    if replacements&removed:raise ValueError('CF record cannot be both replaced and removed')
    if set(updates)&packed_updates.keys():raise ValueError('CF record has both decoded and packed replacements')
    if any(not isinstance(name,str) or not name or '\0' in name for name in replacements|removed):raise ValueError('Invalid CF replacement name')
    sizes={}
    for name,value in updates.items():
        size=len(value) if isinstance(value,bytes) else value.size if isinstance(value,RecordUpdate) else None
        if type(size) is not int or not 0<=size<=limits.get('record_bytes',s.MAX_BYTES):
            raise ValueError('Invalid or oversized CF replacement record')
        sizes[name]=size
    packed_sizes={}
    for name,value in packed_updates.items():
        size=len(value) if isinstance(value,bytes) else value.size if isinstance(value,RecordUpdate) else None
        if type(size) is not int or not 0<size<=limits.get('record_bytes',s.MAX_BYTES):
            raise ValueError('Invalid or oversized packed CF replacement')
        packed_sizes[name]=size
    image_budget=limits.get('image_bytes',MAX_IMAGE_BYTES,file_backed=file_backed)
    if image_budget is not None and sum(sizes.values())>image_budget:raise ValueError('Oversized CF replacements')
    before=source_path.stat()
    cf_budget=limits.get('cf_bytes',MAX_CF_BYTES,file_backed=file_backed)
    if before.st_size<=0 or cf_budget is not None and before.st_size>cf_budget:raise ValueError('Missing or oversized CF')
    space=limits.OutputSpace(target_path.parent,purpose='replacement CF') if file_backed else None
    expected={}
    with source_path.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as incoming:
        offset=primary_container_offset(incoming);container=cf_container.detect_format(incoming,offset);container.read(incoming,offset)
        if expected_source is not None and set(expected_source)!=set(container.files):raise ValueError('Source packed CF inventory changed')
        if not removed<=container.files.keys():raise ValueError('Cannot remove an absent CF record')
        names=sorted((container.files.keys()|replacements)-removed)
        if not required<=set(names):raise ValueError('CF replacement lost service records')
        estimates={name:entry.size for name,entry in container.files.items()}
        estimates.update({name:size+size//100 for name,size in sizes.items()})
        estimates.update(packed_sizes)
        upper_bound=1024+sum(estimates[name]+2048+len(name.encode('utf-16-le')) for name in names)
        wide=upper_bound>=FORMAT15_OFFSET_LIMIT
        with target_path.open('xb') as output:
            writer=(cf_container.Container64 if wide else cf_container.Container)()
            if space:space.consume(writer.header_size+writer.index_block_size+writer.block_header_size+(FORMAT16_BASE_OFFSET if wide else 0))
            if wide:output.write(format16_preamble())
            writer.file=_OffsetWriter(output,FORMAT16_BASE_OFFSET) if wide else output
            writer.write_header(len(names))
            for name in names:
                checksum=hashlib.sha256()
                if name in updates:
                    with tempfile.TemporaryFile(dir=target_path.parent if file_backed else None) as member:
                        value=updates[name]
                        _deflate_to_file(member,value.load(name) if isinstance(value,RecordUpdate) else value)
                        size=cf_container.file_size(member);member.seek(0)
                        for chunk in iter(lambda:member.read(CF_IO_CHUNK_BYTES),b''):checksum.update(chunk)
                        _add_cf_member(writer,member,name,space)
                elif name in packed_updates:
                    value=packed_updates[name]
                    packed=value.load(name) if isinstance(value,RecordUpdate) else value
                    size=packed_sizes[name]
                    _reserve_cf_member(writer,name,size,space)
                    checksum.update(packed)
                    writer.add_packed_file(backing,name,size,(packed,))
                    del packed
                else:
                    entry=container.files[name]
                    size=entry.size
                    _reserve_cf_member(writer,name,size,space)
                    writer.add_packed_file(backing,name,size,_hashed_chunks(entry.data,checksum))
                expected[name]=dict(bytes=size,sha256=checksum.hexdigest())
                if name not in replacements and expected_source is not None and expected[name]!=expected_source[name]:
                    raise ValueError('Source packed CF record changed: '+name)
                output.seek(0,2)
                if cf_budget is not None and output.tell()>cf_budget:raise ValueError('Oversized replacement CF')
            writer.write_table_off_content()
            if cf_budget is not None and cf_container.file_size(output)>cf_budget:raise ValueError('Oversized replacement CF')
    after=source_path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):raise ValueError('Source CF changed during replacement')
    actual,_=record_fingerprints(target_path,required=required)
    if actual!=expected:raise ValueError('CF replacement changed packed contents')
    with open_cf_records(target_path,file_backed=file_backed,required=required) as read:
        for name,value in updates.items():
            raw=read(name)[1]
            matches=value.matches(raw) if isinstance(value,RecordUpdate) else raw==value
            if not matches:raise ValueError('CF replacement changed decoded contents')
            del raw
    return expected


def container_indexes(source, size, required):
    """Walk the primary and optional appended container in effective order."""
    offset = primary_container_offset(source)
    for position in range(2):
        if offset >= size:
            break
        source.seek(offset)
        header = source.read(20)
        if header[:4] != bytes.fromhex('ffffff7f'):
            valid = len(header) == 20
            if valid:
                _, block, count, reserved = struct.unpack('<Qiii', header)
                valid = 0 < block <= 65536 and block & (block - 1) == 0 and count >= 0 and reserved == 0
            if not valid:
                if position:
                    break
                raise ValueError('Unsupported CF container header')
        container = cf_container.detect_format(source, offset)
        try:
            container.read(source, offset)
        except (BufferError, EOFError, OverflowError) as error:
            raise ValueError('Invalid CF container: ' + str(error)) from None
        if not container.size or not required <= container.files.keys():
            raise ValueError('Incomplete CF configuration image')
        yield container.files
        offset += container.size


class CompilerImage(Mapping):
    """Decoded CF records backed by an open file and its container index."""
    def __init__(self, members, *, file_backed=False):
        self.members = members
        self.record_budget = limits.get('record_bytes',s.MAX_BYTES) if file_backed else None
        self.image_budget = limits.get('image_bytes',MAX_IMAGE_BYTES,file_backed=file_backed)
        self.sizes = {}
        self.decoded_bytes = 0

    def __iter__(self):
        return iter(self.members)

    def __len__(self):
        return len(self.members)

    def __contains__(self, name):
        return name in self.members

    def __getitem__(self, name):
        item = self.members[name]
        if self.record_budget is not None and item.size > self.record_budget:
            raise ValueError('Oversized CF record: ' + name)
        packed = b''.join(item.data)
        try:
            raw = s.inflate(packed)
        except (ValueError, zlib.error) as error:
            if self.record_budget is not None and isinstance(error,s.OversizedNativeRecord):
                raise ValueError('Oversized CF record: ' + name) from None
            if name not in SERVICE_RECORDS:
                raise ValueError('Invalid compressed CF member: ' + name) from None
            raw = packed
        if name not in self.sizes:
            self.decoded_bytes += len(raw)
            if self.image_budget is not None and self.decoded_bytes > self.image_budget:
                raise ValueError('Oversized decoded CF image')
            self.sizes[name] = len(raw)
        return raw

    def record_size(self, name):
        return self.sizes[name] if name in self.sizes else len(self[name])


@contextmanager
def open_compiler_image(path):
    """Index the effective CF and enforce explicit file-backed budgets."""
    path = Path(path)
    before = path.stat()
    fingerprint = (before.st_size,before.st_mtime_ns,before.st_ino)
    budget = limits.get('cf_bytes',file_backed=True)
    if not before.st_size or budget is not None and before.st_size > budget:
        raise ValueError('Missing or oversized ibcmd base/result CF')
    with path.open('rb') as source:
        opened = os.fstat(source.fileno())
        if (opened.st_size,opened.st_mtime_ns,opened.st_ino) != fingerprint:
            raise ValueError('CF changed while opening compiler records')
        image = None
        for members in container_indexes(source,before.st_size,SERVICE_RECORDS):
            if image is not None:
                # Preserve validation of a superseded container without retaining it.
                for name in image:
                    image.record_size(name)
            image = CompilerImage(members,file_backed=True)
        if image is None:
            raise ValueError('Incomplete CF configuration image')
        yield image
        for name in image:
            image.record_size(name)
    after = path.stat()
    if (after.st_size,after.st_mtime_ns,after.st_ino) != fingerprint:
        raise ValueError('CF changed while reading compiler records')


def read_container_image(path, required):
    """Materialize the effective image for the in-memory routes."""
    path = Path(path)
    if not path.is_file() or not 0 < path.stat().st_size <= limits.get('cf_bytes',MAX_CF_BYTES):
        raise ValueError('Missing or oversized ibcmd base/result CF')
    result = {}
    with path.open('rb') as source:
        for members in container_indexes(source,path.stat().st_size,required):
            result = dict(CompilerImage(members))
    return result


def write_cf(path, members, *, file_backed=False, packed_members=None):
    return write_container_image(path, members, SERVICE_RECORDS, file_backed=file_backed,
                                 packed_members=packed_members)


def write_fragment(path, members):
    return write_container_image(path, members, {'versions'})


def _deflate_to_file(output,raw):
    encoder=zlib.compressobj(wbits=-15)
    view=memoryview(raw)
    for start in range(0,len(view),CF_IO_CHUNK_BYTES):
        output.write(encoder.compress(view[start:start+CF_IO_CHUNK_BYTES]))
    output.write(encoder.flush())


def _hashed_chunks(chunks,checksum):
    for chunk in chunks:
        checksum.update(chunk)
        yield chunk


def _reserve_cf_member(writer,name,size,space):
    if space:
        space.consume(max(size,writer.default_block_size)+len(name.encode('utf-16-le'))+128)


def _add_cf_member(writer,member,name,space):
    if space:_reserve_cf_member(writer,name,cf_container.file_size(member),space)
    member.seek(0)
    writer.add_file(member,name,False)


def write_container_image(path, members, required, *, file_backed=False, packed_members=None):
    """Normalize effective records, using 64-bit offsets for large images."""
    if not required<=set(members):raise ValueError('Incomplete CF configuration image')
    packed_members=packed_members or {}
    if not packed_members.keys()<=members.keys():raise ValueError('Packed CF members are outside the decoded image')
    packed_sizes={name:value.size if isinstance(value,RecordUpdate) else len(value) for name,value in packed_members.items()}
    if file_backed and hasattr(members,'record_size'):
        sizes={name:members.record_size(name) for name in members}
    else:
        sizes={name:value.size if isinstance(value,RecordUpdate) else len(value) for name,value in members.items()}
    image_budget=limits.get('image_bytes',MAX_IMAGE_BYTES,file_backed=file_backed)
    if image_budget is not None and sum(sizes.values())>image_budget:raise ValueError('Oversized decoded CF image')
    cf_budget=limits.get('cf_bytes',MAX_CF_BYTES,file_backed=file_backed)
    folder=Path(path).parent
    space=limits.OutputSpace(folder,purpose='initial CF') if file_backed else None
    with Path(path).open('w+b') as output:
        # Bound deflate expansion plus per-record descriptions, padding and TOC.
        # Choose before writing: Format15 stores signed 32-bit file offsets.
        upper_bound=1024+sum(max(size+size//100,packed_sizes.get(name,0))+2048+len(name.encode('utf-16-le'))
                             for name,size in sizes.items())
        wide=upper_bound>=FORMAT15_OFFSET_LIMIT
        writer = (cf_container.Container64 if wide else cf_container.Container)()
        if space:space.consume(writer.header_size+writer.index_block_size+writer.block_header_size+(FORMAT16_BASE_OFFSET if wide else 0))
        if wide:output.write(format16_preamble())
        writer.file = _OffsetWriter(output,FORMAT16_BASE_OFFSET) if wide else output
        writer.write_header(len(members))
        for name, value in members.items():
            if name in packed_members:
                source=packed_members[name]
                packed=source.load(name) if isinstance(source,RecordUpdate) else source
                _reserve_cf_member(writer,name,len(packed),space)
                writer.add_packed_file(output,name,len(packed),(packed,))
                del packed
            else:
                with tempfile.TemporaryFile(dir=folder if file_backed else None) as item:
                    _deflate_to_file(item,value.load(name) if isinstance(value,RecordUpdate) else value)
                    _add_cf_member(writer,item,name,space)
            output.seek(0,2)
            if cf_budget is not None and output.tell()>cf_budget:raise ValueError('Oversized ibcmd result CF')
        writer.write_table_off_content()
    if cf_budget is not None and Path(path).stat().st_size>cf_budget:raise ValueError('Oversized ibcmd result CF')
    # Compare one record at a time; a second complete decoded image can exhaust
    # memory during the first initialization of a large repository.
    with Path(path).open('rb') as source:
        offset=primary_container_offset(source)
        container=cf_container.detect_format(source,offset);container.read(source,offset)
        if set(container.files)!=set(members):raise ValueError('CF normalization changed member set')
        for name,item in container.files.items():
            packed=b''.join(item.data)
            if name in packed_members:
                witness=packed_members[name]
                matches=witness.matches(packed) if isinstance(witness,RecordUpdate) else packed==witness
                if not matches:raise ValueError('CF normalization changed packed contents: '+name)
            value=members[name]
            if file_backed and isinstance(value,RecordUpdate):
                if s.inflated_fingerprint(packed)!=(value.size,value.sha256):
                    raise ValueError('CF normalization changed decoded contents')
                del packed
                continue
            raw=s.inflate(packed);del packed
            matches=value.matches(raw) if isinstance(value,RecordUpdate) else raw==value
            if not matches:raise ValueError('CF normalization changed decoded contents')
            del raw
