"""Bind support files without materializing them in the working directory."""
import hashlib
import mmap
from pathlib import PureWindowsPath
import re
import uuid
from xml.etree import ElementTree as ET
import zlib

import cf_container
import ibcmd_backend
import native_configuration_reader
import native_metadata as native
import native_streams
import repository_cache
import repository_metadata
import resource_limits as limits


LIST_PATH = 'Ext/ParentConfigurations.bin'
CF_PREFIX = 'Ext/ParentConfigurations/'
EMPTY_LIST = b'\xef\xbb\xbf{6,0,0,0,1,0}'
MD = '{http://v8.1c.ru/8.3/MDClasses}'
XR = '{http://v8.1c.ru/8.3/xcf/readable}'


def vendor_path(name):
    folded=name.casefold()
    return folded == LIST_PATH.casefold() or folded.startswith(CF_PREFIX.casefold())


def attachment_path(name):
    component=native_streams.asset_component(name)
    if component.strip().rstrip('.')!=component or PureWindowsPath(component).is_reserved():
        raise ValueError('Unsafe nested vendor CF filename')
    return CF_PREFIX+component+'.cf'


def list_identity(raw, *, require_known=False):
    if raw == EMPTY_LIST:
        return None, None
    # Real lists carry opaque data after the identity fields. Parse the
    # measured header only and preserve the rest as part of the native row.
    def field(parser, index):
        value = parser.value()
        if not isinstance(value, native.Atom) or value.quoted != (index >= 6):
            raise ValueError('Invalid vendor support list field')
        parser.whitespace()
        delimiter = parser.text[parser.pos:parser.pos+1]
        if delimiter != ',' and (index < 8 or delimiter != '}'):
            raise ValueError('Truncated vendor support list')
        parser.pos += 1
        return value.value

    try:
        parser = native.Parser(raw.decode('utf-8-sig'))
        parser.whitespace()
        if not parser.text.startswith('{', parser.pos):
            raise ValueError('Invalid vendor support list')
        parser.pos += 1
        header = [field(parser,index) for index in range(3)]
        if header not in (['6','0','1'],['6','1','1']):
            raise ValueError('Unsupported vendor support list count or layout')
    except ValueError:
        if require_known:
            raise
        return None

    header.extend(field(parser,index) for index in range(3,9))
    if not parser.text.rstrip().endswith('}'):
        raise ValueError('Invalid vendor support list')
    if header[4] != header[1]:
        raise ValueError('Unsupported vendor support list version')
    identifier = str(uuid.UUID(header[3]))
    if identifier == native.ZERO or str(uuid.UUID(header[5])) == native.ZERO:
        raise ValueError('Invalid vendor support identity')
    if header[1] == '1':
        return identifier, None
    return identifier, attachment_path(header[8])


def opaque_parent_ids(raw):
    """Read the flat supplier groups in the measured editable-support layout."""
    if not raw:return ()
    header=re.match(rb'\s*\{\s*6\s*,\s*0\s*,\s*([0-9]+)\s*,',raw.removeprefix(b'\xef\xbb\xbf'))
    if header is None or header[1] in (b'0',b'1'):return ()

    def fields(items,quoted):
        if not all(isinstance(item,native.Atom) and item.quoted==quoted for item in items):
            raise ValueError('Invalid vendor support group fields')
        return [item.value for item in items]

    def identifier(value):
        parsed=uuid.UUID(value)
        if value!=str(parsed) or not parsed.int:raise ValueError('Invalid vendor support identity')
        return value

    docs=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1 or not isinstance(docs[0],list):
        raise ValueError('Invalid vendor support list')
    row=docs[0];count=int(header[1]);offset=3
    if not 2<=count<=(len(row)-3)//9:
        raise ValueError('Invalid vendor support list count')
    ids=set();paths=set()
    for _ in range(count):
        if offset+9>len(row):raise ValueError('Truncated vendor support group')
        key,mode,signature=fields(row[offset:offset+3],False)
        _,_,name=fields(row[offset+3:offset+6],True)
        identifier(key);identifier(signature)
        path=attachment_path(name).casefold()
        if mode!='0' or key in ids or path in paths:
            raise ValueError('Invalid or duplicate vendor support group')
        size,=fields(row[offset+6:offset+7],False)
        if not size.isascii() or not size.isdecimal():
            raise ValueError('Invalid vendor object mapping count')
        end=offset+7+4*int(size)
        if end+2>len(row) or fields(row[end:end+2],False)!=['0','0']:
            raise ValueError('Truncated or unsupported vendor support group')
        for index in range(offset+7,end,4):
            status,flag,local,vendor=fields(row[index:index+4],False)
            if status not in ('0','1') or flag!='0':raise ValueError('Unsupported vendor object mapping')
            identifier(local);identifier(vendor)
        ids.add(key);paths.add(path);offset=end+2
    if not row[offset:] or set(fields(row[offset:],False))-{'0','1'}:
        raise ValueError('Unsupported vendor support list trailer')
    return tuple(sorted(ids))


def inflate_chunks(chunks, limit):
    decoder=zlib.decompressobj(-15)
    size=0
    for chunk in chunks:
        while chunk:
            block=decoder.decompress(chunk,1024*1024)
            if decoder.unused_data:
                raise ValueError('Unexpected data after vendor CF compressed stream')
            size+=len(block)
            if size>limit:raise ValueError('Inflated vendor CF exceeds expected size')
            if block:yield block
            chunk=decoder.unconsumed_tail
    if not decoder.eof:raise ValueError('Truncated vendor CF compressed stream')


def verify_payload(key, chunks, expected):
    checksum=hashlib.sha256();size=0
    try:
        for block in inflate_chunks(chunks,expected['bytes']):
            checksum.update(block);size+=len(block)
    except (ValueError,zlib.error) as error:
        raise ValueError('Invalid compressed vendor CF record '+key+': '+str(error)) from error
    if size!=expected['bytes'] or checksum.hexdigest()!=expected['sha256']:
        raise ValueError('Exported vendor CF differs from native record: '+key)


def verify_native(cf, bindings, files, *, list_version=None, opaque_versions=None):
    """Verify the bound payloads against the export using bounded reads."""
    list_key=bindings[LIST_PATH]
    keys={list_key,'versions'} if list_version is not None or opaque_versions else {list_key}
    records=ibcmd_backend.read_records(cf,keys)
    if repository_cache.digest(records[list_key])!=files[LIST_PATH]['sha256']:
        raise ValueError('Exported vendor support list differs from native record: '+list_key)
    if 'versions' in records:
        versions=repository_cache.versions(records['versions'])
        if list_version is not None and versions.get(list_key)!=repository_metadata.compiler_uuid(list_version):
            raise ValueError('Exported vendor support list version differs from native record: '+list_key)
        for key,version in (opaque_versions or {}).items():
            if versions.get(key)!=repository_metadata.compiler_uuid(version):
                raise ValueError('Opaque vendor support version differs from native record: '+key)
    if len(bindings)==1 and not opaque_versions:
        return
    with cf.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as source:
        offset=ibcmd_backend.primary_container_offset(source)
        container=cf_container.detect_format(source,offset);container.read(source,offset)
        for key in opaque_versions or ():
            if key not in container.files or not container.files[key].size:
                raise ValueError('Missing opaque vendor support record: '+key)
        for name,key in bindings.items():
            if name==LIST_PATH:continue
            inner=inflate_chunks(container.files[key].data,limits.get('cf_bytes'))
            verify_payload(key,inner,files[name])


def root_identity(root):
    features = [group.findtext(XR+'ObjectId') for group in root.findall(MD+'InternalInfo/'+XR+'ContainedObject')
                if group.findtext(XR+'ClassId') == native_configuration_reader.ROOT_FEATURE_CLASS]
    if root.tag!=MD+'Configuration' or not root.get('uuid') or len(features)!=1 or not features[0]:
        raise ValueError('Cannot establish owner of '+LIST_PATH)
    oid = str(uuid.UUID(root.get('uuid')))
    feature = str(uuid.UUID(features[0]))
    if feature in (native.ZERO,oid):
        raise ValueError('Invalid configuration feature for '+LIST_PATH)
    return oid, feature+'.4'


def support_identity(raw,names,*,require_known=False):
    """Read a known list and verify the exact inventory of its optional attachment."""
    candidates = {name for name in names if name.casefold().startswith(CF_PREFIX.casefold())}
    if raw is None and not candidates:
        return None
    if raw is None or len(raw)>limits.get('record_bytes'):
        raise ValueError('Cannot establish owner of '+LIST_PATH)
    try:
        identity = list_identity(raw,require_known=require_known or bool(candidates))
    except ValueError as error:
        raise ValueError('Invalid vendor support record '+LIST_PATH+': '+str(error)) from error
    if identity is None:
        return None
    _, vendor_file = identity
    if vendor_file is not None:
        if candidates != {vendor_file}:
            raise ValueError('Vendor support output inventory differs: '+vendor_file)
    elif candidates:
        raise ValueError('Unexpected nested vendor CF for support record: '+min(candidates))
    return identity


def support_bindings(oid,list_key,identity):
    vendor_id,vendor_file=identity
    bindings={LIST_PATH:list_key}
    if vendor_file is not None:bindings[vendor_file]=oid+'.'+vendor_id
    return bindings


def bind_paths(root,raw,names):
    """Resolve the exact root, feature and supplier identifiers for an export."""
    identity=support_identity(raw,names)
    return {} if identity is None else support_bindings(*root_identity(root),identity)


def native_delta(source,target,unchanged):
    """Compare contents and paths independently for each native key."""
    if source and not target:
        raise ValueError('Missing confirmed target vendor support list: '+LIST_PATH)
    if source and source[LIST_PATH]!=target[LIST_PATH]:
        raise ValueError('Vendor support list changed native owner: '+LIST_PATH)
    before={key:name for name,key in source.items()}
    after={key:name for name,key in target.items()}
    retained=sorted(after.keys()&before.keys())
    result=dict(added={key:after[key] for key in sorted(after.keys()-before.keys())},
        changed={key:after[key] for key in retained if not unchanged(before[key],after[key])},
        removed={key:before[key] for key in sorted(before.keys()-after.keys())})
    renamed={key:dict(before=before[key],after=after[key]) for key in retained if before[key]!=after[key]}
    if renamed:result['renamed']=renamed
    return result


def verify_topology(bindings,removed,names,versions):
    retired=set(removed)&(set(names)|versions.keys())
    if retired:raise ValueError('Retired vendor support record still exists: '+min(retired))
    missing=set(bindings.values())-(set(names)&versions.keys())
    if missing:raise ValueError('Missing versioned vendor support record: '+min(missing))


def verify_transition(data,change,submitted,compiled,*,added,changed,removed):
    """Check the reviewed native delta and the complete submitted payloads."""
    delta=change['delta']
    tracked=set(data.get('vendor_support',{}).values())|set(change['bindings'].values())
    for operation,actual in (('added',added),('changed',changed),('removed',removed)):
        if tracked&set(actual)!=delta[operation].keys():
            raise ValueError('Compiled vendor support '+operation+' records differ from the plan: '+LIST_PATH)
    for key,path in {**delta['added'],**delta['changed']}.items():
        raw=compiled.get(key);expected=submitted[path]
        if raw is None:raise ValueError('Missing compiled vendor support record: '+key)
        if path==LIST_PATH:
            if len(raw)!=expected['bytes'] or repository_cache.digest(raw)!=expected['sha256']:
                raise ValueError('Compiled vendor support differs from submitted file: '+LIST_PATH)
        else:
            verify_payload(key,(raw,),expected)


def read_list(files,directory):
    if LIST_PATH not in files:return None
    path=directory/LIST_PATH
    expected=files[LIST_PATH]
    if (path.is_symlink() or not path.is_file() or directory.resolve() not in path.resolve().parents
            or path.stat().st_size!=expected['bytes'] or expected['bytes']>limits.get('record_bytes')):
        raise ValueError('Invalid file for vendor support record '+LIST_PATH)
    raw=path.read_bytes()
    if repository_cache.digest(raw)!=expected['sha256']:
        raise ValueError('Frozen vendor support list differs: '+LIST_PATH)
    return raw


def bind_outputs(root,entries,files,directory,raw):
    bindings=bind_paths(root,raw,files)
    if not bindings:return {}
    oid=root.get('uuid')
    if len(bindings)==1:
        vendor_id,_=list_identity(raw)
        if vendor_id is not None and oid+'.'+vendor_id in entries:
            raise ValueError('Unexpected nested vendor CF for support record: '+oid+'.'+vendor_id)
    else:
        vendor_file,=bindings.keys()-{LIST_PATH}
        nested=directory/vendor_file
        if (nested.is_symlink() or not nested.is_file() or directory.resolve() not in nested.resolve().parents
                or nested.stat().st_size != files[vendor_file]['bytes']):
            raise ValueError('Invalid nested CF for vendor support record: '+bindings[vendor_file])
    verify_output_owners(oid,entries,bindings)
    return bindings


def verify_output_owners(oid,entries,bindings):
    owners={name:[] for name in bindings}
    for key, entry in entries.items():
        for name in entry['outputs']:
            if name in owners:
                owners[name].append(key)
    for name, key in bindings.items():
        row = entries.get(key, {})
        if (owners[name] != [key] or row.get('owner_id') != oid or row.get('status') != 'supported'
                or row.get('outputs') != [name] or not row.get('version')):
            raise ValueError('Invalid vendor support ownership or version: '+key)


def bind_partial(root,entries,files,directory):
    raw=read_list(files,directory)
    try:
        ids=opaque_parent_ids(raw)
    except ValueError as error:
        raise ValueError('Invalid vendor support record '+LIST_PATH+': '+str(error)) from error
    if not ids:return bind_outputs(root,entries,files,directory,raw),[]
    oid,list_key=root_identity(root)
    bindings={LIST_PATH:list_key}
    verify_output_owners(oid,entries,bindings)
    conflicting=next((name for name in files if vendor_path(name) and name!=LIST_PATH),None)
    if conflicting:raise ValueError('Unexpected output for opaque vendor support: '+conflicting)
    opaque=[oid+'.'+identifier for identifier in ids]
    for key in opaque:
        entry=entries.get(key,{})
        if entry.get('owner_id')!=oid or entry.get('status')!='opaque' or entry.get('outputs')!=[] or not entry.get('version'):
            raise ValueError('Invalid opaque vendor support ownership or version: '+key)
    return bindings,opaque


def permitted_version_gap(bindings,opaque=()):
    return {key for name,key in bindings.items() if name.startswith(CF_PREFIX)}|set(opaque)


def partial_version_gaps(data):
    return permitted_version_gap(data.get('vendor_support',{}),data.get('opaque_vendor_streams',()))


def protected_records(data):
    return set(data.get('vendor_support',{}).values())|set(data.get('opaque_vendor_streams',()))


def embedded_bindings(files,records=None):
    """Resolve verified layouts, leaving unknown lists on the existing opaque route."""
    identity=support_identity(files.get(LIST_PATH),files)
    if identity is None:return {}
    if records is None:
        definition=files.get('Configuration.xml',b'')
        if not definition or b'<!DOCTYPE' in definition.upper():
            raise ValueError('Missing or invalid vendor support configuration declaration')
        try:root=ET.fromstring(definition)
        except ET.ParseError as error:raise ValueError('Invalid vendor support configuration declaration') from error
        roots=list(root) if root.tag==MD+'MetaDataObject' else []
    else:
        roots=[row['node'] for row in records.values() if row['kind']=='Configuration' and row.get('node') is not None]
    if len(roots)!=1:raise ValueError('Cannot establish owner of '+LIST_PATH)
    return support_bindings(*root_identity(roots[0]),identity)


def verify_image(image,bindings,files):
    for name,key in bindings.items():
        raw=image.get(key)
        if raw is None:
            raise ValueError('Missing native vendor support record: '+key)
        if name==LIST_PATH:
            if raw!=files[name]:raise ValueError('Exported vendor support list differs from native record: '+key)
        else:
            verify_payload(key,(raw,),dict(bytes=len(files[name]),sha256=repository_cache.digest(files[name])))


def submitted_change(data, directory, snapshot, *, frozen=None):
    """Resolve the explicit working support files without treating omission as removal."""
    source=data.get('vendor_support',{})
    saved=data['files']
    names={name for name in snapshot if vendor_path(name)}
    def unchanged(old,new):
        row=snapshot[new];previous=saved.get(old,{})
        return row['sha256']==previous.get('sha256') and row['bytes']==previous.get('bytes')
    changed={name for name in names if not unchanged(name,name)}
    if not changed:return None
    if data.get('opaque_vendor_streams'):
        raise ValueError('Cannot edit vendor support file with opaque attachments: '+min(changed))
    unexpected=changed-{LIST_PATH}-{name for name in names if name.startswith(CF_PREFIX)}
    if unexpected:raise ValueError('Cannot edit vendor support file: '+min(unexpected))
    if LIST_PATH not in names:
        raise ValueError('Cannot edit vendor support file: '+min(changed)+'; missing companion '+LIST_PATH)
    from partial_compilation import frozen_file
    row=snapshot[LIST_PATH]
    if row['bytes']>limits.get('record_bytes'):
        raise ValueError('Cannot edit vendor support file: '+LIST_PATH)
    raw=frozen_file(directory,LIST_PATH,row).read_bytes()
    if len(raw)!=row['bytes'] or repository_cache.digest(raw)!=row['sha256']:
        raise ValueError('Submitted vendor support file changed: '+LIST_PATH)
    try:
        identity=support_identity(raw,names,require_known=True)
        if source:
            oid,list_key=data['root_id'],source[LIST_PATH]
        else:
            if LIST_PATH in saved:
                raise ValueError('Cannot establish source vendor support list')
            if frozen is None:
                raise ValueError('First attachment needs the verified configuration declaration')
            import partial_baseline
            oid=data['root_id']
            name=data['objects'][oid]['definition']['path']
            definition=frozen_file(frozen,name,saved[name])
            _,list_key=root_identity(partial_baseline.metadata(definition,oid,saved[name]['sha256']))
        target=support_bindings(oid,list_key,identity)
        delta=native_delta(source,target,unchanged)
        if delta['added'].keys() & data['entries'].keys():
            raise ValueError('New vendor support record already exists')
        vendor_id,nested=identity
        if nested is None and vendor_id is not None:
            key=oid+'.'+vendor_id
            if key in data['entries'] and key not in delta['removed']:
                raise ValueError('Unexpected nested vendor CF for support record: '+key)
        if any(name in saved and name not in source for name in target):
            raise ValueError('Target vendor support path already has another binding')
    except ValueError as error:
        raise ValueError('Cannot edit vendor support file: '+LIST_PATH+': '+str(error)) from error
    return dict(bindings=target,delta=delta)


def submitted_replacement(data, directory, snapshot):
    """Prove the existing-key route, whose artifact cannot change the inventory."""
    change=submitted_change(data,directory,snapshot)
    if change is None:return {}
    delta=change['delta']
    if delta['added'] or delta['removed'] or delta.get('renamed'):
        raise ValueError('Vendor support inventory changed outside the lifecycle plan: '+LIST_PATH)
    return {key:dict(snapshot[name],path=name) for key,name in delta['changed'].items()}


def verify_replacement(data, replacement, changed, compiled, *, removed=()):
    """Bind approved vendor changes to exact output bytes and existing records."""
    protected=protected_records(data)
    if protected&set(removed) or (protected&set(changed))!=replacement.keys():
        raise ValueError('Compiled vendor support differs from submitted file: '+LIST_PATH)
    for key,row in replacement.items():
        raw=compiled.get(key)
        if raw is None:
            raise ValueError('Missing compiled vendor support record: '+key)
        if row['path']==LIST_PATH:
            if repository_cache.digest(raw)!=row['sha256']:
                raise ValueError('Compiled vendor support differs from submitted file: '+LIST_PATH)
        else:
            verify_payload(key,(raw,),row)


def editable_snapshot(data, snapshot, directory, *, frozen=None):
    """Keep only a verified whole replacement among protected working files."""
    if submitted_change(data,directory,snapshot,frozen=frozen):return snapshot
    protected=data.get('vendor_support',{})
    return {name:row for name,row in snapshot.items() if name not in protected}
