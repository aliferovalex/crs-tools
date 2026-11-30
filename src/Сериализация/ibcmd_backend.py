"""Required ibcmd-rs compilation with independent repository metadata checks.

Repository identities, dependencies and versions remain owned by CRS. The
compiler supplies only verified bodies/streams before the single final pack.
"""
import base64
from contextlib import contextmanager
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
from xml.etree import ElementTree as E

import compiled_image
import compiled_graph
import external_data
import xml_compare
import native_metadata as s
import export_xml
import serialization_context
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


class ExportMismatch(ValueError):
    """The compiler reported success but did not preserve the full target."""


def unchanged_export_owners(source_records,target_records,baseline_files,target_files,excluded=()):
    ignored=set(excluded)
    unchanged=set()
    for oid in source_records.keys() & target_records.keys():
        left=source_records[oid];right=target_records[oid];files=set(left['files'])-ignored
        if (left['path']==right['path'] and files==set(right['files'])-ignored
                and all(xml_compare.file_equal(name,baseline_files[name],target_files[name]) for name in files)):
            unchanged.add(oid)
    return unchanged


def retain_unchanged_objects(before,candidate,source_records,target_records,objects,baseline_files,target_files,
                             *,target_index=None,independent_files=(),independent_records=(),retired=(),bindings=None):
    """Keep source native records for owners whose complete export is unchanged.

    A base-free build may normalize unrelated native objects. Select by the
    complete owned file set, never by application properties or native slots.
    The assembled image must still pass the mandatory whole-tree export check.
    """
    unchanged=unchanged_export_owners(source_records,target_records,baseline_files,target_files,independent_files)
    delta=compiled_image.Delta(before,candidate,source_records,target_records,objects,target_index=target_index)
    rebuild=configuration_export.changed_child_memberships(source_records,target_records)
    if retired:
        import object_resources

        def read_source(names):return {name:before[name] for name in names}

        entries={key:dict(owner_id=delta.records[key]) for key in (bindings or {}).values()
                 if key in before and key not in independent_records and delta.records[key] in unchanged}
        rebuild.update(object_resources.retargeted_metadata(source_records,target_records,unchanged,read_source,retired=retired))
        rebuild.update(object_resources.retargeted(source_records,target_records,entries,entries,read_source,retired=retired))
    result=dict(candidate)
    for name,owner in delta.records.items():
        if owner not in unchanged or name in independent_records or name in rebuild:continue
        if name in before:result[name]=before[name]
        else:result.pop(name,None)
    module_paths={key:path for path,key in (bindings or {}).items()
        if path.endswith('.bsl') and key in before and key in result
        and key not in independent_records and key not in rebuild and before[key]!=result[key]}
    if module_paths:
        import object_resources
        owners={delta.records[key] for key in module_paths}
        routes=object_resources.routes({oid:target_records[oid] for oid in owners},codecs={'Module'})
        for key,old_path in module_paths.items():
            route=routes.get(key)
            if route is None or route['owner_id']!=delta.records[key]:continue
            path=route['path']
            if (path in target_files and xml_compare.file_equal(path,baseline_files[old_path],target_files[path])
                    and object_resources.source_values_equal(route,before[key],result[key])):
                result[key]=before[key]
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
        replace_records(candidate,target,updates,aliases,expected_source=names)
        os.replace(target,candidate)
    return aliases


def record_fingerprints(path):
    """Hash packed members incrementally; decode only three service records.

    The cached source is a complete single primary container. Physical headers
    may move on overlay; untouched compressed contents must remain identical.
    """
    path=Path(path);before=path.stat()
    if not 0<before.st_size<=limits.get('cf_bytes',MAX_CF_BYTES):raise ValueError('Missing or oversized CF')
    entries={};service={}
    with path.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as source:
        offset=primary_container_offset(source);container=cf_container.detect_format(source,offset);container.read(source,offset)
        for name,item in container.files.items():
            digest=hashlib.sha256();parts=[];size=0
            for part in item.data:
                size+=len(part);digest.update(part)
                if name in compiled_image.SERVICE_RECORDS:
                    if size>limits.get('record_bytes',s.MAX_BYTES):raise ValueError('Oversized CF service record')
                    parts.append(part)
            entries[name]=dict(bytes=size,sha256=digest.hexdigest())
            if name in compiled_image.SERVICE_RECORDS:
                packed=b''.join(parts)
                try:service[name]=s.inflate(packed)
                except (ValueError,zlib.error):service[name]=packed
    if set(service)!=compiled_image.SERVICE_RECORDS:raise ValueError('Incomplete CF service records')
    after=path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
        raise ValueError('CF changed while hashing records')
    return entries,service


def read_fragment(path):
    """An explicit compiler fragment is not a complete configuration image."""
    return read_container_image(path, {'versions'})


@contextmanager
def open_cf_records(path, *, expected_names=None):
    """Read packed and decoded members through one primary CF index."""
    path = Path(path)
    before = path.stat()
    fingerprint = (before.st_size, before.st_mtime_ns, before.st_ino)
    if not 0 < before.st_size <= limits.get('cf_bytes', MAX_CF_BYTES):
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
        if not compiled_image.SERVICE_RECORDS <= names:
            raise ValueError('Selected CF records are absent from complete primary container')
        total = 0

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
                if name not in compiled_image.SERVICE_RECORDS:
                    raise ValueError('Invalid compressed selected CF record: '+name) from None
                raw = packed
            total += len(raw)
            if total > limits.get('image_bytes', MAX_IMAGE_BYTES):
                raise ValueError('Oversized selected CF image')
            return packed, raw

        yield read
    after = path.stat()
    if (after.st_size, after.st_mtime_ns, after.st_ino) != fingerprint:
        raise ValueError('CF changed while reading selected records')


def read_records(path, names, *, expected_names=None):
    """Decode explicitly selected members of a cached complete primary CF."""
    with open_cf_records(path, expected_names=expected_names) as read:
        return {name: read(name)[1] for name in sorted(set(names))}


def replace_records(source_path,target_path,updates,removed=(),*,expected_source=None):
    """Copy packed untouched CF members; encode and verify only replacements.

    Temporary members live on disk. No unchanged application record is decoded
    or materialized as a complete in-memory compressed payload.
    """
    source_path=Path(source_path).resolve();target_path=Path(target_path);removed=set(removed)
    if target_path.exists() or target_path.is_symlink() or target_path.resolve()==source_path:
        raise ValueError('CF replacement output must be new and separate')
    if set(updates)&removed:raise ValueError('CF record cannot be both replaced and removed')
    if any(not isinstance(name,str) or not name or '\0' in name for name in set(updates)|removed):raise ValueError('Invalid CF replacement name')
    if any(not isinstance(raw,bytes) or len(raw)>limits.get('record_bytes',s.MAX_BYTES) for raw in updates.values()):
        raise ValueError('Invalid or oversized CF replacement record')
    if sum(map(len,updates.values()))>limits.get('image_bytes',MAX_IMAGE_BYTES):raise ValueError('Oversized CF replacements')
    before=source_path.stat()
    if not 0<before.st_size<=limits.get('cf_bytes',MAX_CF_BYTES):raise ValueError('Missing or oversized CF')
    expected={}
    with source_path.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as incoming:
        offset=primary_container_offset(incoming);container=cf_container.detect_format(incoming,offset);container.read(incoming,offset)
        if expected_source is not None and set(expected_source)!=set(container.files):raise ValueError('Source packed CF inventory changed')
        if not removed<=container.files.keys():raise ValueError('Cannot remove an absent CF record')
        names=sorted((container.files.keys()|updates.keys())-removed)
        if not compiled_image.SERVICE_RECORDS<=set(names):raise ValueError('CF replacement lost service records')
        upper_bound=1024+sum((len(updates[name])+len(updates[name])//100 if name in updates else container.files[name].size)+2048+len(name.encode('utf-16-le')) for name in names)
        wide=upper_bound>=FORMAT15_OFFSET_LIMIT
        with target_path.open('xb') as output:
            writer=(cf_container.Container64 if wide else cf_container.Container)()
            if wide:output.write(format16_preamble())
            writer.file=_OffsetWriter(output,FORMAT16_BASE_OFFSET) if wide else output
            writer.write_header(len(names))
            for name in names:
                with tempfile.TemporaryFile() as member:
                    if name in updates:_deflate_to_file(member,updates[name])
                    else:
                        count=0
                        for chunk in container.files[name].data:member.write(chunk);count+=len(chunk)
                        if count!=container.files[name].size:raise ValueError('Source CF member size changed')
                    checksum=hashlib.sha256();member.seek(0);size=0
                    while True:
                        chunk=member.read(CF_IO_CHUNK_BYTES)
                        if not chunk:break
                        checksum.update(chunk);size+=len(chunk)
                    expected[name]=dict(bytes=size,sha256=checksum.hexdigest())
                    if name not in updates and expected_source is not None and expected[name]!=expected_source[name]:
                        raise ValueError('Source packed CF record changed: '+name)
                    member.seek(0);writer.add_file(member,name,False)
                output.seek(0,2)
                if output.tell()>limits.get('cf_bytes',MAX_CF_BYTES):raise ValueError('Oversized replacement CF')
            writer.write_table_off_content()
    after=source_path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):raise ValueError('Source CF changed during replacement')
    actual,_=record_fingerprints(target_path)
    if actual!=expected:raise ValueError('CF replacement changed packed contents')
    decoded=read_records(target_path,updates)
    if decoded!=updates:raise ValueError('CF replacement changed decoded contents')
    return expected


def read_container_image(path, required):
    """Read the effective image, without mixing compatibility-container roots."""
    path = Path(path)
    if not path.is_file() or not 0 < path.stat().st_size <= limits.get('cf_bytes',MAX_CF_BYTES):
        raise ValueError('Missing or oversized ibcmd base/result CF')
    result = {}
    with path.open('rb') as source:
        offset = primary_container_offset(source)
        for _ in range(2):
            if offset >= path.stat().st_size:
                break
            source.seek(offset)
            header = source.read(20)
            if header[:4] != bytes.fromhex('ffffff7f'):
                # Format16 starts with a free-block *offset*, not a fixed magic.
                valid = len(header) == 20
                if valid:
                    _, block, count, reserved = struct.unpack('<Qiii', header)
                    valid = 0 < block <= 65536 and block & (block - 1) == 0 and count >= 0 and reserved == 0
                if not valid:
                    if result:
                        break
                    raise ValueError('Unsupported CF container header')
            container = cf_container.detect_format(source, offset)
            try:
                container.read(source, offset)
            except (BufferError, EOFError, OverflowError) as error:
                raise ValueError('Invalid CF container: ' + str(error)) from None
            image = {}
            total = 0
            for name, item in container.files.items():
                packed = b''.join(item.data)
                try:
                    raw = s.inflate(packed)
                except (ValueError, zlib.error):
                    if name not in ('root', 'version', 'versions'):
                        raise ValueError('Invalid compressed CF member: ' + name) from None
                    raw = packed
                total += len(raw)
                if total > limits.get('image_bytes',MAX_IMAGE_BYTES):
                    raise ValueError('Oversized decoded CF image')
                image[name] = raw
            if not container.size or not required <= set(image):
                raise ValueError('Incomplete CF configuration image')
            result = image
            offset += container.size
    return result


def write_cf(path, members):
    return write_container_image(path, members, {'root','version','versions'})


def write_fragment(path, members):
    return write_container_image(path, members, {'versions'})


def _deflate_to_file(output,raw):
    encoder=zlib.compressobj(wbits=-15)
    view=memoryview(raw)
    for start in range(0,len(view),CF_IO_CHUNK_BYTES):
        output.write(encoder.compress(view[start:start+CF_IO_CHUNK_BYTES]))
    output.write(encoder.flush())


def write_container_image(path, members, required):
    """Normalize effective records, using 64-bit offsets for large images."""
    if not required<=set(members):raise ValueError('Incomplete CF configuration image')
    if sum(map(len,members.values()))>limits.get('image_bytes',MAX_IMAGE_BYTES):raise ValueError('Oversized decoded CF image')
    with Path(path).open('w+b') as output:
        # Bound deflate expansion plus per-record descriptions, padding and TOC.
        # Choose before writing: Format15 stores signed 32-bit file offsets.
        upper_bound=1024+sum(len(raw)+len(raw)//100+2048+len(name.encode('utf-16-le')) for name,raw in members.items())
        wide=upper_bound>=FORMAT15_OFFSET_LIMIT
        writer = (cf_container.Container64 if wide else cf_container.Container)()
        if wide:output.write(format16_preamble())
        writer.file = _OffsetWriter(output,FORMAT16_BASE_OFFSET) if wide else output
        writer.write_header(len(members))
        for name, raw in members.items():
            with tempfile.TemporaryFile() as item:
                _deflate_to_file(item,raw)
                item.seek(0)
                writer.add_file(item, name, False)
            output.seek(0,2)
            if output.tell()>limits.get('cf_bytes',MAX_CF_BYTES):raise ValueError('Oversized ibcmd result CF')
        writer.write_table_off_content()
    if Path(path).stat().st_size>limits.get('cf_bytes',MAX_CF_BYTES):raise ValueError('Oversized ibcmd result CF')
    # Compare one record at a time; a second complete decoded image can exhaust
    # memory during the first initialization of a large repository.
    with Path(path).open('rb') as source:
        offset=primary_container_offset(source)
        container=cf_container.detect_format(source,offset);container.read(source,offset)
        if set(container.files)!=set(members):raise ValueError('CF normalization changed member set')
        for name,item in container.files.items():
            if s.inflate(b''.join(item.data))!=members[name]:raise ValueError('CF normalization changed decoded contents')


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


def verify_export(target_files,exported,image=None,*,standalone=None,cleared_resources=None):
    """A whole target tree cannot gain or lose an unrequested companion."""
    _,actual_files,records,_=configuration_export.inventory(exported)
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
    for name in sorted(expected_names):
        if not xml_compare.file_equal(name,target_files[name],actual_files[name]):
            raise ExportMismatch('ibcmd output differs from target XML/file: '+name)


def retained_asset_targets(target_files,projected_assets,delta):
    for name,(owner,_) in projected_assets.items():
        if owner in delta.objects:
            raise ExportMismatch('Compiler changed native records of an unchanged asset owner: '+name)
    return {**target_files,**{name:raw for name,(_,raw) in projected_assets.items()}}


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
        self.timeout_seconds=request.get('compiler_timeout_seconds')

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='crs-ibcmd-')
        self.work = Path(self.temp.name)
        return self

    def __exit__(self, *_):
        self.temp.cleanup()

    def execute(self, *args):
        if 'IBCMD_RS_LOAD_NO_VERIFY' in os.environ:
            raise ValueError('Unverified ibcmd diagnostic mode is forbidden for repository preparation')
        timeout=str(self.timeout_seconds) if self.timeout_seconds is not None else os.environ.get('CRS_COMPILER_TIMEOUT_SECONDS','240')
        if not re.fullmatch(r'[0-9]{1,5}',timeout) or not 1<=int(timeout)<=86400:
            raise ValueError('CRS_COMPILER_TIMEOUT_SECONDS must be an integer from 1 to 86400')
        args=list(args)
        native_platform=str(args[args.index('--platform')+1]) if '--platform' in args else None
        if '--platform' in args:
            position=args.index('--platform')+1
            # ibcmd explicitly supports release selectors. Its build catalog is
            # smaller than the set of repository server builds; retain the exact
            # version in CRS state/authentication and select only the XML release.
            version=str(args[position])
            if re.fullmatch(r'8\.(?:3\.27|5\.1)\.[0-9]+',version):
                import platform_profiles
                args[position]=platform_profiles.compiler_version(version)
        try:
            result = subprocess.run([str(self.executable), *map(str, args)], stdout=subprocess.PIPE,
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
        if result.returncode or report.get('ok') is not True:
            messages = '; '.join(str(row.get('message', row)) for row in report.get('errors', []))
            raise CompilationRejected('ibcmd failed: ' + messages[:2000],
                                      [row.get('code') for row in report.get('errors',[]) if isinstance(row,dict)],report)
        if args[:2]==['cf','bootstrap'] and len(args)>=4:
            aliases=normalize_configuration_assets(args[2],args[3],native_platform)
            if aliases:report['crs_configuration_asset_aliases']=aliases
        return report

    def export_configuration(self, source, directory, platform, *, allow_partial=False, recover_standalone=True,
                             recover_configuration_assets=True,indexed=False):
        """Export the actual CF and recover root assets that need module discovery."""
        try:
            args=('cf','export',source,directory,'--platform',platform)
            if indexed:args+=('--index',)
            report=self.execute(*args)
        except CompilationRejected as error:
            if (not allow_partial or error.codes!={'entry_export_failed'} or error.report is None
                    or error.report.get('ok') is not False):
                raise
            report=error.report
        if recover_configuration_assets:
            import root_asset_export
            return root_asset_export.supplement(self,source,directory,platform,report,recover_standalone=recover_standalone)
        return report

    def compile_tree(self,source,normalized,output,before,platform,verify=None,assemble=None):
        """Both routes use ibcmd; neither writes application properties here."""
        self.route='overlay'
        try:
            self.execute('cf','load',source,output,'--base',normalized,'--platform',platform)
            if verify is not None:verify(output)
        except (CompilationRejected,ExportMismatch) as overlay_error:
            if isinstance(overlay_error,CompilationRejected) and 'no_changes' in overlay_error.codes:raise
            clean=self.work/'bootstrap-source'
            shutil.copytree(source,clean,ignore=shutil.ignore_patterns('.ibcmd'))
            candidate=self.work/'bootstrap.cf'
            try:
                self.execute('cf','bootstrap',clean,candidate,'--platform',platform,'--base-free')
            except CompilationRejected as bootstrap_error:
                raise CompilationRejected(str(overlay_error)+'; base-free compilation: '+str(bootstrap_error)) from None
            image=read_cf(candidate)
            if image['root']!=before['root']:
                try:same_root=root_identity(image['root'])==root_identity(before['root'])
                except ValueError:same_root=False
                if not same_root:raise ValueError('Base-free compiler changed CF root identity')
            # Container service headers belong to the bound source CF. The
            # native contents below still pass the whole-tree reverse check,
            # delta ownership and repository identity/dependency validation.
            image['root']=before['root'];image['version']=before['version']
            if assemble is not None:image=assemble(image)
            write_cf(output,image)
            self.route='bootstrap'
            if verify is not None:
                try:verify(output)
                except (CompilationRejected,ExportMismatch) as bootstrap_error:
                    raise CompilationRejected(str(overlay_error)+'; base-free verification: '+str(bootstrap_error)) from None

    def stage_tree(self,request,normalized,before,source_records,baseline_files,target_files,excluded,retained_assets):
        source=self.work/'source'
        self.export_configuration(normalized,source,request['platform'],indexed=True)
        indexed_files={path.relative_to(source).as_posix():path.read_bytes() for path in source.rglob('*')
            if path.is_file() and '.ibcmd' not in path.relative_to(source).parts}
        indexed_bindings=require_complete_export(before,source_records,indexed_files)
        projected_assets={}
        names=(baseline_files.keys()|target_files.keys())-{'ConfigDumpInfo.xml'}-excluded
        # Delete obsolete spellings first for case-only renames on Windows.
        for name in sorted(names,key=lambda value:(value in target_files,value)):
            relative=Path(name)
            if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid compiler source path')
            staged=source/relative
            if name not in target_files:
                staged.unlink(missing_ok=True);continue
            if name in retained_assets:
                owner,key=retained_assets[name]
                if indexed_bindings.get(name)==key and not xml_compare.file_equal(
                        name,target_files[name],indexed_files[name],document_form_defaults=False):
                    projected_assets[name]=(owner,indexed_files[name])
                    continue
            actual=Path(request['directory'])/relative
            raw=actual.read_bytes()
            if relative.suffix.lower() in ('.xml','.bsl','.txt'):
                text=export_xml.read(actual)
                if relative.suffix.lower()=='.xml' and staged.is_file():
                    try:text=align_xml(text,export_xml.read(staged))
                    except HeaderAlignmentMismatch:canonical(text)
                if name.endswith('/Ext/Form.xml'):
                    text=xml_compare.stage_form_order(text)
                raw=text.replace('\r\n','\n').replace('\n','\r\n').encode('utf-8')
                if not staged.is_file() or staged.read_bytes().startswith(b'\xef\xbb\xbf'):raw=b'\xef\xbb\xbf'+raw
            staged.parent.mkdir(parents=True,exist_ok=True);staged.write_bytes(raw)
        return source,projected_assets

    def prepare(self, request, plan, changes, objects):
        if self.base is None:raise ValueError('Whole-configuration preparation requires a base CF')
        for name in ('directory','baseline_directory'):
            if request.get(name):configuration_export.require_complete_directory(request[name])
        self.object_ids = {row['object_id'] for row in changes}
        before = read_cf(self.base)
        self.before = before
        # A CF has no repository versions: bind its actual data to current
        # source data before running the compiler.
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
        root = next(oid for oid, docs in objects.items() if s.val(docs[0][3]) == s.ZERO)
        if root.encode() not in before['root']:
            raise ValueError('CF root differs from repository configuration')
        _,target_files,target,_=configuration_export.inventory(request['directory'])
        _,baseline_files,source_records,_=configuration_export.inventory(request['baseline_directory'])
        import partial_vendor_support as vendor
        import object_resources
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
        value_files={name:target_files.get(name) for name in baseline_files.keys()|target_files.keys()
                     if name.endswith('/Ext/Predefined.xml') and baseline_files.get(name)!=target_files.get(name)}
        value_proof=predefined_rebinding.proof(source_records,target,before,target_files,source_records,
            lambda names:{name:before[name] for name in names},value_files=value_files) if value_files else {}
        value_records=value_proof.get('bodies',{}).keys()|value_proof.get('streams',{}).keys()
        removed=set(plan['removed_ids'])
        changed_bodies={op['object_id'] for op in plan['operations'] if op['object_id'] in source_records and op['object_id'] in target
            and target[op['object_id']]['path'] in op.get('changed_files',())}
        retired=object_resources.retired_identities({oid:source_records[oid] for oid in removed|changed_bodies},target,removed)
        standalone=standalone_exchange.prepare_configuration(
            self,before,baseline_files,target_files,target,bindings,root,request['directory'],request['platform'],
            retired=retired,source_records=source_records)
        regular=before
        expected_files=target_files
        separate=set()
        if standalone is not None:
            self.standalone_exchange=standalone.proof
            separate.add(standalone_exchange.PATH)
            independent_files.update(separate)
            independent_records.add(standalone.key)
            regular=standalone_exchange.configure_image(before,standalone,include=False)
            if standalone.projected is not None:
                expected_files={**target_files,standalone_exchange.PATH:standalone.projected}
        if support:
            current=serialization_context.external_versions(objects[root][0][11])
            native_versions=repository_cache.versions(before['versions'])
            for key in support.values():
                if key not in current or native_versions.get(key)!=current[key]:
                    raise ValueError('Source vendor support version differs from repository: '+key)
        if not plan['new_ids'] and not plan['removed_ids'] and not any(op.get('changed_files') for op in plan['operations']):
            # Position-only changes still require a verified source, but there
            # is no XML change for cf load to compile.
            self.after=dict(before)
            self.delta=compiled_image.Delta(before,self.after,objects,target,objects)
            return
        output = self.work / 'target.cf'
        projected_assets={}
        def verify_support(candidate):
            try:
                versions=repository_cache.versions(candidate['versions'])
                vendor.verify_topology(target_support,support_delta['removed'],candidate,versions)
                vendor.verify_image(candidate,target_support,target_files)
            except ValueError as error:
                raise ExportMismatch(str(error)) from error
        def verify(path):
            image=read_cf(path)
            if topology:
                verify_support(image)
                if self.route=='overlay':
                    preserved=assemble(image)
                    if preserved!=image:
                        write_cf(path,preserved);image=preserved
                    verify_support(image)
            if standalone is not None:
                if standalone.raw is not None:
                    standalone_exchange.verify(standalone.raw,standalone.proof)
                replacement=standalone_exchange.configure_image(image,standalone,include=True)
                if replacement is not image:
                    write_cf(path,replacement);image=replacement
            try:
                predefined_rebinding.check_retained(value_proof,objects,image,removed=removed)
            except ValueError as error:
                raise ExportMismatch(str(error)) from error
            exported=self.work/('exported-'+self.route)
            self.export_configuration(path,exported,request['platform'],
                recover_standalone=not (standalone and standalone.proof.get('without_export')))
            expected=expected_files
            if projected_assets:
                index=compiled_graph.TypeIndex(target,image,request['platform'])
                delta=compiled_image.Delta(before,image,source_records,target,objects,target_index=index)
                expected=retained_asset_targets(expected,projected_assets,delta)
            verify_export(expected,exported,image,standalone=self.standalone_exchange,cleared_resources=cleared_resources)
        def assemble(candidate):
            index=compiled_graph.TypeIndex(target,candidate,request['platform'])
            image=retain_unchanged_objects(regular,candidate,source_records,target,objects,baseline_files,target_files,
                target_index=index,independent_files=independent_files,independent_records=independent_records|value_records,
                retired=retired,bindings=bindings)
            if topology:
                for key in retained_renames & image.keys():
                    image[key]=before[key]
            image['versions']=reassembled_versions(before,image)
            return image
        other_changes=plan['new_ids'] or plan['removed_ids'] or any(
            set(op.get('changed_files',()))-separate for op in plan['operations'])
        if standalone is not None and not other_changes:
            self.route='standalone'
            write_cf(output,regular)
            verify(output)
        else:
            normalized=self.work/'base.cf'
            write_cf(normalized,regular)
            compiler_files={name:raw for name,raw in target_files.items() if name not in cleared_resources} if cleared_resources else target_files
            unchanged=unchanged_export_owners(source_records,target,baseline_files,target_files)
            unchanged-=configuration_export.changed_child_memberships(source_records,target)
            unchanged-=value_proof.get('bodies',{}).keys()
            if value_records:
                unchanged={oid for oid in unchanged
                           if not any(bindings.get(name) in value_records for name in source_records[oid]['files'])}
            retained_assets={name:(oid,bindings[name]) for oid in unchanged for name in source_records[oid]['files']
                             if name in bindings and name not in independent_files}
            source,projected_assets=self.stage_tree(request,normalized,regular,source_records,baseline_files,
                                                    compiler_files,separate,retained_assets)
            self.compile_tree(source,normalized,output,regular,request['platform'],verify,assemble)
        self.after = read_cf(output)
        for name,key in support.items():
            if target_support.get(name)==key and target_files.get(name)==baseline_files[name]:
                self.after[key]=before[key]
        index=compiled_graph.TypeIndex(target,self.after,request['platform'])
        self.delta=compiled_image.Delta(before,self.after,objects,target,objects,target_index=index)
        self.object_ids.update(self.delta.objects)

    def content(self, request, change, objects):
        oid = change['object_id']
        if oid not in self.object_ids:
            raise ValueError('ibcmd backend does not yet support implicit dependent-object changes: ' + oid)
        return compiled_metadata.content(request, change, objects, self.before, self.after)
