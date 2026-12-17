"""File-backed, explicitly incomplete XML views over an immutable complete CF.

Exporter dispositions describe representation, not permission to compile an
object. A sparse working copy never implies deletion of files not checked out.
Whole-configuration compilation/bootstrap is deliberately unavailable here.
"""
from frozen_inputs import frozen_bytes, frozen_file, relative
import partial_snapshot
import git_baseline
import environment_snapshot
import json
import mmap
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress, ExitStack
from tempfile import TemporaryDirectory
from contextvars import ContextVar
from pathlib import Path
import re
import shutil
import stat
import uuid
from xml.etree import ElementTree as ET

import configuration_export as export
import cf_container
from export_snapshot import check_versions, expected_versions, version_map
import cf_records, ibcmd_backend
import native_metadata
import partial_vendor_support
import repository_cache
import resource_limits as limits
import workspace_index
import xml_compare

MARKER='.crs-partial.json'
IO_WORKERS=32


def key(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{32}',value):
        raise ValueError('Invalid partial baseline identity')
    return value


def json_file(path,value):
    # A receipt contains every expected native version, even for one changed file.
    with path.open('w',encoding='utf-8') as stream:
        json.dump(value,stream,ensure_ascii=False,separators=(',',':'))
        stream.write('\n')


def scan(directory,*,vendor_files=None,file_backed=False,verified_file=None,shared=None):
    """Hash one file at a time; a large export must not become a bytes dict."""
    base=Path(directory).resolve();files={};total=0
    vendor_files=vendor_files or {}
    budgets = [limits.get(key, file_backed=file_backed)
               for key in ('export_files','export_file_bytes','export_total_bytes')]
    if not base.is_dir():raise ValueError('Missing partial export directory')
    def paths(directory):
        # Refuse links/reparse points using cached scandir attributes. Repeated
        # realpath walks on every Windows directory dominate a 100k-file scan.
        try:
            with os.scandir(directory) as listing:
                children = sorted(listing, key=lambda item: item.name)
        except FileNotFoundError as error:
            # FindFirstFile can report ERROR_FILE_NOT_FOUND for an empty FAT directory.
            if getattr(error, 'winerror', None) == 2 and not os.listdir(directory):
                return
            raise
        for item in children:
            if directory==base and item.name in ('.git','.gitignore','.crs-cache'):continue
            path=Path(item.path)
            attributes=item.stat(follow_symlinks=False)
            if shared:
                prefix=path.relative_to(base).as_posix()
                if prefix in shared:
                    partial_snapshot.require_link(base,prefix,shared[prefix])
                    yield from paths(path)
                    continue
            if item.is_symlink() or getattr(attributes,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):
                raise ValueError('Partial export contains a symlink or reparse point')
            if item.is_dir(follow_symlinks=False):
                yield from paths(path)
            elif item.is_file(follow_symlinks=False):yield path,attributes
            else:raise ValueError('Unsupported partial export filesystem entry')
    def hashed(item):
        name,path,before=item
        checksum=limits.file_digest(path);after=path.stat()
        # Windows DirEntry.stat may report inode=0; compare identities only
        # where the directory listing actually supplied one.
        if ((before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns)
                or before.st_ino and before.st_ino!=after.st_ino):
            raise ValueError('Partial export changed while reading: '+name)
        if verified_file is not None:
            verified_file(name,path,checksum)
        return name,dict(bytes=before.st_size,sha256=checksum)
    count=0;batch=[]
    # Bounded batches avoid 100k futures and overlap small-file open latency.
    # Worker hashes need no resource policy: limits are checked in this thread.
    with ThreadPoolExecutor(max_workers=IO_WORKERS) as pool:
        for path,before in paths(base):
            name=relative(path.relative_to(base).as_posix())
            if name==MARKER:continue
            if before.st_size!=vendor_files.get(name,{}).get('bytes'):
                total+=before.st_size;count+=1
                if any(limit is not None and value>limit for value,limit in zip((count,before.st_size,total),budgets)):
                    raise ValueError('Partial export exceeds file/count/total limits: '+name)
            batch.append((name,path,before))
            if len(batch)==partial_snapshot.SCAN_BATCH:
                files.update(pool.map(hashed,batch));batch=[]
        files.update(pool.map(hashed,batch))
    return files


def metadata(path,oid,checksum=None):
    raw=path.read_bytes()
    if checksum is not None and repository_cache.digest(raw)!=checksum:
        raise ValueError('Partial metadata changed after hashing: '+oid)
    return metadata_xml(raw,oid)


def metadata_xml(raw,oid):
    if b'<!DOCTYPE' in raw.upper():raise ValueError('Partial export DOCTYPE is unsupported')
    top=ET.fromstring(raw)
    if top.tag!=export.Q+'MetaDataObject' or len(top)!=1 or top[0].get('uuid')!=oid:
        raise ValueError('Partial metadata identity differs from native owner: '+oid)
    return top[0]


def native_versions(cf,state):
    """Read only CF service records, even when the exporter omitted dump info."""
    # The container reader seeks to the end to validate every block. A mapped
    # read-only view avoids flushing/reloading a buffered file for each seek;
    # mapping the CF does not materialize its decoded bodies in memory.
    with cf.open('rb') as backing,mmap.mmap(backing.fileno(),0,access=mmap.ACCESS_READ) as source:
        offset=cf_records.primary_container_offset(source)
        container=cf_container.detect_format(source,offset);container.read(source,offset)
        service = {key: native_metadata.inflate(b''.join(container.files[key].data))
                   for key in ('root', 'versions') if key in container.files}
        return repository_cache.validate_inventory(container.files, service, state['root_id'], state['objects'])


def bind_companions(entries,files,xml):
    """Derive compound ownership from hashed exporter files without rewriting a basis."""
    import export_coverage
    outputs={}
    for key,row in entries.items():
        if row['status']!='supported':continue
        for name in row['outputs']:
            if name not in files:raise ValueError('Reported partial output is missing: '+name)
        outputs[key]=row['outputs']

    def read_output(name):
        path=xml/name
        if path.is_symlink():raise ValueError('Unsafe partial compound resource')
        raw=path.read_bytes()
        if repository_cache.digest(raw)!=files[name]['sha256']:raise ValueError('Partial compound resource changed after hashing')
        return raw
    expanded=export_coverage.companion_outputs(outputs,files,read_output)
    for key,paths in expanded.items():
        owner=entries[key]['owner_id'];entries[key]['outputs']=paths
        if owner is None:continue
        for name in paths:
            declared=set(files[name].get('owner_ids',()))
            if declared-{owner}:raise ValueError('Compound resource has inconsistent file ownership: '+name)
            files[name]['owner_ids']=[owner]


def check_dump_versions(actual, wanted, permitted=()):
    check_versions(actual,wanted,permitted,error='Partial export versions differ from native cache')


def covered_object(oid, record, entries, definition):
    names = [oid] + sorted(record['externals'])
    complete = definition and all(entries[n]['status']=='supported' and entries[n]['outputs'] for n in names)
    return dict(class_id=record['class_id'], parent_id=record['parent_id'], local_version=record['local'],
                entries=names, definition=definition,
                representation='exported' if complete else 'partial' if definition else 'unavailable')


def coverage(state,cf,xml,report,*,index_file=None):
    """Bind the complete storage report, XML version map and native cache."""
    if (not isinstance(report,dict) or report.get('schema_version')!=1
            or report.get('command')!='export'
            or Path(report.get('input','')).resolve()!=cf.resolve()
            or Path(report.get('output_dir','')).resolve()!=xml.resolve()):
        raise ValueError('Partial export report belongs to another CF or directory')
    ibcmd_backend.require_export_disk_space(report)
    storage=report.get('export',{}).get('storage',{})
    rows=storage.get('entries')
    if storage.get('schema_version')!=1 or not isinstance(rows,list):
        raise ValueError('Partial export needs a complete storage report')
    errors=report.get('errors',[])
    if not isinstance(report.get('ok'),bool) or not isinstance(errors,list):
        raise ValueError('Invalid partial export report status')
    if any(not isinstance(row,dict) or row.get('code')!='entry_export_failed' for row in errors):
        raise ValueError('Partial export has a non-entry compiler failure')
    owners={oid:oid for oid in state['objects']}
    for oid,row in state['objects'].items():
        for name in row['externals']:
            if name in owners:raise ValueError('Ambiguous partial native stream owner')
            owners[name]=oid
    native=native_versions(cf,state)
    expected=set(owners)|repository_cache.SERVICE
    entries={};counts=dict(supported=0,opaque=0,failed=0)
    for row in rows:
        name=row.get('logical_key');status=row.get('disposition');outputs=row.get('outputs')
        if (name not in expected or name in entries or row.get('logical_name')!=name
                or row.get('part_count')!=1 or status not in counts or not isinstance(outputs,list)
                or len(outputs)!=len(set(outputs))):
            raise ValueError('Partial report inventory differs from native cache')
        outputs=[relative(path) for path in outputs]
        if MARKER in outputs:raise ValueError('Exporter output collides with workspace marker')
        entries[name]=dict(status=status,outputs=outputs,owner_id=owners.get(name),version=native.get(name),
                           reason=row.get('message',''))
        counts[status]+=1
    if (set(entries)!=expected or storage.get('logical_entries')!=len(entries)
            or storage.get('physical_entries')!=len(entries)
            or any(storage.get(k)!=v for k,v in counts.items())
            or report['ok']!=(counts['failed']==0)
            or bool(errors)!=(counts['failed']!=0)):
        raise ValueError('Partial storage report is incomplete or inconsistent')
    files=scan(xml)
    if index_file is not None:
        # Preserve the expensive completed phase for crash diagnostics before
        # inspecting metadata. This candidate is never an active baseline.
        json_file(index_file,dict(cf_sha256=state['cf_sha256'],cache_generation=state['generation'],files=files))
    if report.get('export',{}).get('files_written')!=len(files):
        raise ValueError('Partial export file count differs from report')
    root_id=state['root_id']
    root_entry=entries[root_id]
    root_path='Configuration.xml'
    vendor_support,opaque_support={},()
    if root_path in files:
        if (root_entry['status']!='supported' or root_path not in root_entry['outputs']
                or any(root_path in row['outputs'] for key,row in entries.items() if key!=root_id)):
            raise ValueError('Partial configuration XML ownership differs from the native root')
        root=metadata(xml/root_path,root_id,files[root_path]['sha256'])
        if root.tag!=export.Q+'Configuration':raise ValueError('Partial export has no configuration root')
        vendor_support,opaque_support=partial_vendor_support.bind_partial(root,entries,files,xml)
    elif (root_entry['status']!='opaque' or root_entry['outputs']
          or any(name.casefold()==root_path.casefold() or partial_vendor_support.vendor_path(name) for name in files)):
        raise ValueError('Partial export needs Configuration.xml or an opaque native root without output files')
    if vendor_support:
        partial_vendor_support.verify_native(cf,vendor_support,files,
            opaque_versions={name:entries[name]['version'] for name in opaque_support})
    if 'ConfigDumpInfo.xml' in files:
        dump=(xml/'ConfigDumpInfo.xml').read_bytes()
        if repository_cache.digest(dump)!=files['ConfigDumpInfo.xml']['sha256']:
            raise ValueError('Partial dump info changed after hashing')
        check_dump_versions(version_map({'ConfigDumpInfo.xml':dump}),expected_versions(state),
            partial_vendor_support.permitted_version_gap(vendor_support,opaque_support))
    bind_companions(entries,files,xml)
    file_owners={name:set() for name in files}
    for name,row in entries.items():
        for path in row['outputs']:
            if path not in files:raise ValueError('Reported partial output is missing: '+path)
            if row['owner_id']:file_owners[path].add(row['owner_id'])
    def definition(item):
        oid,paths=item;definitions=[]
        for name in paths:
            node=metadata(xml/name,oid,files[name]['sha256'])
            definitions.append(dict(path=name,kind=node.tag.removeprefix(export.Q),
                                    name=node.findtext(export.Q+'Properties/'+export.Q+'Name')))
        if len(definitions)>1:raise ValueError('Ambiguous partial metadata definition: '+oid)
        return oid,definitions
    parsed={};batch=[];batch_bytes=0
    # Bound both pending jobs and the total XML input of each batch. Metadata
    # opens have high latency on Windows; never serialize 50k independent reads.
    with ThreadPoolExecutor(max_workers=IO_WORKERS) as pool:
        for oid in state['objects']:
            row=entries[oid]
            paths=[name for name in row['outputs'] if xml_compare.xml_source_file(name)] if row['status']=='supported' else []
            size=sum(files[name]['bytes'] for name in paths)
            if batch and (len(batch)>=512 or batch_bytes+size>64*1024*1024):
                parsed.update(pool.map(definition,batch));batch=[];batch_bytes=0
            batch.append((oid,paths));batch_bytes+=size
        parsed.update(pool.map(definition,batch))
    objects={}
    for oid,record in state['objects'].items():
        definitions = parsed[oid]
        objects[oid] = covered_object(oid, record, entries, definitions[0] if definitions else None)
    for name,row in files.items():row['owner_ids']=sorted(file_owners[name])
    result=dict(schema=1,repository_id=state['repository_id'],repository_version=state['repository_version'],
                cache_generation=state['generation'],cf_sha256=state['cf_sha256'],root_id=state['root_id'],
                counts=counts,objects=objects,entries=entries,files=files,
                compilation='existing_identity_preserving_overlay',automatic_deletion=False)
    if vendor_support:result['vendor_support']=vendor_support
    if opaque_support:result['opaque_vendor_streams']=opaque_support
    return result


_preparation = ContextVar('partial_preparation_coverage', default=None)


@contextmanager
def preparation_coverage():
    """Share one fully checked, read-only coverage map between preparation stages."""
    token = _preparation.set({})
    try:
        yield
    finally:
        _preparation.reset(token)


def preparation_index(data, build):
    """Share a derived dictionary only for the exact verified, read-only coverage."""
    saved = _preparation.get()
    if not saved or saved['data'] is not data:
        return build(data)
    indexes = saved.setdefault('indexes', {})
    if build not in indexes:
        indexes[build] = build(data)
    # Keep the caller's dictionary independent. Values are immutable tuples.
    return indexes[build].copy()


def _index_stamp(folder):
    database = folder.parent.parent / workspace_index.DATABASE
    return tuple(repository_cache.cf_stamp(path) if path.exists() else None
                 for path in (database, database.with_name(database.name+'-wal')))


def _bound_coverage(folder,manifest,keyed,*,reuse=None):
    coverage=(manifest['coverage_ref'].encode() if 'coverage_ref' in manifest and 'git_xml' in manifest
              else (folder/'coverage.json').read_bytes())
    if repository_cache.digest(coverage)!=manifest['coverage_sha256']:
        raise ValueError('Partial coverage map was modified')
    if reuse is not None:
        if reuse['identity']!=(folder,manifest['coverage_sha256']) or reuse['stamp']!=_index_stamp(folder):
            raise ValueError('Partial coverage index changed during preparation')
        data=reuse['data']
    else:
        data=workspace_index.decode(folder/workspace_index.XML,coverage,keyed=keyed)
    del coverage
    if any(data[k]!=manifest[k] for k in ('repository_id','repository_version','cache_generation','cf_sha256','root_id')):
        raise ValueError('Partial coverage belongs to another baseline')
    if 'git_xml' in manifest:
        data.pop('shared_directories', None)
        return data
    marker=json.loads((folder/'xml'/MARKER).read_text(encoding='utf-8'))
    if marker!=dict(schema=1,baseline_id=manifest['baseline_id'],coverage_sha256=manifest['coverage_sha256']):
        raise ValueError('Partial baseline marker was modified')
    return data


def _verify_critical(folder,data,manifest):
    source=git_baseline.source(folder,manifest)
    critical=['Configuration.xml','ConfigDumpInfo.xml']
    if data.get('opaque_vendor_streams'):critical.append(partial_vendor_support.LIST_PATH)
    for name in critical:
        if name not in data['files']:continue
        if isinstance(source,git_baseline.Source):
            frozen_bytes(source,name,data['files'][name])
            continue
        path=source/name
        if path.is_symlink() or limits.file_digest(path)!=data['files'][name]['sha256']:
            raise ValueError('Frozen partial baseline XML was modified')


def lookup(folder,manifest):
    """Routing and path membership only. Use verify before reading frozen files."""
    data=_bound_coverage(folder,manifest,('objects','entries','files','shared_directories'),reuse=_preparation.get() or None)
    _verify_critical(folder,data,manifest)
    return data


def verify(folder,manifest,*,all_files=False,keyed=()):
    saved=None if all_files else _preparation.get()
    if saved:
        data=_bound_coverage(folder,manifest,keyed,reuse=saved)
        _verify_critical(folder,data,manifest)
        return data
    if saved is not None and not keyed:
        stamp=_index_stamp(folder)
    data=_bound_coverage(folder,manifest,() if all_files else keyed)
    shared=data.get('shared_directories',{})
    if shared:
        partial_snapshot.bind(data['files'],shared)
    if all_files:
        actual=(git_baseline.Source(manifest).inventory() if 'git_xml' in manifest
                else scan(folder/'xml',shared=shared,file_backed=bool(shared)))
        expected={name:{k:row[k] for k in ('bytes','sha256')} for name,row in data['files'].items()}
        if actual!=expected:raise ValueError('Frozen partial baseline XML was modified')
    else:
        # Ordinary reads/materialization need the verified coverage and selected
        # files, not a new 100k-file audit. Copying verifies every selected hash.
        _verify_critical(folder,data,manifest)
    if 'git_xml' in manifest:
        if environment_snapshot.index_hash(data['files']) != manifest['git_xml']['index_sha256']:
            raise ValueError('Frozen XML inventory differs from Git')
    elif any(not row['owner_ids'] for name,row in data['files'].items() if name!='ConfigDumpInfo.xml'):
        bind_companions(data['entries'],data['files'],folder/'xml')
    if 'git_xml' not in manifest and 'vendor_support' not in data and any(partial_vendor_support.vendor_path(name) for name in data['files']):
        owner=metadata(folder/'xml'/'Configuration.xml',data['root_id'],data['files']['Configuration.xml']['sha256'])
        support,opaque=partial_vendor_support.bind_partial(owner,data['entries'],data['files'],folder/'xml')
        if len(support)==1:
            import repository_metadata

            list_key=support[partial_vendor_support.LIST_PATH]
            version=data['entries'][list_key]['version']
            stamp=repository_metadata.wire_version(repository_metadata.compiler_uuid(version))
            dump=folder/'xml'/'ConfigDumpInfo.xml'
            if ('ConfigDumpInfo.xml' in data['files'] and
                    version_map({'ConfigDumpInfo.xml':dump.read_bytes()}).get(list_key)!=stamp):
                raise ValueError('Partial export versions differ from native cache: '+list_key)
            cf=folder.parent.parent/'generations'/key(data['cache_generation'])/'base.cf'
            partial_vendor_support.verify_native(cf,support,data['files'],list_version=version,
                opaque_versions={name:data['entries'][name]['version'] for name in opaque})
        if support:data['vendor_support']=support
        if opaque:data['opaque_vendor_streams']=opaque
    if saved is not None and not keyed:
        if stamp!=_index_stamp(folder):
            raise ValueError('Partial coverage index changed during preparation')
        saved.update(identity=(folder,manifest['coverage_sha256']),stamp=stamp,data=data)
    return data


def working_path(cache,request,key):
    path=Path(request['working_directory']).resolve() if request.get('working_directory') else cache.directory/'workspaces'/key/'xml'
    if path==cache.directory or path in cache.directory.parents:
        raise ValueError('Working XML cannot contain the repository cache')
    for protected in (cache.directory/'baselines',cache.directory/'generations'):
        if path==protected or protected in path.parents:raise ValueError('Working XML cannot be inside immutable snapshots')
    if path.exists():raise ValueError('Partial working directory must be new; existing edits are never overwritten')
    return path


def initialize(request,*,adopt=False):
    import repository_baseline as baseline
    cache=repository_cache.Cache(request['cache_directory'],
                                 auto_remove_previous_cf=request.get('auto_remove_previous_cf',False))
    with cache.locked(), ExitStack() as scratch:
        state,cf=cache.load_state()
        if state['generation']!=request['generation']:raise ValueError('Cache changed before partial initialization')
        identity=key(request['snapshot_id']) if adopt else uuid.uuid4().hex
        folder=cache.directory/'baselines'/identity;xml=folder/'xml'
        working=None if request.get('workspace_layout')=='git' else working_path(cache,request,identity)
        if (folder/'manifest.json').exists():raise ValueError('Partial snapshot has already been published')
        inline = bool(not adopt and working is None and request.get('git_export'))
        report_path=folder/'export-report.json'
        if adopt:
            source_report=Path(request['report_file']).resolve()
            report=json.loads(source_report.read_text(encoding='utf-8-sig'))
            if source_report!=report_path:
                json_file(report_path,report)
            data=coverage(state,cf,xml,report,index_file=folder/'file-index.json')
        else:
            if inline:
                xml=Path(scratch.enter_context(TemporaryDirectory(dir=cache.directory)))/'xml'
            else:
                folder.mkdir(parents=True)
            options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),
                         compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
            with ibcmd_backend.Compiler(options) as compiler:
                try:
                    report=compiler.export_configuration(cf,xml,state['platform'],allow_partial=True)
                except ibcmd_backend.CompilationRejected as error:
                    if error.report is not None:
                        with suppress(OSError):
                            json_file(report_path,error.report)
                    raise
                if not inline:
                    json_file(report_path,report)
                data=coverage(state,cf,xml,report,index_file=None if inline else folder/'file-index.json')
                restore_standalone(data,state,cf,xml,compiler)
        # This mode intentionally never decodes/rebuilds the complete CF.
        current,current_cf=cache.load_state()
        if current!=state or current_cf!=cf:raise ValueError('Cache changed during partial export')
        data['cache_index_sha256'] = cache.index_checksum(state['generation'])
        ref=workspace_index.write_coverage(folder,data,inline=inline)
        checksum=repository_cache.digest(ref)
        marker=dict(schema=1,baseline_id=identity,coverage_sha256=checksum)
        if xml == folder/'xml':
            json_file(xml/MARKER,marker)
        # Sparse by construction: absence of every other file means "not
        # materialized", never "delete". Copies share no writable inodes.
        if working is not None:
            working.mkdir(parents=True)
            copy_files(xml,working,initial_files(data))
            json_file(working/MARKER,marker)
        manifest=dict(schema=1,kind='partial',baseline_id=identity,repository_id=state['repository_id'],
                      root_id=state['root_id'],platform=state['platform'],repository_version=state['repository_version'],
                      cache_generation=state['generation'],cf_sha256=state['cf_sha256'],coverage_sha256=checksum,
                      coverage_file=str(folder/'coverage.json'),working_directory=str(working),working_directory_created=True,
                      workspace_layout='sparse',automatic_deletion=False,compilation=data['compilation'],
                      file_count=len(data['files']),object_count=len(data['objects']),export_counts=data['counts'])
        if working is None:
            manifest.update(baseline.git_layout())
            if xml != folder/'xml':
                manifest['coverage_ref'] = ref.decode()
                manifest.pop('coverage_file')
                return git_baseline.publish_initial(cache,folder,manifest,request['git_export'],xml,data['files'])
        return baseline.publish(cache,folder,manifest)


def initial_files(data):
    return {name:data['files'][name] for name in ('Configuration.xml','ConfigDumpInfo.xml') if name in data['files']}


def verify_clean_workspace(folder, basis, working):
    from repository_baseline import WorkspaceBindingError
    try:
        verify_working_directory(folder, working)
        selected = initial_files(verify(folder, basis))
        if {p.name for p in working.iterdir()} != selected.keys() | {MARKER}:
            raise ValueError('Unexpected file set')
        for name, row in selected.items():
            frozen_file(folder/'xml', name, row)
            frozen_file(working, name, row)
    except (OSError, ValueError) as exc:
        raise WorkspaceBindingError('Cannot verify a clean working copy. Preserve local edits before switching to Git') from exc


def restore_standalone(data,state,cf,xml,compiler):
    from standalone_exchange import PATH,settings_need_restore
    from partial_incoming import restore_standalone_baseline

    row=data['files'].get(PATH)
    if row is None:return
    root=state['root_id']
    keys=[name for name in data['objects'][root]['entries'] if name.endswith('.f') and data['entries'][name]['outputs']==[PATH]]
    if len(keys)!=1:raise ValueError('Baseline standalone export has no unique native stream')
    key,=keys
    source=cf_records.read_records(cf,{key})[key];checksum=state['entries'][key]
    if repository_cache.digest(source)!=checksum:raise ValueError('Baseline standalone stream differs from cache')
    if settings_need_restore(frozen_bytes(xml,PATH,row),source):
        restore_standalone_baseline(data,xml,cf,compiler,state['platform'],key,checksum)


def copy_files(source,target,files):
    for name,row in files.items():
        relative(name);path=target/name
        if path.exists() or path.is_symlink():raise ValueError('Refusing to overwrite a materialized file: '+name)
        path.parent.mkdir(parents=True,exist_ok=True)
        if target.resolve() not in path.resolve().parents:raise ValueError('Working path escapes workspace')
        original=frozen_file(source,name,row)
        with original.open('rb') as incoming,path.open('xb') as outgoing:
            shutil.copyfileobj(incoming,outgoing,1024*1024)
        if limits.file_digest(path)!=row['sha256']:raise ValueError('Materialized file checksum mismatch')


def materialization_files(data,wanted):
    owners=set(wanted)
    return {name:row for name,row in data['files'].items()
            if name not in data.get('vendor_support',{}) and owners.intersection(row['owner_ids'])}


def verify_working_directory(folder, target):
    marker = target/MARKER
    if (target.is_symlink() or target.resolve() != target or marker.is_symlink()
            or not marker.is_file() or marker.read_bytes() != (folder/'xml'/MARKER).read_bytes()):
        raise ValueError('Working directory belongs to another partial baseline')


def materialize(request):
    """Copy selected owners for editing. No CF compiler and no repository I/O."""
    want_root_plan=request.get('root_collection_plan',False)
    if type(want_root_plan) is not bool:raise ValueError('root_collection_plan must be boolean')
    import repository_baseline as baseline
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        basis,data=baseline.read_with_coverage(cache.directory,keyed=('objects','entries'))
        if basis.get('kind')!='partial':raise ValueError('Materialization requires a partial baseline')
        if basis['baseline_id']!=request['baseline_id']:raise ValueError('Active partial baseline changed')
        folder=Path(basis['manifest_file']).parent
        wanted=request.get('object_ids')
        if not isinstance(wanted,list) or not wanted or any(oid not in data['objects'] for oid in wanted):
            raise ValueError('Select existing partial baseline object_ids')
        target=baseline.editable_directory(basis)
        verify_working_directory(folder, target)
        selected=materialization_files(data,wanted)
        for name,row in selected.items():
            try:
                frozen_file(folder/'xml',name,row)
            except (ValueError,FileNotFoundError) as error:
                raise ValueError('Frozen source file was modified: '+name) from error
        # Check *all* destination paths before creating anything. Changed or
        # symlinked files are never overwritten, including on a retry.
        pending={}
        for name,row in selected.items():
            path=target/name
            if path.is_symlink() or target.resolve() not in path.resolve().parents:
                raise ValueError('Working path escapes workspace')
            if path.exists():
                if limits.file_digest(path)!=row['sha256']:raise ValueError('Working file has local changes: '+name)
            else:pending[name]=row
        result={}
        root=data['root_id']
        if want_root_plan:
            if root not in wanted or data['objects'][root]['definition'] is not None:
                raise ValueError('Root collection plan requires selecting the root without Configuration.xml')
            from root_registration_edits import template
            result['root_collection_plan']=template(data,Path(basis['base_cf']),basis['platform'])
        copy_files(folder/'xml',target,pending)
        return dict(baseline_id=basis['baseline_id'],working_directory=str(target),copied_files=sorted(pending),
                    objects={oid:data['objects'][oid] for oid in wanted},captured=False,committed=False,**result)
