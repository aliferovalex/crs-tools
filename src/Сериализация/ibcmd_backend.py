"""Required ibcmd-rs compilation with independent repository metadata checks.

Repository identities, dependencies and versions remain owned by CRS. The
compiler supplies only verified bodies/streams before the single final pack.
"""
import base64
from collections import ChainMap
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import json
import os
import re
import shutil
import subprocess
import struct
import tempfile
import zlib
import hashlib
import mmap
import uuid
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree as E

import compiled_image
import compiled_graph
import ibcmd_runtime
import external_data
import xml_compare
import xml_qnames
import native_metadata as s
import export_xml
import serialization_context
import repository_metadata
import cf_container
import compiled_metadata
import resource_limits as limits
import configuration_export
import native_object_profiles
import standalone_exchange

MAX_CF_BYTES = 256 * 1024 * 1024
MAX_IMAGE_BYTES = 512 * 1024 * 1024
FORMAT15_OFFSET_LIMIT = 2**31-1
CF_IO_CHUNK_BYTES = 1024*1024
FORMAT16_BASE_OFFSET = 0x1359


def write_bootstrap_source(directory,files,*,form_paths=None):
    """Write a temporary compiler tree without changing the source mapping."""
    from export_snapshot import write_files

    forms={name for name in files if name.endswith('/Ext/Form.xml')} if form_paths is None else form_paths
    staged={name:xml_compare.stage_form_source(name,raw) if name in forms else raw for name,raw in files.items()}
    write_files(directory,staged,exclusive=True)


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


class CompilationRejected(ValueError):
    """A valid compiler report rejected the requested conversion."""
    def __init__(self,message,codes=(),report=None):
        super().__init__(message);self.codes=frozenset(codes);self.report=report

    @classmethod
    def from_report(cls,report):
        errors=report.get('errors',[])
        messages='; '.join(str(row.get('message',row)) for row in errors)
        return cls('ibcmd failed: '+messages[:2000],
                   [row.get('code') for row in errors if isinstance(row,dict)],report)


class ExportMismatch(ValueError):
    """The compiler reported success but did not preserve the full target."""


def require_export_disk_space(report):
    """Keep local I/O failures distinct from unavailable compiler representations."""
    export = report.get('export')
    storage = export.get('storage') if isinstance(export, dict) else None
    entries = storage.get('entries') if isinstance(storage, dict) else None
    disk_codes = (39, 112) if os.name == 'nt' else (errno.ENOSPC,)
    disk_suffixes = tuple(f'(os error {code})' for code in disk_codes)
    errors = report.get('errors')
    diagnostics = list(errors) if isinstance(errors, list) else []
    diagnostics.extend(row for row in (entries if isinstance(entries, list) else ())
                       if isinstance(row, dict) and row.get('disposition') == 'failed')
    for row in diagnostics:
        message = row.get('message') if isinstance(row, dict) else None
        if isinstance(message, str) and message.rstrip().endswith(disk_suffixes):
            raise CompilationRejected('Insufficient disk space for XML export', ['insufficient_disk_space'], report)


def unchanged_export_owners(source_records,target_records,baseline_files,target_files,excluded=()):
    ignored=set(excluded)
    unchanged=set()
    for oid in source_records.keys() & target_records.keys():
        left=source_records[oid];right=target_records[oid];files=set(left['files'])-ignored
        if (left['path']==right['path'] and files==set(right['files'])-ignored
                and all(configuration_export.file_equal(name,baseline_files,target_files) for name in files)):
            unchanged.add(oid)
    return unchanged


def retain_unchanged_objects(before,candidate,source_records,target_records,objects,baseline_files,target_files,
                             *,target_index=None,independent_files=(),independent_records=(),rebind=(),bindings=None):
    """Keep source native records for owners whose complete export is unchanged.

    A base-free build may normalize unrelated native objects. Select by the
    complete owned file set, never by application properties or native slots.
    The assembled image must still pass the mandatory whole-tree export check.
    """
    unchanged=unchanged_export_owners(source_records,target_records,baseline_files,target_files,independent_files)
    delta=compiled_image.Delta(before,candidate,source_records,target_records,objects,target_index=target_index)
    rebuild=configuration_export.changed_child_memberships(source_records,target_records)
    if rebind:
        import object_resources

        def read_source(_):return before

        entries={key:dict(owner_id=delta.records[key]) for key in (bindings or {}).values()
                 if key in before and key not in independent_records and delta.records[key] in unchanged}
        rebuild.update(object_resources.retargeted_metadata(source_records,target_records,unchanged,read_source,identities=rebind))
        rebuild.update(object_resources.retargeted(source_records,target_records,entries,entries,read_source,identities=rebind))
    result=compiled_image.ImageEdits(candidate)
    for name,owner in delta.records.items():
        if owner not in unchanged or name in independent_records or name in rebuild or owner not in delta.objects:continue
        if name in before:
            if before.get(name)!=candidate.get(name):result.retain(name,before)
        else:result.discard(name)
    module_paths={key:path for path,key in (bindings or {}).items()
        if path.endswith('.bsl') and key in before and delta.records[key] in delta.objects
        and key not in independent_records and key not in rebuild}
    if module_paths:
        import export_coverage
        import object_resources
        owners={delta.records[key] for key in module_paths}&target_records.keys()
        routes=object_resources.routes({oid:target_records[oid] for oid in owners},codecs={'Module'})
        for key,old_path in module_paths.items():
            route=routes.get(key)
            if route is None or route['owner_id']!=delta.records[key]:continue
            path=route['path']
            if path not in target_files or not configuration_export.file_equal(
                    path,baseline_files,target_files,before_name=old_path):continue
            original=before[key]
            if original==result.get(key):continue
            # A readable text export does not contain the rest of the module
            # container. Reuse the bound record when its BSL is still intended.
            bsl=export_coverage._module(original)
            if bsl is not None and xml_compare.file_equal(path,bsl.encode('utf-8'),target_files[path]):
                result.retain(key,before)
    return result


def reassembled_versions(before,image):
    """Use the version belonging to each record in the assembled CF."""
    import repository_cache

    source = repository_cache.versions(before['versions'])
    compiled = repository_cache.versions(image['versions'])
    names = image.keys() | {''}
    result = {}
    for name in sorted(names):
        retained = name not in ('', 'versions') and name in before and image[name] == before[name]
        versions = source if retained else compiled
        if name not in versions:
            raise ExportMismatch('Missing version for reassembled CF record: ' + (name or '<header>'))
        result[name] = versions[name]
    return s.text_bytes([[s.atom(1), s.atom(len(result))] + [
        atom for name, version in result.items() for atom in (s.atom(name, True), s.atom(version))]])


def updated_record_versions(before, compiled, names, *, compiled_names=None):
    """Update just the compiled records in the bound source version table."""
    import repository_cache

    versions = repository_cache.versions(before)
    compiled_versions = repository_cache.versions(compiled)
    compiled_names = compiled_names or {}
    for name in names:
        compiled_name = compiled_names.get(name, name)
        if compiled_name not in compiled_versions:
            raise ValueError('Compiler omitted a changed record version: ' + name)
        versions[name] = compiled_versions[compiled_name]
    return s.text_bytes([[s.atom(1), s.atom(len(versions))] + [
        atom for name, value in sorted(versions.items()) for atom in (s.atom(name, True), s.atom(value))
    ]])


def read_cf(path):
    return read_container_image(path, {'root', 'version', 'versions'})


def root_identity(raw):
    docs=s.Parser(raw.decode('utf-8-sig')).documents()
    if (len(docs)!=1 or not isinstance(docs[0],list) or len(docs[0])!=2 or any(not isinstance(atom,s.Atom) or atom.quoted for atom in docs[0])
            or s.val(docs[0][0])!='2'):
        raise ValueError('Invalid canonical CF root record')
    return uuid.UUID(s.val(docs[0][1]))


def normalize_configuration_assets(source,candidate,platform):
    """Bind compiler asset names to the declared common feature, without changing payloads.

    ibcmd 0.4.1 locates the feature through literal xr tags in one helper.
    Equivalent prefixes can produce correct bytes under the configuration UUID.
    Only known outer storage keys and their service version keys are relocated.
    """
    import native_streams,native_configuration_reader,repository_cache
    path=Path(source)/'Configuration.xml'
    if not path.is_file():return {}
    routes=native_streams.routes('Configuration')
    if not any((Path(source)/rule['path']).is_file() for rule in routes.values()):return {}
    if path.is_symlink() or path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Unsafe or oversized compiler configuration XML')
    raw=path.read_bytes();xml_compare.document(raw.decode('utf-8-sig'));tree=E.fromstring(raw)
    q='{http://v8.1c.ru/8.3/MDClasses}';xr='{http://v8.1c.ru/8.3/xcf/readable}'
    if tree.tag!=q+'MetaDataObject' or len(tree)!=1 or tree[0].tag!=q+'Configuration':return {}
    node=tree[0];oid=str(uuid.UUID(node.get('uuid','')))
    features=[row.findtext(xr+'ObjectId') for row in node.findall(q+'InternalInfo/'+xr+'ContainedObject')
        if row.findtext(xr+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS]
    service=read_records(candidate,{'versions'})['versions'];versions=repository_cache.versions(service)
    candidates={oid+suffix for suffix in routes if oid+suffix in versions}
    if not candidates:return {}
    if len(features)!=1 or not features[0] or features[0]==oid:raise ValueError('Configuration assets require one distinct declared common feature')
    feature=str(uuid.UUID(features[0]));aliases={name:feature+name[len(oid):] for name in candidates}
    names,_=record_fingerprints(candidate)
    if set(aliases.values())&names.keys():raise ValueError('Compiler produced ambiguous configuration asset owners')
    body=read_records(candidate,{oid})[oid]
    groups=native_configuration_reader.contained_objects(s.Parser(body.decode('utf-8-sig')).documents(),oid,platform)
    if groups.get(native_configuration_reader.ROOT_FEATURE_CLASS)!=feature:raise ValueError('Compiler configuration asset feature differs from native body')
    version_docs=s.Parser(service.decode('utf-8-sig')).documents()
    if not aliases.keys()<=versions.keys() or set(aliases.values())&versions.keys():raise ValueError('Compiler configuration asset versions are ambiguous or missing')
    for index in range(2,len(version_docs[0]),2):
        key=s.val(version_docs[0][index])
        if key in aliases:version_docs[0][index]=s.atom(aliases[key],True)
    payloads=read_records(candidate,aliases)
    updates={aliases[key]:value for key,value in payloads.items()};updates['versions']=s.text_bytes(version_docs)
    with tempfile.TemporaryDirectory(prefix='crs-asset-names-',dir=Path(candidate).parent) as temporary:
        target=Path(temporary)/'normalized.cf'
        replace_records(candidate,target,updates,aliases,expected_source=names,file_backed=True)
        os.replace(target,candidate)
    return aliases


def record_fingerprints(path, *, required=compiled_image.SERVICE_RECORDS):
    """Hash packed members incrementally; decode only three service records.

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


@contextmanager
def open_cf_records(path, *, expected_names=None, file_backed=False, required=compiled_image.SERVICE_RECORDS):
    """Read packed and decoded members through one primary CF index."""
    path = Path(path)
    before = path.stat()
    fingerprint = (before.st_size, before.st_mtime_ns, before.st_ino)
    cf_budget=limits.get('cf_bytes',file_backed=True)
    if before.st_size<=0 or cf_budget is not None and before.st_size>cf_budget:
        raise ValueError('Missing or oversized CF')
    with path.open('rb') as source:
        opened = os.fstat(source.fileno())
        if (opened.st_size, opened.st_mtime_ns, opened.st_ino) != fingerprint:
            raise ValueError('CF changed while opening selected records')
        offset = primary_container_offset(source)
        container = cf_container.detect_format(source, offset)
        container.read(source, offset)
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
            item = container.files[name]
            if item.size > limits.get('record_bytes', s.MAX_BYTES):
                raise ValueError('Oversized selected CF record: '+name)
            packed = b''.join(item.data)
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
                    packed_updates=None,required=compiled_image.SERVICE_RECORDS):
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
            if name not in compiled_image.SERVICE_RECORDS:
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
        for members in container_indexes(source,before.st_size,compiled_image.SERVICE_RECORDS):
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
    return write_container_image(path, members, {'root','version','versions'}, file_backed=file_backed,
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
            raw=s.inflate(packed);del packed
            value=members[name]
            matches=value.matches(raw) if isinstance(value,RecordUpdate) else raw==value
            if not matches:raise ValueError('CF normalization changed decoded contents')
            del raw


def canonical(text):
    return xml_compare.document(text)


class HeaderAlignmentMismatch(ValueError):
    """The compiler header cannot replace the source header safely."""


def align_xml(text, template):
    """Keep complete target XML; align only the writer's root namespace header."""
    pattern = r'<(?![!?/])[^>]+>'
    source = re.search(pattern, text)
    target = re.search(pattern, template)
    if source is None or target is None:
        raise ValueError('Missing compiler XML root')
    header = target.group()
    # QName values need the same prefix bindings even when ET does not expand
    # them (e.g. cfg:CatalogRef in Type). Never discard a used declaration.
    declaration = r'''xmlns:([\w-]+)\s*=\s*(["'])(.*?)\2'''
    bindings = {prefix: uri for prefix, _, uri in re.findall(declaration, source.group())}
    expected = {prefix: uri for prefix, _, uri in re.findall(declaration, header)}
    content = text[source.end():]
    for prefix, uri in bindings.items():
        if re.search(r'\b' + re.escape(prefix) + ':', content) and expected.get(prefix) != uri:
            raise HeaderAlignmentMismatch('Compiler XML requires a different namespace: ' + prefix)
    aligned = text[:source.start()] + header + text[source.end():]
    original=canonical(text)
    try:changed=canonical(aligned)!=original
    except E.ParseError as error:raise HeaderAlignmentMismatch('Compiler XML header alignment changed the document') from error
    if changed:raise HeaderAlignmentMismatch('Compiler XML header alignment changed the document')
    return aligned


def require_complete_export(image, records, files):
    import export_coverage
    try:
        return export_coverage.require_complete_export(image,records,files)
    except (ValueError,IndexError,UnicodeError) as exc:
        raise ExportMismatch(str(exc)) from exc


def verify_export(target_files,exported,image=None,*,standalone=None,cleared_resources=None,platform=None,changed_register_paths=()):
    """A whole target tree cannot gain or lose an unrequested companion."""
    _,actual_files,records,_=configuration_export.inventory(exported,file_backed=True)
    standalone_exchange.restore_configuration_export(image,target_files,actual_files,standalone)
    if image is not None:
        from object_resources import restore_complete_empty_resources
        require_complete_export(image,records,actual_files)
        try:actual_files.update(restore_complete_empty_resources(records,target_files,actual_files,image,cleared=cleared_resources))
        except ValueError as error:raise ExportMismatch(str(error)) from error
    expected_names=set(target_files)-{'ConfigDumpInfo.xml'}
    actual_names=set(actual_files)-{'ConfigDumpInfo.xml'}
    if actual_names!=expected_names:
        raise ExportMismatch('ibcmd output file set differs from complete target export: '+str(sorted(actual_names^expected_names)[:20]))
    register_paths={row['path']:row for row in records.values() if row['kind']=='CalculationRegister'} if image is not None else {}
    external_paths={row['path']:oid for oid,row in records.items() if row['kind']=='ExternalDataSource'} if image is not None else {}
    for name in sorted(expected_names):
        equal=configuration_export.file_equal(name,target_files,actual_files)
        if name in register_paths and (not equal or name in changed_register_paths):
            import calculation_register_search

            row=register_paths[name]
            try:equal=calculation_register_search.matches_export(name,target_files[name],actual_files[name],
                image[row['id']],platform,row['id'],row['name'])
            except ValueError as error:raise ExportMismatch(str(error)) from error
        if not equal and name in external_paths:
            import external_function_types

            oid=external_paths[name]
            equal=external_function_types.matches_legacy(name,target_files[name],actual_files[name],oid,lambda:image[oid],
                lambda keys:external_function_types.declaration_aliases(keys,
                    ((key,row['node']) for key,row in records.items()),image.__getitem__))
        if not equal:
            raise ExportMismatch('ibcmd output differs from target XML/file: '+name)


def retained_asset_targets(target_files,projected_assets,indexed_files,delta):
    for name,owner in projected_assets.items():
        if owner in delta.objects:
            raise ExportMismatch('Compiler changed native records of an unchanged asset owner: '+name)
    return ChainMap(indexed_files,target_files)


def declaration_edits(plan, target, *, projected_owners=()):
    """Select complete declarations that can use the existing native body."""
    new = set(plan['new_ids'])
    edits = {}
    for operation in plan['operations']:
        files = operation.get('changed_files', ())
        oid = operation['object_id']
        record = target.get(oid)
        if (not record or oid in new or record['path'] not in files
                or record['kind'] == 'Configuration' or operation.get('relocated')
                or operation.get('child_membership_changed') and oid not in projected_owners):
            continue
        option = '--common-module-xml' if record['kind'] == 'CommonModule' else '--metadata-xml'
        edits[oid] = (option, record['path'])
    return edits


def changed_form_paths(plan, target, bindings):
    """Bind layout and module edits to existing managed form streams."""
    import object_resources

    changed = {op['object_id']:{name for name in op.get('changed_files', ())
                                if name.endswith(('/Ext/Form.xml','/Ext/Form/Module.bsl'))}
               for op in plan['operations']
               if op['object_id'] in target and not op.get('relocated')}
    routes = object_resources.routes({oid:target[oid] for oid,files in changed.items() if files}, codecs={'ManagedForm'})
    return {key:row['path'] for key,row in routes.items() if bindings.get(row['path'])==key
            and changed[row['owner_id']] & {row['path'],row['path'].removesuffix('.xml')+'/Module.bsl'}}


def changed_module_paths(plan, source, target, bindings):
    """Bind edited standalone BSL paths to the same native stream owner."""
    files = {name for row in plan['operations'] for name in row.get('changed_files', ())
             if name.endswith('.bsl') and not xml_compare.opaque_companion(name)}
    if not files:
        return {}
    import object_resources

    before = object_resources.routes(source, codecs={'Module'})
    after = object_resources.routes(target, codecs={'Module'})
    return {key: (path, after[key]['path']) for path, key in bindings.items()
            if key in before and key in after and path == before[key]['path']
            and after[key]['path'] in files and before[key]['owner_id'] == after[key]['owner_id']}


def retained_external_source_functions(before, baseline_files, target_files, source_records, target, objects, rebind):
    """Prove whole function XML and source bytes still apply to this target image."""
    import bootstrap_context
    import native_collections

    result = {}
    for oid in sorted(source_records.keys() & target.keys()):
        record = source_records[oid]
        if record['kind'] != 'ExternalDataSource' or record['path'] != target[oid]['path']:
            continue
        path = record['path']
        functions = bootstrap_context.unchanged_external_functions(baseline_files[path], target_files[path], oid)
        if not functions:
            continue
        row = native_collections.describe_external_functions(before[oid], oid, functions, rebind=rebind)
        if row is not None:
            native_collections.verify_external_descriptor(oid, row, objects[oid][0])
            result[oid] = dict(path=path, **row)
    return result


def restore_external_source_functions(image, before, functions, supplied, blocks):
    import native_collections

    for oid in functions.keys()&image.keys():
        row=functions[oid]
        if oid in blocks:
            body,proof=native_collections.install_external_functions(image[oid],oid,row['members'],blocks[oid])
        else:
            original=supplied[oid] if oid in supplied else before[oid]
            body,proof=native_collections.preserve_external_functions(original,image[oid],oid,row['members'])
        if proof!=native_collections.external_function_signature(row):
            raise ExportMismatch('External data source functions changed during compilation')
        image[oid]=body


def compile_collection_removals(output, before, platform, objects, source, target, owners, removed):
    """Remove only proven stored registrations and records from the bound image."""
    import metadata_context
    import native_collections
    import repository_cache

    image=compiled_image.ImageEdits(before)
    versions=repository_cache.versions(before['versions'])
    for oid in sorted(owners):
        body=before[oid]
        kind=source[oid]['kind']
        expected=dict(metadata_context.children(objects[oid][0]))
        classes=set(expected.values())
        _,native_groups,_=native_collections.groups(body,oid,kind,platform,classes)
        if {child:cls for cls,children in native_groups.items() for child in children}!=expected:
            raise ValueError('Native child registrations differ from the source descriptor: '+oid)
        if not expected.keys() & removed:
            raise ValueError('Missing stored child to remove from '+oid)
        image[oid]=native_collections.project_members(body,oid,kind,platform,target.keys(),classes=classes)
        versions[oid]=str(uuid.uuid4())
    for oid in sorted(removed):
        for name in (oid,*repository_metadata.stream_versions(objects[oid][0])):
            if name not in image or name not in versions:
                raise ValueError('Missing native record for stored removal: '+name)
            image.discard(name)
            del versions[name]
    image['versions']=s.text_bytes([[s.atom(1),s.atom(len(versions))]+[
        atom for name,value in sorted(versions.items()) for atom in (s.atom(name,True),s.atom(value))]])
    write_cf(output,image,file_backed=True)


class Compiler:
    def __init__(self, request, *, base_free=False):
        options = request.get('compiler')
        required={'backend','executable'} if base_free else {'backend','executable','base_cf'}
        if not isinstance(options, dict) or set(options) != required or options['backend'] != 'ibcmd':
            raise ValueError('Compiler requires backend=ibcmd, executable and base_cf')
        self.executable = Path(options['executable']).resolve()
        self.base = None if base_free else Path(options['base_cf']).resolve()
        if not self.executable.is_file() or self.base is not None and not self.base.is_file():
            raise ValueError('Missing ibcmd executable or base CF')
        self.temp = None
        self.standalone_exchange = None
        self.native_file_changes = {}
        self.projected_reference_files = {}
        self.indexed_roots = {}
        self.indexed_subsystems = {}
        self.module_only_forms = {}
        self.supplied_form_records = []
        self.supplied_resource_records = []
        self.external_body_report = {}
        self.created_external_branches = {}
        self.compiled_information_index_records = []
        self.supplied_external_functions = {}
        self.compiled_external_functions = {}
        self.timeout_seconds=request.get('compiler_timeout_seconds')

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='crs-ibcmd-')
        self.work = Path(self.temp.name)
        self.images = ExitStack()
        return self

    def __exit__(self, *error):
        try:
            return self.images.__exit__(*error)
        finally:
            self.temp.cleanup()

    def execute(self, *args):
        if args[:2]==('cf','bootstrap') and len(args)>=4 and '--base-free' in args and '--platform' in args:
            import root_dynamic_settings_compilation

            result = root_dynamic_settings_compilation.bootstrap(self._bootstrap, args)
            if result is not None:
                return result
            return self._bootstrap(*args)
        return self._execute(*args)

    def _bootstrap(self, *args):
        import graphical_template_compile

        result = graphical_template_compile.bootstrap(self._execute, args)
        return self._execute(*args) if result is None else result

    @contextmanager
    def cfe_compiler_input(self, source):
        import extension_image

        source=Path(source).resolve()
        features=extension_image.read_manifest(source).required_features
        if not features:
            yield source,features
            return
        with tempfile.TemporaryDirectory(prefix='cfe-features-',dir=self.work) as folder:
            projected=Path(folder)/'compiler-input.cfe'
            extension_image.write_required_features(source,projected,())
            yield projected,features

    def compile_extension(self, source, output, platform):
        import extension_image

        with self.cfe_compiler_input(self.base) as (base,features):
            candidate=base.with_name('compiler-output.cfe') if features else output
            report=self._compile_extension_source('load',source,candidate,'--base',base,'--platform',platform)
            if features:
                extension_image.write_required_features(candidate,output,features)
                report['base']=str(self.base)
                report['output']=str(Path(output).resolve())
            return report

    def bootstrap_extension(self, source, output, platform):
        return self._compile_extension_source('bootstrap',source,output,'--platform',platform)

    def _compile_extension_source(self, operation, source, output, *arguments):
        def compile_tree(directory):
            return self._execute('cf',operation,directory,output,*arguments,
                                 normalize_configuration=False,preserve_platform=True)

        code, message = {
            'bootstrap': ('extension_compile_failed', 'compiled extension export differs in'),
            'load': ('load_failed', 'the loaded file does not export back to the edited tree'),
        }[operation]
        try:
            return compile_tree(source)
        except CompilationRejected as error:
            diagnostic = str(error)
            layout_mismatch = diagnostic.startswith('ibcmd failed: '+message)
            xdto_prefix = 'WebServices/' in diagnostic and 'undeclared XML prefix' in diagnostic
            if error.codes != {code} or not (layout_mismatch or xdto_prefix) or Path(output).exists():
                raise
            def stage(name, raw):
                if layout_mismatch and name.endswith('/Ext/Form.xml') and not name.startswith('.ibcmd/'):
                    ordered = xml_compare.stage_form_order(raw.decode('utf-8')).encode('utf-8')
                    if xml_compare.file_equal(name,raw,ordered,document_form_defaults=False):
                        return ordered
                return xml_compare.stage_metadata_layout(name, raw, xdto_types=True, child_groups=True)

            files = configuration_export.index_files(source)
            for name in files:
                if name.endswith('.xml') and not name.startswith('.ibcmd/'):
                    raw = files[name]
                    if stage(name, raw) != raw:
                        break
            else:
                raise
            from export_snapshot import write_files

            with tempfile.TemporaryDirectory(prefix='cfe-xml-layout-',dir=self.work) as directory:
                write_files(directory,files,exclusive=True,file_backed=True,transform=stage)
                return compile_tree(directory)

    def export_extension(self, source, output, platform):
        with self.cfe_compiler_input(source) as (projected,features):
            try:
                report=self._execute('cf','export',projected,output,'--platform',platform,'--fail-on-opaque',
                                     preserve_platform=True)
            except CompilationRejected as error:
                if features and error.report and Path(error.report.get('input','')).resolve()==projected:
                    error.report['input']=str(Path(source).resolve())
                raise
            if features:
                if Path(report.get('input','')).resolve()!=projected:
                    raise ValueError('ibcmd CFE export report refers to a different input')
                report['input']=str(Path(source).resolve())
            return report

    def _execute(self, *args, normalize_configuration=True, preserve_platform=False):
        if 'IBCMD_RS_LOAD_NO_VERIFY' in os.environ:
            raise ValueError('Unverified ibcmd diagnostic mode is forbidden for repository preparation')
        timeout=str(self.timeout_seconds) if self.timeout_seconds is not None else os.environ.get('CRS_COMPILER_TIMEOUT_SECONDS','240')
        if not re.fullmatch(r'[0-9]{1,5}',timeout) or not 1<=int(timeout)<=86400:
            raise ValueError('CRS_COMPILER_TIMEOUT_SECONDS must be an integer from 1 to 86400')
        ibcmd_runtime.require(self.executable)
        args=list(args)
        native_platform=str(args[args.index('--platform')+1]) if '--platform' in args else None
        fallback=None
        if '--platform' in args:
            position=args.index('--platform')+1
            # ibcmd explicitly supports release selectors. Its build catalog is
            # smaller than the set of repository server builds; retain the exact
            # version in CRS state/authentication and select only the XML release.
            version=str(args[position])
            if re.fullmatch(r'8\.(?:3\.27|5\.1)\.[0-9]+',version):
                import platform_profiles
                selector=platform_profiles.compiler_version(version)
                if preserve_platform:
                    fallback=(position,selector)
                else:
                    args[position]=selector
        try:
            result = subprocess.run([str(self.executable), *map(str, args)], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=int(timeout))
            if (fallback is not None and result.returncode==2 and not result.stdout and
                    result.stderr.startswith(
                        f"error: invalid value '{native_platform}' for '--platform <VERSION>': unknown platform build ".encode())):
                position,selector=fallback
                args[position]=selector
                result=subprocess.run([str(self.executable), *map(str,args)], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, timeout=int(timeout))
        except subprocess.TimeoutExpired:
            raise ValueError('ibcmd compilation timed out') from None
        try:
            payload = result.stdout or (result.stderr if result.returncode else b'')
            report = json.loads(payload.decode('utf-8-sig'))
        except (UnicodeError, ValueError):
            raise ValueError('ibcmd returned an invalid JSON report') from None
        if not isinstance(report, dict):
            raise ValueError('ibcmd returned an invalid JSON report')
        # module-blob-pack reports checked output metadata instead of an ok flag.
        module_pack = args[:1] == ['module-blob-pack']
        if result.returncode or report.get('ok', module_pack) is not True:
            raise CompilationRejected.from_report(report)
        if args[:2]==['cf','bootstrap'] and len(args)>=4:
            aliases=normalize_configuration_assets(args[2],args[3],native_platform)
            if aliases:report['crs_configuration_asset_aliases']=aliases
            if native_platform is not None:
                import chart_tabular_compile
                import form_layout_properties

                chart_tabular_compile.normalize_compiled(self,args[2],args[3],native_platform)
                form_layout_properties.normalize_compiled(args[2],args[3],native_platform)
        if (normalize_configuration and args[:2] in (['cf','bootstrap'],['cf','load'])
                and len(args)>=4 and native_platform is not None):
            import zero_subkonto_predefined

            base=args[args.index('--base')+1] if '--base' in args else None
            zero_subkonto_predefined.normalize_compiled(args[2],args[3],native_platform,base=base)
        return report

    def export_configuration(self, source, directory, platform, *, allow_partial=False, recover_standalone=True,
                             recover_configuration_assets=True,indexed=False):
        """Export the actual CF and recover proven assets omitted by ibcmd."""
        import root_prefix_projection

        projection = root_prefix_projection.export_body(source, platform)
        masked_xml = None
        if projection is None:
            report = self._stock_export(source, directory, platform, allow_partial=True, indexed=indexed)
        else:
            with tempfile.TemporaryDirectory(prefix='root-export-', dir=self.work) as temporary:
                projected = Path(temporary)/'source.cf'
                replace_records(source, projected, {projection.root: projection.body}, file_backed=True)
                report = self._stock_export(projected, directory, platform, allow_partial=True, indexed=indexed)
                masked_xml = root_prefix_projection.bind_export(report, source, projected, directory, projection, indexed=indexed)
                if root_prefix_projection.source_stamp(source) != projection.stamp:
                    raise ValueError('The source CF changed during Configuration export')
        import calculation_form_export
        import chart_flag_export
        import calculation_predefined_export
        import external_form_types
        import external_function_types
        import form_standard_pictures
        import projected_index_export
        import legacy_form_visual_export
        import module_asset_export
        import native_export_recovery
        import zero_subkonto_predefined
        legacy_form_visual_export.supplement(self,source,directory,platform,report,indexed=indexed,allow_partial=allow_partial)
        native_export_recovery.supplement(self,source,directory,platform,report,indexed=indexed)
        if not allow_partial and report.get('ok') is False:
            projected_index_export.supplement(source,directory,report,indexed=indexed,failed_only=True)
            if report.get('ok') is False:
                raise CompilationRejected.from_report(report)
        form_standard_pictures.supplement(source,directory,report,indexed=indexed)
        calculation_form_export.supplement(source,directory,platform,report,indexed=indexed)
        report=chart_flag_export.supplement(self,source,directory,platform,report,indexed=indexed)
        report=calculation_predefined_export.supplement(self,source,directory,platform,report,indexed=indexed)
        report=zero_subkonto_predefined.supplement(self,source,directory,platform,report,indexed=indexed)
        report=module_asset_export.supplement(source,directory,report,indexed=indexed)
        report=projected_index_export.supplement(source,directory,report,indexed=indexed)
        external_form_types.supplement(source,directory,platform,report,indexed=indexed)
        external_function_types.supplement(source,directory,report,indexed=indexed)
        if recover_configuration_assets:
            import root_asset_export
            report = root_asset_export.supplement(self,source,directory,platform,report,recover_standalone=recover_standalone)
        if indexed:
            import platform_profiles
            import root_dynamic_settings_compilation

            if platform_profiles.legacy(platform):
                key = (Path(source).resolve(), Path(directory).resolve())
                proof = root_dynamic_settings_compilation.indexed_source(source,directory,masked_xml,projection)
                if proof is not None:
                    self.indexed_roots[key] = proof
                else:
                    self.indexed_roots.pop(key,None)
        return report

    def _stock_export(self, source, directory, platform, *, allow_partial, indexed):
        indexed_subsystems={} if indexed else None
        if indexed:
            self.indexed_subsystems[Path(directory).resolve()]=indexed_subsystems
        try:
            args=('cf','export',source,directory,'--platform',platform)
            if indexed:args+=('--index',)
            report=self.execute(*args)
        except CompilationRejected as error:
            if error.report is not None:
                require_export_disk_space(error.report)
            if (error.codes!={'entry_export_failed'} or error.report is None or error.report.get('ok') is not False):
                raise
            report=error.report
            import external_form_export

            if external_form_export.recover(source,directory,platform,report,
                    allow_partial=allow_partial,compiler=self,indexed_subsystems=indexed_subsystems) is None and not allow_partial:
                raise
        return report

    def overlay_records(self, source, normalized, candidate, platform, edits):
        args = ['cf', 'overlay', normalized, candidate, '--platform', platform]
        for oid, (option, name) in sorted(edits.items()):
            args.extend((option, oid + '=' + str(source / name)))
        if os.name == 'nt':
            command = subprocess.list2cmdline([str(self.executable), *map(str, args)])
            if len(command.encode('utf-16-le')) // 2 >= 32767:
                return False
        self.execute(*args)
        prior, source_service = record_fingerprints(normalized)
        current, candidate_service = record_fingerprints(candidate)
        if (prior.keys() != current.keys() or not edits.keys() <= prior.keys()
                or any(current[name] != prior[name] for name in prior.keys() - edits.keys() - {'versions'})):
            raise ExportMismatch('Compiler overlay changed unselected native records')
        if prior['versions'] != current['versions']:
            changed = {oid for oid in edits if current[oid] != prior[oid]}
            versions = updated_record_versions(source_service['versions'], candidate_service['versions'], changed)
            verified = candidate.with_suffix('.versions.cf')
            replace_records(candidate, verified, {'versions': versions}, expected_source=current, file_backed=True)
            verified.replace(candidate)
        return True

    def compile_tree(self,source,normalized,output,before,platform,verify=None,assemble=None,*,
                     metadata_edits=None,overlay_remainder=None,verify_source=None,registers=None,
                     external_functions=None,external_function_sources=None,external_function_blocks=None,local_fallback=None,
                     indexed_form_paths=None,withheld_files=()):
        """Compile through stock ibcmd commands and verify the resulting tree."""
        self.route='overlay'
        try:
            self.load_indexed_tree(source,output,normalized,platform,indexed_form_paths)
            if verify is not None:verify(output)
        except (CompilationRejected,ExportMismatch) as overlay_error:
            reason = str(overlay_error)
            if isinstance(overlay_error,CompilationRejected) and overlay_error.codes=={'no_changes'}:
                if verify_source is None:raise
                try:
                    verify_source()
                except (CompilationRejected,ExportMismatch) as error:
                    reason += '; source verification: ' + str(error)
                else:
                    raise
            overlaid = None
            confirmed = set()
            form_modules = {}
            if metadata_edits and verify is not None:
                candidate = self.work / 'metadata-overlay.cf'
                try:
                    if self.overlay_records(source, normalized, candidate, platform, metadata_edits):
                        self.route = 'metadata-overlay'
                        if overlay_remainder is not None:
                            directory, confirmed, pending, form_paths, form_modules = overlay_remainder(candidate)
                            overlaid = candidate
                            if pending:
                                self.route = 'metadata-overlay-load'
                                candidate = self.load_overlay_remainder(
                                    directory,candidate,platform,confirmed,form_paths,form_modules=form_modules)
                        verify(candidate)
                        candidate.replace(output)
                        return
                except (CompilationRejected, ExportMismatch) as error:
                    reason += '; metadata overlay: ' + str(error)
            if local_fallback is not None:
                self.route, compile_and_verify = local_fallback
                candidate=self.work/(self.route+'.cf')
                try:
                    compile_and_verify(candidate)
                except ValueError as error:
                    reason += '; '+self.route+': '+str(error)
                else:
                    candidate.replace(output)
                    return
            clean=self.work/'bootstrap-source'
            shutil.copytree(source,clean,ignore=shutil.ignore_patterns('.ibcmd'))
            for name in withheld_files:
                (clean/name).unlink(missing_ok=True)
            for option,name in (metadata_edits or {}).values():
                if option=='--form-xml':
                    path=clean/name
                    raw=path.read_bytes()
                    staged=xml_compare.stage_form_source(name,raw)
                    if staged!=raw:path.write_bytes(staged)
            if external_functions:
                import bootstrap_context

                for row in external_functions.values():
                    path = clean / row['path']
                    path.write_bytes(bootstrap_context.without_external_functions(path.read_bytes()))
            if registers:
                import calculation_register_search

                for name,row in registers.items():
                    path=clean/name
                    raw=path.read_bytes()
                    adjusted=calculation_register_search.compiler_xml(raw,row['id'],row['name'])
                    if adjusted!=raw:path.write_bytes(adjusted)
            candidate=self.work/'bootstrap.cf'
            try:
                self.execute('cf','bootstrap',clean,candidate,'--platform',platform,'--base-free')
            except CompilationRejected as bootstrap_error:
                raise CompilationRejected(reason+'; base-free compilation: '+str(bootstrap_error)) from None
            with ExitStack() as base:
                compiled = base.enter_context(open_compiler_image(candidate))
                image=compiled_image.ImageEdits(compiled)
                if overlaid is not None:
                    approved = base.enter_context(open_compiler_image(overlaid))
                    confirmed.difference_update(external_functions or {})
                    confirmed.difference_update(form_modules)
                    for oid in confirmed:
                        image.retain(oid, approved)
                    image['versions'] = updated_record_versions(image['versions'], approved['versions'], confirmed)
                if external_functions:
                    restore_external_source_functions(image,before,external_functions,
                                                      external_function_sources or {},external_function_blocks or {})
                if image['root']!=before['root']:
                    try:same_root=root_identity(image['root'])==root_identity(before['root'])
                    except ValueError:same_root=False
                    if not same_root:raise ValueError('Base-free compiler changed CF root identity')
                # The bound source owns the service headers. The rebuilt CF
                # still has to pass whole-tree export and ownership checks.
                image.retain('root',before);image.retain('version',before)
                if assemble is not None:image=assemble(image)
                write_cf(output,image,file_backed=True)
            self.route='metadata-overlay-bootstrap' if overlaid is not None else 'bootstrap'
            if verify is not None:
                try:verify(output)
                except (CompilationRejected,ExportMismatch) as bootstrap_error:
                    raise CompilationRejected(reason+'; base-free verification: '+str(bootstrap_error)) from None

    def load_indexed_tree(self,directory,output,source,platform,form_paths):
        def load():
            from root_dynamic_settings_compilation import indexed_load

            proof = self.indexed_roots.get((Path(source).resolve(), Path(directory).resolve()))
            if not indexed_load(self._execute,directory,output,source,platform,proof):
                self.execute('cf','load',directory,output,'--base',source,'--platform',platform)

        subsystems=self.indexed_subsystems.get(Path(directory).resolve(),{})
        if form_paths or subsystems:
            from external_form_export import indexed_paths

            with indexed_paths(directory,form_paths or {},subsystems):
                load()
        else:
            load()

    def load_form_modules(self,source,output,platform,image,modules):
        """Compile selected BSL slots without sending any form layouts to ibcmd."""
        import export_coverage
        from partial_form_files import module_index,verify_module_only

        indexed=self.work/'form-module-index'
        originals={path:export_coverage._form_module(image[key]).encode('utf-8') for key,(path,_) in modules.items()}
        module_index(indexed,source,originals,{path:key for key,(path,_) in modules.items()},platform)
        for path,raw in modules.values():
            (indexed/path).write_bytes(raw)
        candidate=self.work/'form-modules-loaded.cf'
        self.execute('cf','load',indexed,candidate,'--base',source,'--platform',platform)
        prior,before=record_fingerprints(source)
        current,after=record_fingerprints(candidate)
        if prior.keys()!=current.keys() or any(prior[key]!=current[key] for key in prior.keys()-modules.keys()-{'versions'}):
            raise ExportMismatch('Form module compiler changed unselected CF records')
        for key,raw in read_records(candidate,modules).items():
            path,target=modules[key]
            verify_module_only(image[key],raw,path,target)
        changed={key for key in modules if prior[key]!=current[key]}
        versions=updated_record_versions(before['versions'],after['versions'],changed)
        if versions==after['versions']:candidate.replace(output)
        else:replace_records(candidate,output,{'versions':versions},expected_source=current,file_backed=True)

    def load_overlay_remainder(self, directory, source, platform, confirmed, form_paths=None, *, form_modules=None):
        result = self.work/'overlay-remainder.cf'
        try:
            self.load_indexed_tree(directory,result,source,platform,form_paths)
        except CompilationRejected as error:
            if 'no_changes' in error.codes:return source
            raise
        with open_compiler_image(source) as approved, open_compiler_image(result) as completed:
            form_modules=form_modules or {}
            if any(completed.get(key) != approved[key] for key in confirmed-form_modules.keys()):
                raise ExportMismatch('Compiler changed a confirmed metadata overlay body')
            if form_modules:
                from partial_form_files import verify_module_only

                for key,(path,raw) in form_modules.items():
                    if key not in completed:raise ExportMismatch('Compiler removed a confirmed form stream: '+key)
                    try:verify_module_only(approved[key],completed[key],path,raw)
                    except ValueError as error:raise ExportMismatch(str(error)) from error
        return result

    def restore_compiled_module_info(self, path, before, modules, baseline, target, platform, *,
                                     known_members=None, allow_default_wrapper=True):
        import module_commit

        with tempfile.TemporaryDirectory(prefix='compiled-modules-', dir=self.work) as temporary:
            work = Path(temporary)
            try:
                with ExitStack() as source:
                    if known_members is None:
                        read_compiled = source.enter_context(open_compiler_image(path)).get
                    else:
                        read_record = source.enter_context(open_cf_records(path,expected_names=known_members,file_backed=True))

                        def read_compiled(key):
                            return read_record(key)[1] if key in known_members else None

                    updates = module_commit.recover_modules(self, work, before, read_compiled, modules, baseline, target,
                                                             allow_default_wrapper=allow_default_wrapper)
            except module_commit.ModuleCompanionMismatch as error:
                raise ExportMismatch(str(error)) from error
            if not updates:
                return False
            repaired = work/'repaired.cf'
            edits = {key: ('--compiled-asset', blob) for key, blob in updates.items()}
            if not self.overlay_records(work, path, repaired, platform, edits):
                raise ExportMismatch('Compiler command cannot address every repaired module')
            with open_cf_records(repaired,file_backed=True) as verified:
                if any(verified(key)[1] != s.inflate(blob.read_bytes()) for key, blob in updates.items()):
                    raise ExportMismatch('CF overlay changed a verified module blob')
            repaired.replace(path)
            return True

    def stage_tree(self,request,normalized,before,source_records,baseline_files,target_files,excluded,retained_assets,
                   cleared=(),*,source=None,precompiled=(),registers=None,changed_register_paths=()):
        import calculation_register_search
        import form_standard_pictures
        import root_dynamic_settings_compilation

        registers=registers or {}
        if source is None:source=self.work/'source'
        report=self.export_configuration(normalized,source,request['platform'],indexed=True)
        recovered=report.get('recovered_external_form_paths',{}) if report else {}
        root_index = self.indexed_roots.get((Path(normalized).resolve(), Path(source).resolve()))
        keep_index_bytes = root_dynamic_settings_compilation.retain_indexed_files(root_index, target_files.get('Configuration.xml'))
        indexed_files=configuration_export.index_files(source,exclude={'.ibcmd'})
        indexed_bindings=require_complete_export(before,source_records,indexed_files)
        projected_assets={}
        target_names=target_files.keys()-set(cleared)
        precompiled=set(precompiled)
        confirmed=set()
        for name in precompiled&target_names&indexed_files.keys():
            if name in registers:
                row=registers[name]
                try:equal=calculation_register_search.matches_export(name,target_files[name],indexed_files[name],
                    before[row['id']],request['platform'],row['id'],row['name'])
                except ValueError as error:raise ExportMismatch(str(error)) from error
            else:
                equal=configuration_export.file_equal(name,target_files,indexed_files)
            if equal:confirmed.add(name)
        omitted_modules = {name: target_files[name] for name in (precompiled & target_names) - indexed_files.keys()
                           if name.endswith('/Ext/Form/Module.bsl') and target_files[name] in (b'', b'\xef\xbb\xbf')}
        if omitted_modules:
            from object_resources import restore_complete_empty_resources

            confirmed.update(restore_complete_empty_resources(
                source_records, omitted_modules, indexed_files, before, cleared={}))
        if precompiled and not confirmed:
            raise ExportMismatch('Metadata overlay did not reproduce any target declaration')
        names=(baseline_files.keys()|target_names)-{'ConfigDumpInfo.xml'}-excluded-confirmed
        space=limits.OutputSpace(source,purpose='compiler XML staging')
        # Delete obsolete spellings first for case-only renames on Windows.
        for name in sorted(names,key=lambda value:(value in target_names,value)):
            relative=Path(name)
            if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid compiler source path')
            staged=source/relative
            if name not in target_names:
                staged.unlink(missing_ok=True);continue
            if (recovered or keep_index_bytes) and name in indexed_files and configuration_export.file_equal(name,target_files,indexed_files):
                # The stock index compares bytes, including the declaration's
                # headers. Whole-file equality allows the original bytes here.
                continue
            if name in retained_assets:
                owner,key=retained_assets[name]
                if indexed_bindings.get(name)==key and not configuration_export.file_equal(
                        name,target_files,indexed_files,document_form_defaults=False):
                    projected_assets[name]=owner
                    continue
            raw=target_files[name]
            if name.endswith(form_standard_pictures.FORM_PATH):
                projected=form_standard_pictures.compiler_source(raw)
                if projected!=raw and name in indexed_files and configuration_export.file_equal(name,target_files,indexed_files):
                    continue
                raw=projected
            if name in changed_register_paths:
                row=registers[name]
                raw=calculation_register_search.compiler_xml(raw,row['id'],row['name'])
            if relative.suffix.lower() in ('.xml','.bsl','.txt') and not xml_compare.opaque_companion(name):
                text=raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
                if relative.suffix.lower()=='.xml' and staged.is_file():
                    try:text=align_xml(text,export_xml.read(staged))
                    except HeaderAlignmentMismatch:canonical(text)
                if name.endswith('/Ext/Form.xml'):
                    text=xml_compare.stage_form_order(text)
                if relative.parent==Path('WebServices') and relative.suffix.lower()=='.xml':
                    text=xml_qnames.webservice_source(text)
                raw=text.replace('\r\n','\n').replace('\n','\r\n').encode('utf-8')
                if not staged.is_file() or staged.read_bytes().startswith(b'\xef\xbb\xbf'):raw=b'\xef\xbb\xbf'+raw
            space.consume(len(raw))
            staged.parent.mkdir(parents=True,exist_ok=True);staged.write_bytes(raw)
        return source,projected_assets,indexed_files.select(projected_assets),confirmed,recovered

    def prepare(self, request, plan, changes, objects):
        self.module_only_forms={}
        if self.base is None:raise ValueError('Whole-configuration preparation requires a base CF')
        for name in ('directory','baseline_directory'):
            if request.get(name):configuration_export.require_complete_directory(request[name])
        self.object_ids = {row['object_id'] for row in changes}
        cache_source=request.get('_cache_source')
        if cache_source is not None:
            cache,generation=cache_source
            # This reader verifies the complete native versions and record hashes.
            before,request['_version_index']=self.images.enter_context(
                cache.open_preparation_source(request,objects,self.base,generation))
        else:
            before=self.images.enter_context(open_compiler_image(self.base))
            # Bind a supplied CF to the current source snapshots or stored version.
            if request.get('cached_version_source'):
                storage = request['_version_index']
                for oid, frame in serialization_context.cached_version_frames(request, objects):
                    if before.get(oid) != s.inflate(frame.data):
                        raise ValueError('Stale or foreign ibcmd base CF object: '+oid)
                    for name, packed in storage.stream_records(oid):
                        if before.get(name) != s.inflate(packed):
                            raise ValueError('Stale or foreign ibcmd base CF stream: '+name)
            else:
                for oid in plan['snapshot_ids']:
                    frame = serialization_context.complete_frame(request, oid, objects)
                    if before.get(oid) != s.inflate(frame.data):
                        raise ValueError('Stale or foreign ibcmd base CF object: ' + oid)
                # A form's owner need not itself have a changed XML file. Its current
                # definition is still required to prove the compiler's field bindings.
                forms=[row for row in changes if row['kind'].endswith('Form')]
                owners={row['_record']['parent_id'] if row.get('_new') else s.val(objects[row['object_id']][0][3]) for row in forms}&objects.keys()
                stream_owners={oid for oid in plan['snapshot_ids'] if s.val(objects[oid][0][11][0])!='0'}
                if stream_owners or forms:
                    storage=external_data.VersionIndex(serialization_context.storage(request,'Oversized version storage'))
                    request['_version_index']=storage
                    for oid,docs,body,streams in external_data.iter_native(storage,stream_owners|owners,
                            stream_filter=lambda oid,_:oid in stream_owners):
                        serialization_context.validate_metadata(docs[0],objects[oid][0],oid,'Version storage/context mismatch')
                        if oid in owners and before.get(oid)!=s.inflate(body):
                            raise ValueError('Stale or foreign ibcmd form owner CF: '+oid)
                        for name,packed in streams.items():
                            if before.get(name)!=s.inflate(packed):
                                raise ValueError('Stale or foreign ibcmd base CF stream: '+name)
        self.before=before
        root = next(oid for oid, docs in objects.items() if s.val(docs[0][3]) == s.ZERO)
        if root.encode() not in before['root']:
            raise ValueError('CF root differs from repository configuration')
        inputs=request.get('_xml_inputs')
        (_,baseline_files,source_records,_),(_,target_files,target,_)=(
            configuration_export.complete_inputs(request) if inputs is None else inputs)
        obsolete=plan.get('obsolete_template_files',{})
        target_files,target=configuration_export.without_obsolete_files(
            target_files,target,{**obsolete,**plan.get('obsolete_resource_files',{})})
        if aliases:=plan.get('equivalent_calculation_search'):
            target_files=ChainMap({path:baseline_files[path] for path in aliases},target_files)
        registers={row['path']:row for row in target.values() if row['kind']=='CalculationRegister'}
        changed_register_paths={name for op in plan['operations'] for name in op.get('changed_files',()) if name in registers}
        import calculation_link_retention
        import partial_vendor_support as vendor
        import object_resources
        import partial_compilation
        import platform_profiles
        import predefined_rebinding
        import repository_cache
        support=vendor.embedded_bindings(baseline_files,source_records)
        target_support=vendor.embedded_bindings(target_files,target)
        cleared_resources=object_resources.complete_clears(target,target_files)
        support_delta=plan.get('vendor_support_delta',{})
        topology=bool(support_delta.get('added') or support_delta.get('removed') or support_delta.get('renamed'))
        retained_renames=support_delta.get('renamed',{}).keys()-support_delta.get('changed',{}).keys()
        independent_files=support.keys()|target_support.keys() if topology else set()
        independent_records=set(support.values())|set(target_support.values()) if topology else set()
        bindings=require_complete_export(before,source_records,baseline_files)
        import reference_name_projection

        comparison,self.projected_reference_files=reference_name_projection.project_complete(
            before,bindings,source_records,target,baseline_files,target_files,plan['operations'],request['platform'])
        if self.projected_reference_files:
            layers=target_files.maps if isinstance(target_files,ChainMap) else [target_files]
            target_files=ChainMap(self.projected_reference_files,*layers)
        retention_source=ChainMap(comparison,baseline_files) if comparison else baseline_files
        import root_registration_edits

        renamed_registrations = (root_registration_edits.complete_rename_context(
            root, source_records, target, objects, retention_source, target_files) if not topology else None)
        explicit_removals=plan.get('explicit_resource_removals',{})
        if explicit_removals:
            versions=repository_cache.versions(before['versions'])
            for key,row in explicit_removals.items():
                if key not in before or versions.get(key)!=repository_metadata.compiler_uuid(row['version']):
                    raise ValueError('Removal stream differs from the verified base CF: '+row['path'])
                if any(bindings.get(name)!=key for name in row['source_files']):
                    raise ValueError('Removal files differ from native ownership: '+row['path'])
            independent_records.update(explicit_removals)
        module_paths = changed_module_paths(plan, source_records, target, bindings)
        for name,proof in obsolete.items():
            if bindings.get(proof['source'])!=proof['stream']:
                raise ValueError('Obsolete template file has no verified native source: '+name)
        value_files={name:target_files.get(name) for name in baseline_files.keys()|target_files.keys()
                     if name.endswith('/Ext/Predefined.xml') and baseline_files.get(name)!=target_files.get(name)}
        calculation_plans={oid:row for oid,row in target.items() if row['kind']==calculation_link_retention.KIND}
        calculation_routes=object_resources.routes(calculation_plans,codecs={'Predefined'})
        calculation_resources={key:row for key,row in calculation_routes.items()
                               if row['path'] in value_files and value_files[row['path']] is not None}
        legacy_platform=request['platform'] if platform_profiles.legacy(request['platform']) else None
        value_proof=predefined_rebinding.proof(source_records,target,before,target_files,source_records,
            lambda names:{name:before[name] for name in names},value_files=value_files,platform=legacy_platform) if value_files else {}
        calculation_values=value_proof.get('changes',{})
        rebound_calculations={key:calculation_routes[key] for key in value_proof.get('streams',{}).keys()&calculation_routes.keys()}
        calculation_owners=calculation_resources|rebound_calculations
        unchanged_calculations={key:row for key,row in rebound_calculations.items()
                                if configuration_export.file_equal(row['path'],baseline_files,target_files)}
        calculation_replacements=predefined_rebinding.calculation_replacements(calculation_values)
        chart_kinds={'ChartOfAccounts','ChartOfCharacteristicTypes'}
        chart_resources=object_resources.routes({oid:row for oid,row in target.items() if row['kind'] in chart_kinds},
                                               codecs={'Predefined'}) if value_proof else {}
        rebound_accounts=value_proof.get('streams',{}).keys()&chart_resources.keys()
        rebound_providers={value_proof['changes'][ref]['owner_id'] for key in rebound_accounts
                           for ref in value_proof['streams'][key]}
        rebound_resources={key:row for key,row in chart_resources.items()
                           if key in rebound_accounts or row['owner_id'] in rebound_providers}
        value_records=value_proof.get('bodies',{}).keys()|value_proof.get('streams',{}).keys()
        created_kinds={oid:target[oid]['kind'] for oid in target.keys()-source_records.keys()} if value_proof else {}
        removed=set(plan['removed_ids'])
        changed_bodies={op['object_id'] for op in plan['operations'] if op['object_id'] in source_records and op['object_id'] in target
            and target[op['object_id']]['path'] in op.get('changed_files',())}
        retired=object_resources.retired_identities({oid:source_records[oid] for oid in removed|changed_bodies},target,removed)
        rebind=retired|object_resources.rebound_identities(source_records,target,inline_owners=changed_bodies)
        external_functions = retained_external_source_functions(
            before, baseline_files, target_files, source_records, target, objects, rebind)
        standalone=standalone_exchange.prepare_configuration(
            self,before,retention_source,target_files,target,bindings,root,request['directory'],request['platform'],
            rebind=rebind,source_records=source_records)
        regular=before
        expected_files=target_files
        separate=set()
        donor=Path(request['form_cf']).resolve() if request.get('form_cf') else None
        retained_forms={};created_forms={};donor_files=set()
        retained_streams={};retained_versions={}
        managed_form_paths=changed_form_paths(plan,target,bindings)
        if donor is not None:
            import bootstrap_context
            import partial_form_files

            donor_stamp=partial_compilation.stamp(donor)
            donor_context=bootstrap_context.complete_context(target,objects)
            donor_target=dict(data=donor_context,plan=plan,files=target_files)
            edited_paths={name for op in plan['operations'] for name in op.get('changed_files',())}
            layout_keys={key for key,path in managed_form_paths.items() if path in edited_paths}
            for key in layout_keys or managed_form_paths.keys():
                path=managed_form_paths[key];oid=key.partition('.')[0]
                if path in target_files:
                    retained_forms[key]=dict(owner_id=oid,kind=target[oid]['kind'],path=path,module=path.removesuffix('.xml')+'/Module.bsl')
            created_forms=partial_form_files.supplied_created_form_routes(donor,donor_target)
            supplied=retained_forms|created_forms
            if not supplied:raise ValueError('Complete form_cf requires matching new or changed managed-form files')
            self.supplied_form_records=sorted(supplied)
            donor_files={route[name] for route in supplied.values() for name in ('path','module')}
            independent_records.update(supplied)
            if retained_forms:
                retained_streams,retained_versions=partial_form_files.read_registered_form_streams(
                    donor,donor_context,retained_forms,target_files,request['platform'],
                    lambda names:{name:before[name] for name in names},baseline_files.__getitem__)
        resource_donor=Path(request['resource_cf']).resolve() if request.get('resource_cf') else None
        import bootstrap_context
        import external_form_creation
        import external_function_compile
        import external_native_donor
        import projected_index_export
        import native_collections
        import native_form_roles

        supplied_resources={}
        created_resources={}
        index_routes=projected_index_export.routes_for_paths(target,target_files)
        prior_indexes=projected_index_export.routes_for_paths(source_records,baseline_files)
        unchanged_indexes={key for key,route in index_routes.items() if key in prior_indexes
                           and xml_compare.file_equal(route['path'],retention_source[prior_indexes[key]['path']],
                                                      target_files[route['path']])}
        if rebind and unchanged_indexes:
            index_entries={key:dict(owner_id=index_routes[key]['owner_id'])
                           for key in (unchanged_indexes & before.keys())-explicit_removals.keys()}
            rebound_indexes=object_resources.retargeted(
                source_records,target,index_entries,index_entries,lambda _:before,identities=rebind)
            unchanged_indexes.difference_update(rebound_indexes)
        changed_indexes={key:route for key,route in index_routes.items()
                         if key not in explicit_removals and key not in unchanged_indexes}
        carried_indexes={key:index_routes[key] for key in unchanged_indexes & before.keys()-explicit_removals.keys()
                         if prior_indexes[key]['path'] in comparison}
        if carried_indexes:
            versions=repository_cache.versions(before['versions'])
            donor_files.update(route['path'] for route in carried_indexes.values())
            retained_streams.update((key,before[key]) for key in carried_indexes)
            retained_versions.update((key,versions[key]) for key in carried_indexes)
        supplied_indexes=changed_indexes if resource_donor is not None else {}
        compiled_indexes=changed_indexes if resource_donor is None else {}
        function_bodies={}
        function_blocks={}
        function_targets={}
        branch_bodies={}
        branch_versions={}
        branch_members={}
        retired_roots={}
        retired_members=set()
        retired_records=set()
        provider_candidates={oid for oid in changed_bodies if target[oid]['kind']=='ExternalDataSource'}
        removal_candidates={source_records[oid]['parent_id'] for oid in removed
                            if source_records[oid]['kind'] in ('Table','Cube','DimensionTable')}&changed_bodies
        relocated={op['object_id'] for op in plan['operations'] if op.get('relocated')}
        form_moves={}
        form_owners={}
        if relocated and resource_donor is None:
            form_moves=external_form_creation.complete_form_moves(relocated,source_records,target,baseline_files,target_files)
            form_owners=external_form_creation.complete_move_owners(form_moves,relocated,plan['new_ids'],removed,
                source_records,target,baseline_files,target_files)
        source_context=target_context=None
        provider_orders={}
        if provider_candidates or form_owners or (removal_candidates and resource_donor is None):
            source_basis=bootstrap_context.complete_context(source_records,objects)
            target_basis=bootstrap_context.complete_context(target,objects)
            source_context,target_context=source_basis['objects'],target_basis['objects']
            provider_orders=external_native_donor.provider_orders(
                source_context,target_context,provider_candidates,target_files,baseline_files.get,plan['new_ids'],removed)
        projected_orders={oid for oid,(_,pure) in provider_orders.items() if pure}
        projected_owners=projected_orders|form_owners.keys()
        if removal_candidates and resource_donor is None:
            projected_owners.update(external_native_donor.projected_removal_owner_ids(
                source_context,target_context,removal_candidates,target_files,baseline_files.get,
                plan['new_ids'],removed,relocated-form_moves.keys()))
            retired_roots,retired_members=external_native_donor.branch_removals(source_context,removed,projected_owners)
            retired_records={name for oid in retired_members
                for name in (oid,*repository_metadata.stream_versions(objects[oid][0]))}
            donor_files.update(name for oid in retired_members for name in source_records[oid]['files'])
        ordered={}
        if projected_owners:
            ordered=external_native_donor.register_lifecycle(
                before,request['platform'],source_context,target_context,target_files,{},retired_roots,
                ordered=projected_owners,original=baseline_files.get)
            retained_streams.update(ordered)
            retained_versions.update((oid,str(uuid.uuid4())) for oid in ordered)
            donor_files.update(target[oid]['path'] for oid in projected_owners)
            independent_records.update(ordered)
            for oid in projected_owners:
                external_functions.pop(oid,None)
        form_moves={oid:rule for oid,rule in form_moves.items() if target[oid]['parent_id'] in projected_owners}
        if form_moves:
            headers=form_moves|{oid:rule for oid,rule in form_owners.items() if rule['properties']}
            source_versions=repository_cache.versions(before['versions'])
            moved,versions=external_form_creation.overlay_complete_headers(
                self,request['platform'],before,target_files,headers,projected=ordered,versions=retained_versions)
            layouts,layout_versions=external_form_creation.compile_moved_layouts(self,request['platform'],
                form_moves,baseline_files,target_files,source_basis,target_basis)
            kept=form_owners.keys()-ordered.keys()-moved.keys()
            retained_streams.update((oid,before[oid]) for oid in kept)
            retained_versions.update((oid,source_versions[oid]) for oid in kept)
            retained_streams.update(moved|layouts)
            retained_versions.update(versions|layout_versions)
            independent_records.update(kept|moved.keys()|layouts.keys())
            for oid in form_moves:
                donor_files.update(source_records[oid]['files'])
                donor_files.update(target[oid]['files'])
        native_forms={}
        native_form_bodies=set()
        native_form_streams=set()
        kept_registration_owners={}
        branch_root=None
        root_additions=set()
        new_plans=set(plan['new_ids'])
        default_form_rebindings={}
        retired_external_forms={source_records[oid]['path'] for oid in removed if source_records[oid]['kind']=='Form'
                                and source_records[source_records[oid]['parent_id']]['kind'] in external_native_donor.EDITABLE_KINDS}
        if any(target[oid]['path'] in retired_external_forms for oid in new_plans):
            if source_context is None:
                source_context=bootstrap_context.complete_context(source_records,objects)['objects']
                target_context=bootstrap_context.complete_context(target,objects)['objects']
            default_form_rebindings=external_native_donor.default_form_rebindings(
                source_context,target_context,target_files,new_plans,removed)
            selected_forms,retired_forms=external_form_creation.select(plan,source_records,target)
            final_registrations={(parent,target[oid]['path']):oid for oid,parent in selected_forms.items()}
            prior_registrations={(source_records[oid]['parent_id'],source_records[oid]['path']):oid
                                 for oid in retired_forms}
            replacements={prior_registrations[key]:final_registrations[key]
                          for key in prior_registrations.keys()&final_registrations.keys()}
            if replacements:
                import partial_subsystem_content

                unchanged=(source_records.keys()&target.keys())-changed_bodies-relocated
                subsystems={oid:target[oid] for oid in unchanged if target[oid]['kind']=='Subsystem'}
                original=dict(root_id=root,objects=source_context)
                created={oid:target_context[oid] for oid in replacements.values()}
                updates=partial_subsystem_content.complete_rebindings(original,self.base,request['platform'],
                    subsystems,lambda oid:dict(raw=baseline_files[source_records[oid]['path']]),created,
                    before.__getitem__,replacements)
                retained_streams.update(updates)
                retained_versions.update((oid,str(uuid.uuid4())) for oid in updates)
                independent_records.update(updates)
        for oid in sorted(changed_bodies|new_plans):
            row=target[oid]
            if row['kind']!='ExternalDataSource':continue
            path=row['path']
            original=baseline_files[source_records[oid]['path']] if oid in source_records else None
            raw=target_files[path]
            members=bootstrap_context.changed_external_function_members(original,raw,oid)
            if members:function_targets[oid]=dict(path=path,raw=raw,members=members)
        if resource_donor is not None:
            resource_stamp=partial_compilation.stamp(resource_donor)
            for key,route in calculation_resources.items():
                oid,path=route['owner_id'],route['path']
                if (oid in source_records and target[oid]['path']==source_records[oid]['path']
                        and key in before and bindings.get(path)==key and key not in explicit_removals
                        and not configuration_export.file_equal(path,baseline_files,target_files)):
                    supplied_resources[key]=route
            created_resources=calculation_link_retention.donor_creations(resource_donor,
                {key:route for key,route in calculation_resources.items() if route['owner_id'] in new_plans
                 and key==route['owner_id']+calculation_link_retention.SUFFIX})
            selected_resources=supplied_resources|created_resources|supplied_indexes
            supplied_functions={oid:row['members'] for oid,row in function_targets.items()}
            supplied_bodies={oid:target[oid]['path'] for oid in changed_bodies
                if oid in source_records and target[oid]['kind'] in external_native_donor.EDITABLE_KINDS
                and target[oid]['kind']==source_records[oid]['kind']
                and target[oid]['parent_id']==source_records[oid]['parent_id']
                and not configuration_export.file_equal(target[oid]['path'],baseline_files,target_files,
                    before_name=source_records[oid]['path'])}
            supplied_bodies.update((oid,target[oid]['path']) for oid in default_form_rebindings)
            external_new={oid for oid in new_plans
                if target[oid]['kind'] in external_native_donor.CREATION_OWNERS
                or (target[oid]['kind']=='Form' and target[oid]['parent_id'] in supplied_bodies)}
            external_forms={oid for op in plan['operations'] if (oid:=op['object_id']) in source_records
                and source_records[oid]['kind']=='Form' and source_records[oid]['parent_id'] in supplied_bodies
                and (op.get('changed_files') or op.get('relocated'))}
            removed_external=any(source_records[oid]['kind'] in ('Table','Cube') for oid in removed)
            if external_new or supplied_bodies or removed_external or provider_orders.keys()-projected_orders:
                if source_context is None:
                    source_context=bootstrap_context.complete_context(source_records,objects)['objects']
                    target_context=bootstrap_context.complete_context(target,objects)['objects']
                supplied_providers=external_native_donor.provider_bodies(
                    source_context,target_context,changed_bodies,target_files,baseline_files.get,new_plans,removed)
                supplied_bodies.update(supplied_providers)
                for oid in supplied_providers:
                    external_functions.pop(oid,None)
                external_moves={oid for oid,path in supplied_bodies.items() if path!=source_records[oid]['path']}
                kept_registration_owners=external_native_donor.retained_registration_owners(
                    source_context,target_context,supplied_bodies,target_files,baseline_files.get)
                routes=external_native_donor.existing_forms(
                    source_context,target_context,external_forms,target_files,supplied_bodies)
                native_forms,native_form_bodies,native_form_streams=external_native_donor.existing_form_records(
                    routes,target_files,baseline_files.get)
                retired_roots,retired_members=external_native_donor.branch_removals(source_context,removed,supplied_bodies)
                retired_records={name for oid in retired_members
                    for name in (oid,*repository_metadata.stream_versions(objects[oid][0]))}
                self.created_external_branches=external_native_donor.creation_owners(
                    source_context,target_context,external_new,supplied_owners=supplied_bodies)
                branch_members=external_native_donor.creation_members(
                    target_context,target_files,self.created_external_branches,new_plans)
            created_branches=self.created_external_branches
            if not (selected_resources or supplied_functions or supplied_bodies or created_branches):
                raise ValueError('resource_cf needs changed calculation data, indexes, external functions or table declarations')
            if supplied_functions:
                function_bodies=native_collections.read_external_function_donor(
                    resource_donor,root,request['platform'],supplied_functions)
                for oid,members in supplied_functions.items():
                    proof=native_collections.describe_external_functions(function_bodies[oid],oid,members)
                    if oid not in supplied_bodies:
                        external_functions[oid]=dict(path=target[oid]['path'],**proof)
                    self.supplied_external_functions[oid]=native_collections.external_function_signature(proof)
            if supplied_resources:
                streams,versions=calculation_link_retention.read_supplied_resources(
                    resource_donor,root,supplied_resources,lambda names:{name:before[name] for name in names})
                retained_streams.update(streams)
                retained_versions.update(versions)
            if supplied_indexes:
                streams,versions=projected_index_export.read_donor(
                    resource_donor,root,request['platform'],supplied_indexes,target_files)
                retained_streams.update(streams)
                retained_versions.update(versions)
            if supplied_bodies or created_branches:
                branch_help=external_native_donor.creation_help(target_context,target_files,branch_members)
                owners=set(created_branches.values())|set(retired_roots.values())
                if (owners&supplied_functions.keys())-supplied_bodies.keys():
                    raise ValueError('External function and branch edits require the complete native source body')
                if branch_members.keys() & {route['owner_id'] for route in created_forms.values()}:
                    raise ValueError('External table branch already supplies its managed forms through resource_cf')
                registrations=external_native_donor.register_lifecycle(
                    before,request['platform'],source_context,target_context,target_files,created_branches,retired_roots,
                    ordered=supplied_bodies,original=baseline_files.get)
                scope={oid:dict(parent_id=s.val(docs[0][3]),class_id=s.val(docs[0][2])) for oid,docs in objects.items()}
                scope.update((oid,target_context[oid]) for oid in branch_members)
                bodies,versions=external_native_donor.read(resource_donor,root,request['platform'],
                    supplied_bodies.keys()|created_branches.keys(),scope,lambda keys:{key:before[key] for key in keys},
                    created=branch_members,created_help=branch_help,registered=registrations,removed=retired_members,
                    removed_records=retired_records,
                    forms=native_forms,form_bodies=native_form_bodies,
                    form_streams=native_form_streams-retained_forms.keys())
                kept_records=external_native_donor.unchanged_form_records(
                    native_forms,native_form_bodies,native_form_streams)|kept_registration_owners.keys()
                if kept_records:
                    prior_versions=repository_cache.versions(before['versions'])
                    if not kept_records<=before.keys() or not kept_records<=prior_versions.keys():
                        raise ValueError('Original CF omitted an unchanged external metadata record')
                    bodies.update((key,before[key]) for key in kept_records)
                    versions.update((key,prior_versions[key]) for key in kept_records)
                retained_streams.update(bodies)
                retained_versions.update(versions)
                self.external_body_report=external_native_donor.body_report(supplied_bodies)
                donor_files.update(supplied_bodies.values())
                donor_files.update(source_records[oid]['path'] for oid in supplied_bodies)
                donor_files.update(kept_registration_owners.values())
                independent_records.update(supplied_bodies)
                if registrations or created_branches or native_forms or kept_registration_owners:
                    branch_root=registrations.pop(root,None)
                    root_additions={oid for oid,parent in created_branches.items() if parent==root}
                    branch_ids=branch_members.keys()|native_forms.keys()
                    branch_records={name:raw for name,raw in bodies.items() if name.partition('.')[0] in branch_ids}
                    native_owners=(registrations.keys()&supplied_bodies.keys())|external_moves|kept_registration_owners.keys()|{
                        source_context[oid]['parent_id'] for oid in native_forms}
                    branch_bodies=registrations|branch_records|{oid:bodies[oid] for oid in native_owners}
                    branch_versions={oid:str(uuid.uuid4()) for oid in owners-supplied_bodies.keys()}
                    branch_versions.update((name,versions[name]) for name in branch_bodies.keys()&versions.keys())
                    retained_streams.update(branch_bodies)
                    retained_versions.update(branch_versions)
                    independent_records.update(branch_bodies)
                    donor_files.update(external_native_donor.compilation_paths(target_context,branch_members.keys()|owners,
                        help_routes=branch_help))
                    donor_files.update(name for oid in retired_members for name in source_records[oid]['files'])
                    donor_files.update(name for oid in native_forms for name in source_records[oid]['files']+target[oid]['files'])
            self.supplied_resource_records=sorted(selected_resources)
            donor_files.update(route['path'] for route in selected_resources.values())
            independent_records.update(selected_resources)
            calculation_owners={key:row for key,row in calculation_owners.items() if key not in selected_resources}
        else:
            function_blocks=external_function_compile.compile_declarations(self,request['platform'],root,
                before.__getitem__,function_targets,lambda:target)
            for oid,block in function_blocks.items():
                row=function_targets[oid]
                proof=native_collections.external_function_proof(block,row['members'])
                external_functions[oid]=dict(path=row['path'],members=row['members'],**proof)
                self.compiled_external_functions[oid]=proof
            assignment_candidates={oid for oid in changed_bodies&source_records.keys()
                                   if target[oid]['kind'] in external_form_creation.OWNERS
                                   and target[oid]['path']==source_records[oid]['path']}
            if assignment_candidates:
                changed_members=configuration_export.changed_child_memberships(source_records,target)
                renamed_owners={source_records[oid]['parent_id'] for oid in relocated}
                assignment_headers={}
                for oid in assignment_candidates-changed_members-renamed_owners:
                    path=target[oid]['path']
                    changes=external_form_creation.default_assignment_changes(path,baseline_files[path],target_files[path])
                    if not changes:
                        continue
                    if source_context is None:
                        source_context=bootstrap_context.complete_context(source_records,objects)['objects']
                    kind=target[oid]['kind']
                    bindings_to_apply=external_form_creation.resolve_default_assignments(
                        source_context,oid,kind,changes['assignments'])
                    retained_streams[oid]=native_form_roles.rebind_default_forms(before[oid],kind,oid,bindings_to_apply)
                    retained_versions[oid]=str(uuid.uuid4())
                    donor_files.add(path)
                    independent_records.add(oid)
                    if changes['properties']:
                        assignment_headers[oid]=dict(path=path,properties=changes['properties'])
                if assignment_headers:
                    bodies,versions=external_form_creation.overlay_complete_headers(
                        self,request['platform'],before,target_files,assignment_headers,
                        projected=retained_streams,versions=retained_versions)
                    retained_streams.update(bodies)
                    retained_versions.update(versions)
        def subsystem_content_routes(ids,created_objects):
            if not (ids and created_objects):
                return {}
            import partial_subsystem_content

            subsystems={oid:dict(target[oid],raw=target_files[target[oid]['path']]) for oid in ids}
            original=dict(root_id=root,objects=source_context)
            if source_context is None:
                original=bootstrap_context.complete_context(source_records,objects)
            created={oid:dict(parent_id=parent,definition=target[oid],
                              class_id=configuration_export.class_id(target[oid],target))
                     for oid,parent in created_objects.items()}
            return partial_subsystem_content.routes(original,self.base,request['platform'],
                subsystems,lambda oid:dict(raw=baseline_files[source_records[oid]['path']]),{},created)

        subsystem_edits={}
        if new_plans:
            forms,_=external_form_creation.select(plan,source_records,target)
            edited_subsystems={oid for operation in plan['operations']
                if forms and (oid:=operation['object_id']) in changed_bodies and oid not in relocated
                and target[oid]['kind']=='Subsystem' and not operation.get('child_membership_changed')
                and bootstrap_context.stored_members(source_records[oid]['node'])
                    ==bootstrap_context.stored_members(target[oid]['node'])}
            subsystem_edits=subsystem_content_routes(edited_subsystems,forms)
            if subsystem_edits:
                import complete_creation

                with Compiler(request) as compiler:
                    image,_=complete_creation.compile_projection(compiler,before,request['platform'],
                        source_records,target,target_files,objects,set(),subsystem_content=subsystem_edits)
                    versions=repository_cache.versions(image['versions'])
                    retained_streams.update((oid,image[oid]) for oid in subsystem_edits)
                    retained_versions.update((oid,versions[oid]) for oid in subsystem_edits)
                independent_records.update(subsystem_edits)
                declarations={row['path'] for row in subsystem_edits.values()}
                separate.update(declarations)
                independent_files.update(declarations)
        if compiled_indexes:
            self.compiled_information_index_records=sorted(compiled_indexes)
            donor_files.update(route['path'] for route in compiled_indexes.values())
            independent_records.update(compiled_indexes)
        import form_conditional_appearance

        projected_forms, projected_form_files = form_conditional_appearance.prepare_complete_edits(
            self,request,{key:path for key,path in managed_form_paths.items()
                if key not in retained_streams and path not in donor_files},before,baseline_files,target_files,
            source_records,target,objects)
        if projected_forms:
            retained_streams.update(projected_forms)
            retained_versions.update((key,str(uuid.uuid4())) for key in projected_forms)
            donor_files.update(projected_form_files)
            independent_records.update(projected_forms)
        compiler_target_files=target_files
        if root_additions:
            root_path='Configuration.xml'
            projected=external_native_donor.without_root_registrations(
                target_files[root_path],{target[oid]['name'] for oid in root_additions})
            compiler_target_files=ChainMap({root_path:projected},target_files)
            if not xml_compare.file_equal(root_path,baseline_files[root_path],projected):
                donor_files.discard(root_path)
        separate.update(donor_files)
        independent_files.update(donor_files)
        compiler_functions={oid:row for oid,row in external_functions.items() if oid not in branch_members}
        withheld_files=donor_files-{'Configuration.xml'} if root_additions else donor_files

        def install_native_branches(image, records, versions):
            image=compiled_image.install_versioned_streams(image,records,versions,removed=retired_records)
            if branch_root is not None:
                body=external_native_donor.merge_root_registrations(
                    image[root],branch_root,root,request['platform'],root_additions)
                if body!=image[root]:
                    image=compiled_image.install_versioned_streams(image,{root:body},branch_versions)
            return image

        def install_created_forms(image, routes):
            streams,versions=partial_form_files.read_created_form_streams(
                donor,lambda names:{name:image[name] for name in names},donor_target,routes,request['platform'])
            return compiled_image.install_versioned_streams(image,streams,versions)

        def install_created_donors(image):
            if created_forms:image=install_created_forms(image,created_forms)
            if created_resources:
                streams,versions=calculation_link_retention.read_supplied_resources(
                    resource_donor,root,created_resources,lambda keys:{key:image[key] for key in keys},
                    creation_platform=request['platform'])
                image=compiled_image.install_versioned_streams(image,streams,versions)
            return image

        def finish_created(image, input_owners):
            image=install_created_donors(image)
            if input_owners:
                image=compiled_image.ImageEdits(image)
                selected={oid:external_functions[oid] for oid in input_owners}
                restore_external_source_functions(image,before,selected,function_bodies,function_blocks)
            return image

        if standalone is not None:
            self.standalone_exchange=standalone.proof
            separate.add(standalone_exchange.PATH)
            independent_files.update(separate)
            independent_records.add(standalone.key)
            regular=standalone_exchange.configure_image(before,standalone,include=False)
            if standalone.projected is not None:
                expected_files=ChainMap({standalone_exchange.PATH:standalone.projected},target_files)
        if support:
            current=repository_metadata.cached_stream_versions(objects[root][0])
            native_versions=repository_cache.versions(before['versions'])
            for key in support.values():
                if key not in current or native_versions.get(key)!=repository_metadata.compiler_uuid(current[key]):
                    raise ValueError('Source vendor support version differs from repository: '+key)
        if not (plan['new_ids'] or plan['removed_ids'] or explicit_removals
                or any(op.get('changed_files') for op in plan['operations'])):
            # Position-only changes still require a verified source, but there
            # is no XML change for cf load to compile.
            self.after=before
            self.delta=compiled_image.Delta(before,self.after,objects,target,objects)
            return
        output = self.work / 'target.cf'
        projected_assets={}
        import root_prefix_projection

        prefix = (root_prefix_projection.xml_value(target_files['Configuration.xml'], root)
                  if platform_profiles.legacy(request['platform']) else None)

        def verify_support(candidate):
            try:
                versions=repository_cache.versions(candidate['versions'])
                vendor.verify_topology(target_support,support_delta['removed'],candidate,versions)
                vendor.verify_image(candidate,target_support,target_files)
            except ValueError as error:
                raise ExportMismatch(str(error)) from error
        def verify(path, *, exported=None, subsystem_content=None):
            if (topology or standalone is not None or explicit_removals or prefix is not None
                    or calculation_owners or donor_files or renamed_registrations or retained_streams):
                replaced=path.with_suffix('.verified.cf')
                with open_compiler_image(path) as original:
                    image=original
                    if topology:
                        verify_support(image)
                        if self.route=='overlay':
                            image=assemble(image)
                            verify_support(image)
                    if standalone is not None:
                        if standalone.raw is not None:
                            standalone_exchange.verify(standalone.raw,standalone.proof)
                        image=standalone_exchange.configure_image(image,standalone,include=True)
                    if remaining:=explicit_removals.keys()&image.keys():
                        image=compiled_image.ImageEdits(image)
                        versions=repository_cache.versions(image['versions'])
                        for key in remaining:
                            image.discard(key)
                            versions.pop(key,None)
                        image['versions']=repository_cache.version_bytes(versions)
                    if prefix is not None:
                        try:
                            body=root_prefix_projection.restore_body(before[root],image[root],root,
                                                                     request['platform'],prefix)
                        except ValueError as error:
                            raise ExportMismatch(str(error)) from error
                        if body != image[root]:
                            image=compiled_image.ImageEdits(image)
                            image[root]=body
                    if calculation_owners:
                        current={key:image[key] for key in calculation_owners.keys() & image.keys()}
                        updates={key:raw for key,raw in current.items() if key not in before or raw!=before[key]}
                        try:
                            calculation_link_retention.restore_updates(updates,calculation_owners,before,
                                lambda keys:{key:before[key] for key in keys},files=target_files,
                                read_compiled=lambda keys:{key:image[key] for key in keys})
                        except ValueError as error:
                            raise ExportMismatch(str(error)) from error
                        repaired={key:raw for key,raw in updates.items() if raw!=current[key]}
                        if repaired:
                            image=compiled_image.ImageEdits(image)
                            for key,raw in repaired.items():
                                image[key]=raw
                    if created_forms or created_resources:image=install_created_donors(image)
                    if retained_streams:image=install_native_branches(image,retained_streams,retained_versions)
                    if compiled_indexes:
                        import projected_index_compile

                        try:
                            streams,versions=projected_index_compile.compile_streams(
                                self,request['platform'],root,lambda keys:{key:image[key] for key in keys},
                                compiled_indexes,target_files)
                        except ValueError as error:
                            raise ExportMismatch(str(error)) from error
                        image=compiled_image.install_versioned_streams(image,streams,versions)
                    if (renamed_registrations and image[root] != before[root]
                            and root_registration_edits.same_native_collections(
                                renamed_registrations, before[root], image[root], request['platform'])):
                        image = compiled_image.ImageEdits(image)
                        image.retain(root, before)
                        image['versions'] = updated_record_versions(image['versions'], before['versions'], {root})
                    if image is not original and image.changes_records():
                        write_cf(replaced,image,file_backed=True)
                if replaced.exists():
                    replaced.replace(path)
            if module_paths:
                self.restore_compiled_module_info(path, before, module_paths, baseline_files, target_files,
                                                  request['platform'])
            with open_compiler_image(path) as image:
                verify_image(path,image,exported=exported,subsystem_content=subsystem_content)
        def verify_image(path,image,*,exported=None,subsystem_content=None):
            if explicit_removals.keys()&image.keys():
                raise ExportMismatch('An explicitly removed resource remains in the CF')
            try:
                subsystem_content=subsystem_edits|(subsystem_content or {})
                if subsystem_content:
                    import partial_subsystem_content

                    for oid,row in subsystem_content.items():
                        if oid not in image:
                            raise ValueError('Compiler omitted a verified Subsystem declaration: '+row['path'])
                        partial_subsystem_content.verify_positions(image[oid],row['after'])
                if external_functions:
                    import native_collections

                    for oid, row in external_functions.items():
                        if oid not in image:
                            raise ValueError('Compiler omitted an external data source with verified functions')
                        native_collections.verify_external_functions(
                            image[oid], oid, row['members'], native_collections.external_function_signature(row))
                predefined_rebinding.check_retained(value_proof,objects,image,removed=removed,created=created_kinds,
                                                   platform=legacy_platform)
                for key,row in unchanged_calculations.items():
                    if key not in image or not predefined_rebinding.verify_calculation_stream_retarget(
                            before[key],image[key],row['owner_id'],calculation_replacements):
                        raise ValueError('Missing recompiled calculation links: '+key)
            except ValueError as error:
                raise ExportMismatch(str(error)) from error
            if exported is None:exported=self.work/('exported-'+self.route)
            self.export_configuration(path,exported,request['platform'],
                recover_standalone=not (standalone and standalone.proof.get('without_export')))
            expected=expected_files
            if projected_assets:
                index=compiled_graph.TypeIndex(target,image,request['platform'])
                delta=compiled_image.Delta(before,image,source_records,target,objects,target_index=index)
                expected=retained_asset_targets(expected,projected_assets,projected_files,delta)
            verify_export(expected,exported,image,standalone=self.standalone_exchange,
                cleared_resources=cleared_resources,platform=request['platform'],changed_register_paths=changed_register_paths)
        def assemble(candidate):
            if branch_bodies:
                candidate=install_native_branches(candidate,branch_bodies,branch_versions)
            index=compiled_graph.TypeIndex(target,candidate,request['platform'])
            image=retain_unchanged_objects(regular,candidate,source_records,target,objects,retention_source,target_files,
                target_index=index,independent_files=independent_files,independent_records=independent_records|value_records,
                rebind=rebind,bindings=bindings)
            if topology:
                for key in retained_renames & image.keys():
                    image.retain(key,before)
            image['versions']=reassembled_versions(before,image)
            return image
        new=set(plan['new_ids'])-branch_members.keys()
        compiler_removed=removed-retired_members
        other_changes=new or compiler_removed or any(
            set(op.get('changed_files',()))-separate for op in plan['operations'])
        import owner_presentation_changes

        presentation_edits={}
        if not (plan['new_ids'] or removed or topology or explicit_removals or donor_files
                or compiled_indexes or rebind):
            declarations=declaration_edits(plan,target)
            changed_paths={name for op in plan['operations'] for name in op.get('changed_files',())}
            if declarations and changed_paths=={name for _,name in declarations.values()}:
                for oid,(_,name) in declarations.items():
                    edit=owner_presentation_changes.plan(oid,target[oid],baseline_files[name],target_files[name])
                    if edit is None or not owner_presentation_changes.supported(before[oid],edit):
                        presentation_edits={}
                        break
                    presentation_edits[oid]=edit
        if presentation_edits:
            self.route=owner_presentation_changes.COMPILER
            entries,_=record_fingerprints(self.base)
            owner_presentation_changes.compile_cf(self,dict(root_id=root,objects=source_records),
                request['platform'],self.base,output,entries,presentation_edits)
            verify(output)
        elif (standalone is not None or explicit_removals or donor_files) and not other_changes:
            self.route=('compiled-information-indexes' if compiled_indexes else
                        'compiled-external-branch-cf' if self.created_external_branches else
                        'compiled-external-body-cf' if self.external_body_report else
                        'projected-external-registrations' if projected_owners else
                        'compiled-resource-cf' if supplied_resources or supplied_indexes else
                        'projected-form-appearance' if projected_forms else 'compiled-form-cf' if donor_files
                        else 'standalone' if standalone is not None else 'resource-removal')
            image=compiled_image.install_versioned_streams(
                regular,retained_streams,retained_versions,removed=retired_records) if retained_streams else regular
            write_cf(output,image,file_backed=True)
            verify(output)
        else:
            normalized=self.work/'base.cf'
            write_cf(normalized,regular,file_backed=True)
            unchanged=unchanged_export_owners(source_records,target,baseline_files,target_files)
            unchanged-=configuration_export.changed_child_memberships(source_records,target)
            unchanged-=value_proof.get('bodies',{}).keys()
            if value_records:
                unchanged={oid for oid in unchanged
                           if not any(bindings.get(name) in value_records for name in source_records[oid]['files'])}
            retained_assets={name:(oid,bindings[name]) for oid in unchanged for name in source_records[oid]['files']
                             if name in bindings and name not in independent_files}
            source,projected_assets,projected_files,_,recovered=self.stage_tree(request,normalized,regular,source_records,
                baseline_files,compiler_target_files,separate,retained_assets,cleared_resources,
                registers=registers,changed_register_paths=changed_register_paths)
            declarations = {oid:row for oid,row in declaration_edits(plan,target).items()
                            if row[1] not in donor_files} if not topology else {}
            changed_paths = {name for op in plan['operations'] for name in op.get('changed_files', ())} - separate
            managed_form_paths={key:path for key,path in managed_form_paths.items()
                                if key not in retained_forms and key not in projected_forms and not topology}
            layouts={key:('--form-xml',path) for key,path in managed_form_paths.items() if path in changed_paths}
            self.module_only_forms={key:(module,target_files.get(module,b'')) for key,path in managed_form_paths.items()
                                    if key not in layouts and (module:=path.removesuffix('.xml')+'/Module.bsl') in changed_paths}
            structural = bool(new or compiler_removed)

            def compile_staged(compiler, staged, base, image, records, form_paths, destination,
                               edits, changed, structure, verify_result, fallback=None, *, files=compiler_target_files):
                applied={name:key for key,(_,name) in edits.items()}
                form_modules={}
                form_sources={}
                form_files=set()
                module_updates={}
                for key,path in managed_form_paths.items():
                    module=path.removesuffix('.xml')+'/Module.bsl'
                    if module in changed and path not in changed:
                        form_files.add(module)
                        module_updates[key]=(module,target_files.get(module,b''))
                for key,(option,path) in edits.items():
                    if option=='--form-xml':
                        module=path.removesuffix('.xml')+'/Module.bsl'
                        form_files.update((path,module))
                        form_sources[key]=dict(owner_id=key.partition('.')[0],
                                               paths=tuple(name for name in (path,module) if name in target_files))
                        if module in changed:
                            form_modules[key]=(module,target_files.get(module,b''))
                remaining=bool(structure or changed-applied.keys())

                if fallback is None and not structure and (form_sources or module_updates) and changed<=form_files:
                    import complete_creation

                    def compile_forms(candidate):
                        module_base=compiler.work/'scoped-form-modules.cf' if form_sources else candidate
                        if module_updates:
                            compiler.load_form_modules(base,module_base,request['platform'],image,module_updates)
                        if not form_sources:
                            verify_result(candidate)
                            return
                        with Compiler(request) as bootstrap, ExitStack() as scoped:
                            current=scoped.enter_context(open_compiler_image(module_base)) if module_updates else image
                            rebuilt,_=complete_creation.compile_projection(bootstrap,current,request['platform'],records,target,
                                target_files,objects,set(),rebound_streams=form_sources)
                            write_cf(candidate,rebuilt,file_backed=True)
                        verify_result(candidate)

                    route='scoped-form-bootstrap' if form_sources else 'scoped-form-module-load'
                    fallback=(route,compile_forms)

                def stage_remainder(candidate):
                    with open_compiler_image(candidate) as overlaid:
                        directory, _, _, confirmed, paths = compiler.stage_tree(
                            request,candidate,overlaid,records,baseline_files,files,separate,
                            retained_assets,cleared_resources,source=compiler.work/'source-after-overlay',precompiled=applied,
                            registers=registers,changed_register_paths=changed_register_paths)
                    approved={applied[name] for name in confirmed}
                    return (directory,approved,remaining or confirmed != applied.keys(),paths,
                            {key:row for key,row in form_modules.items() if key in approved})

                compiler.compile_tree(staged,base,destination,image,request['platform'],verify_result,assemble,
                    metadata_edits=edits,overlay_remainder=stage_remainder if remaining or len(edits)>1 else None,
                    verify_source=lambda:verify_image(base,image,exported=compiler.work/'exported-source'),
                    registers=registers,external_functions=compiler_functions,external_function_sources=function_bodies,
                    external_function_blocks=function_blocks,
                    local_fallback=fallback,indexed_form_paths=form_paths,withheld_files=withheld_files)

            def compile_projected(compiler, base, records, destination, changed, owners, *,
                                  precompiled=(), structure=False, subsystem_content=None, files=compiler_target_files):
                def verify_projected(path):
                    verify(path,exported=compiler.work/('exported-'+compiler.route),subsystem_content=subsystem_content)

                with open_compiler_image(base) as image:
                    staged, _, _, confirmed, paths = compiler.stage_tree(
                        request,base,image,records,baseline_files,files,separate,retained_assets,
                        cleared_resources,precompiled=precompiled,registers=registers,
                        changed_register_paths=changed_register_paths)
                    pending = changed-confirmed
                    if pending or structure:
                        ready = owners-configuration_export.changed_child_memberships(records,target)
                        available = declaration_edits(plan,target,projected_owners=ready) | layouts
                        edits = {key:row for key,row in available.items() if row[1] in pending}
                        compile_staged(compiler,staged,base,image,records,paths,destination,edits,
                                       pending,structure,verify_projected,files=files)
                        return
                verify(base,subsystem_content=subsystem_content)
                base.replace(destination)

            local_fallback=None
            declaration_paths={name for _,name in declarations.values()}
            if recovered and declarations and not layouts and not structural and changed_paths<=declaration_paths and not rebind:
                import partial_compilation

                def scoped_declarations(candidate):
                    partial_compilation.compile_complete_declarations(
                        self,self.base,candidate,request,objects,declarations,target_files)
                    verify(candidate)
                local_fallback=('scoped-metadata-bootstrap',scoped_declarations)
            selected_calculations={key:row for key,row in calculation_resources.items()
                                   if row['path'] in changed_paths and bindings.get(row['path'])==key}
            rebound_predefined=rebound_resources|rebound_calculations
            selected_predefined=selected_calculations|rebound_predefined
            predefined_paths={row['path'] for row in selected_predefined.values()}
            changed_paths.update(row['path'] for row in rebound_predefined.values())
            scoped_owners={row['owner_id'] for row in selected_predefined.values()}
            root_path='Configuration.xml'
            properties={}
            if not topology and root_path in changed_paths and platform_profiles.legacy(request['platform']):
                properties=root_registration_edits.complete_text_properties(baseline_files[root_path],target_files[root_path])

            def compile_scoped_base(compiler, paths):
                base=self.base
                precompiled=predefined_paths&paths
                if precompiled:
                    import partial_compilation

                    base=compiler.work/'predefined-base.cf'
                    resources={key:row for key,row in selected_predefined.items() if row['path'] in precompiled}
                    partial_compilation.compile_complete_predefined_resources(
                        compiler,self.base,base,request,objects,resources,target_files)
                if properties and root_path in paths:
                    projected=compiler.work/'root-text-base.cf'
                    root_registration_edits.compile_complete_text_properties(
                        compiler,base,projected,request['platform'],root,properties)
                    base=projected
                    precompiled.add(root_path)
                return base,precompiled

            supplied_content={}
            if branch_members and not topology:
                supplied_content=subsystem_content_routes(
                    {oid for oid in new if target[oid]['kind']=='Subsystem'},branch_members)

            def compile_creations(compiler, base, records, destination, paths, owners, precompiled):
                import complete_creation

                projected=compiler.work/'created-base.cf'
                with open_compiler_image(base) as original:
                    rebound_owners=records.keys()-{root}
                    if supplied_content:
                        rebound_owners-=independent_records
                    rebound=object_resources.retargeted_metadata(records,target,rebound_owners,
                        lambda names:original,identities=rebind)
                    streams=object_resources.complete_stream_retargets(records,target,target_files,objects,original,
                        bindings,rebind,excluded=explicit_removals.keys()|compiled_indexes.keys())
                    streams={key:row for key,row in streams.items() if key not in retained_streams}
                    image,created_owners=complete_creation.compile_projection(compiler,original,request['platform'],
                        records,target,compiler_target_files,objects,new,removed=compiler_removed,rebound=rebound,
                        rebound_streams=streams,retired=retired,withheld_files=withheld_files,
                        external_functions=compiler_functions,finish_created=finish_created,subsystem_content=supplied_content)
                    if supplied_content:
                        image=install_native_branches(image,branch_bodies,branch_versions)
                    write_cf(projected,image,file_backed=True)
                records=records|{oid:target[oid] for oid in new}
                if supplied_content:
                    records={oid:row for oid,row in records.items() if oid not in retired_members}
                    records.update((oid,target[oid]) for oid in branch_members)
                precompiled.update(path for oid in new for path in target[oid]['files'])
                precompiled.update(target[oid]['path'] for oid in created_owners|rebound.keys())
                precompiled.update(path for row in streams.values() for path in row['paths'])
                compile_projected(compiler,projected,records,destination,paths,owners|created_owners,
                    precompiled=precompiled,subsystem_content=supplied_content,
                    files=target_files if supplied_content else compiler_target_files)

            if not (structural or topology or explicit_removals or rebind) and (selected_predefined or properties):
                resource_only=changed_paths==predefined_paths

                def compile_scoped_changes(candidate):
                    if resource_only:
                        base,_=compile_scoped_base(self,changed_paths)
                        verify(base)
                        base.replace(candidate)
                        return
                    with Compiler(request) as compiler:
                        base,precompiled=compile_scoped_base(compiler,changed_paths)
                        compile_projected(compiler,base,source_records,candidate,changed_paths,scoped_owners,
                                          precompiled=precompiled)

                if rebound_resources:route='scoped-subkonto-resource' if resource_only else 'scoped-subkonto-resource-compile'
                elif resource_only:route='scoped-calculation-resource'
                elif selected_calculations or rebound_calculations:route='scoped-calculation-resource-compile'
                else:route='scoped-configuration-properties'
                local_fallback=(route,compile_scoped_changes)
            if compiler_removed and not topology:
                projection=configuration_export.collection_removal_projection(
                    dict(plan,removed_ids=compiler_removed),source_records,target,baseline_files,target_files)
                if projection is not None:
                    removal_owners, residual=projection
                    residual-=separate

                    def remove_registrations(candidate):
                        if not residual and not new:
                            compile_collection_removals(candidate,regular,request['platform'],objects,
                                source_records,target,removal_owners,compiler_removed)
                            verify(candidate)
                            return
                        with Compiler(request) as compiler:
                            scoped,precompiled=compile_scoped_base(compiler,residual)
                            base=compiler.work/'projected.cf'
                            with ExitStack() as inputs:
                                before_removal=regular
                                if precompiled:
                                    before_removal=inputs.enter_context(open_compiler_image(scoped))
                                    if standalone is not None:
                                        before_removal=standalone_exchange.configure_image(before_removal,standalone,include=False)
                                compile_collection_removals(base,before_removal,request['platform'],objects,
                                    source_records,target,removal_owners,compiler_removed)
                            records={oid:source_records[oid] for oid in source_records.keys()-compiler_removed}
                            owners=removal_owners.keys()|scoped_owners
                            if new:
                                precompiled.update(target[oid]['path'] for oid in removal_owners)
                                compile_creations(compiler,base,records,candidate,residual,owners,precompiled)
                            else:
                                compile_projected(compiler,base,records,candidate,residual,owners,precompiled=precompiled)

                    if new:route='stored-collection-removal-and-creation'
                    elif residual:route='stored-collection-removal-compile'
                    else:route='stored-collection-removal'
                    local_fallback=(route,remove_registrations)

            if (new or compiler_removed) and not topology:
                if new and not (compiler_removed or explicit_removals) and (not rebind or supplied_content):
                    def create_with_scoped_changes(candidate):
                        with Compiler(request) as compiler:
                            base,precompiled=compile_scoped_base(compiler,changed_paths)
                            compile_creations(compiler,base,source_records,candidate,changed_paths,scoped_owners,precompiled)

                    local_fallback=('scoped-creation-compile',create_with_scoped_changes)

                new_forms, replaced_forms = external_form_creation.select(dict(plan,new_ids=new), source_records, target)
                assignments = dict(default_form_rebindings) if resource_donor is None else {}
                owner_headers = {}
                if resource_donor is None:
                    retired_forms = {}
                    for oid in compiler_removed-replaced_forms:
                        row=source_records[oid]
                        parent=row['parent_id']
                        if (row['kind']=='Form' and row['node'].findtext(configuration_export.Q+'Properties/'+
                                configuration_export.Q+'FormType')=='Managed'
                                and parent in target and source_records[parent]['kind'] in external_form_creation.OWNERS
                                and source_records[parent]['path']==target[parent]['path']):
                            retired_forms[oid]=parent
                    for owner in sorted(set(new_forms.values())|set(retired_forms.values())):
                        path=target[owner]['path']
                        edit=external_form_creation.default_assignment_changes(
                            path,baseline_files[path],target_files[path],allow_form_changes=True)
                        if not edit:
                            continue
                        if source_context is None:
                            source_context=bootstrap_context.complete_context(source_records,objects)['objects']
                        if target_context is None:
                            target_context=bootstrap_context.complete_context(target,objects)['objects']
                        changes=external_form_creation.resolve_default_assignments(
                            source_context,owner,target[owner]['kind'],edit['assignments'],target=target_context)
                        assignments.setdefault(owner,{}).update(changes)
                        if edit['properties']:
                            owner_headers[owner]=dict(path=path,properties=edit['properties'])
                        replaced_forms.update(oid for oid,parent in retired_forms.items() if parent==owner)
                if new_forms or replaced_forms:
                    def compile_external_forms(candidate):
                        records = {oid: source_records[oid] for oid in source_records.keys()-replaced_forms}
                        records.update((oid, target[oid]) for oid in new_forms)
                        owners = set(new_forms.values())|{source_records[oid]['parent_id'] for oid in replaced_forms}
                        projected_paths = {name for oid in new_forms.keys() | owners for name in target[oid]['files']}
                        compiled_ids = set(new_forms)
                        content={}
                        with Compiler(request) as compiler:
                            base = compiler.work/'external-form-base.cf'
                            supplied_external={key:row for key,row in created_forms.items() if row['owner_id'] in new_forms}
                            image = external_form_creation.compile_projection(
                                compiler, regular, request['platform'], root, source_records, target,
                                target_files, objects, new_forms, replaced_forms,
                                supplied_form_ids={row['owner_id'] for row in supplied_external.values()},
                                default_rebindings=assignments,owner_headers=owner_headers)
                            if supplied_external:image=install_created_forms(image,supplied_external)
                            subsystem_ids={oid for oid,row in target.items()
                                           if row['kind']=='Subsystem' and row['path'] in changed_paths}
                            content=subsystem_content_routes(subsystem_ids,new_forms)
                            if content:
                                import complete_creation

                                selected=new&content.keys()
                                image,parents=complete_creation.compile_projection(compiler,image,request['platform'],
                                    records,target,compiler_target_files,objects,selected,subsystem_content=content)
                                records.update((oid,target[oid]) for oid in selected)
                                projected_paths.update(path for oid in selected for path in target[oid]['files'])
                                projected_paths.update(row['path'] for row in content.values())
                                projected_paths.update(target[oid]['path'] for oid in parents)
                                compiled_ids.update(selected)
                                owners.update(parents)
                            write_cf(base, image, file_backed=True)
                            compile_projected(compiler,base,records,candidate,changed_paths,owners,
                                precompiled=projected_paths,structure=bool(new-compiled_ids or compiler_removed-replaced_forms),
                                subsystem_content=content)

                    route='external-form-creation' if new_forms else 'external-form-removal'
                    local_fallback = (route, compile_external_forms)

            compile_staged(self,source,normalized,regular,source_records,recovered,output,declarations|layouts,
                changed_paths,structural,verify,local_fallback)
        if donor is not None and partial_compilation.stamp(donor)!=donor_stamp:
            raise ValueError('form_cf changed during complete compilation')
        if resource_donor is not None and partial_compilation.stamp(resource_donor)!=resource_stamp:
            raise ValueError('resource_cf changed during complete compilation')
        self.after = compiled_image.ImageEdits(self.images.enter_context(open_compiler_image(output)))
        for name,key in support.items():
            if target_support.get(name)==key and target_files.get(name)==baseline_files[name]:
                self.after.retain(key,before)
        index=compiled_graph.TypeIndex(target,self.after,request['platform'])
        self.delta=compiled_image.Delta(before,self.after,objects,target,objects,target_index=index)
        self.object_ids.update(self.delta.objects)
        import object_changes
        changed={key for row in self.delta.objects.values() if row.operation=='change' for key in row.changed_streams}
        changed.update(oid for oid,row in self.delta.objects.items() if row.operation=='change' and row.body_changed)
        paths={record['path']:oid for oid,record in target.items() if oid in source_records}
        paths.update(bindings)
        self.native_file_changes=object_changes.native_file_changes(paths,changed,
            lambda name:name in baseline_files and name in target_files and configuration_export.file_equal(name,baseline_files,target_files))

    def content(self, request, change, objects):
        oid = change['object_id']
        if oid not in self.object_ids:
            raise ValueError('ibcmd backend does not yet support implicit dependent-object changes: ' + oid)
        module=self.module_only_forms.get(oid+'.0')
        return compiled_metadata.content(request,change,objects,self.before,self.after,form_module_edit=module)
