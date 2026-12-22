"""File-backed, explicitly incomplete XML views over an immutable complete CF.

Exporter dispositions describe representation, not permission to compile an
object. A sparse working copy never implies deletion of files not checked out.
Whole-configuration compilation/bootstrap is deliberately unavailable here.
"""
from crs_tools.storage.frozen_inputs import file_stamp, frozen_bytes, frozen_file, relative, require_link
from crs_tools.storage import partial_snapshot
from crs_tools.storage.frozen_inputs import require_snapshot_id as key
from crs_tools.storage.partial_snapshot import preparation_coverage
from crs_tools.workspace import git_baseline
from crs_tools.workspace import environment_snapshot
import json
from xml.etree import ElementTree as ET
from crs_tools.formats.xml_qnames import DUMP_INFO
import mmap
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import stat
from crs_tools.compiler.export_xml import Q, metadata_xml
from crs_tools.exports.export_coverage import covered_object

from crs_tools.formats import cf_container
from crs_tools.exports.export_snapshot import check_versions, expected_versions, version_map
from crs_tools.formats import cf_records
from crs_tools.compiler.compiler_report import require_export_disk_space
from crs_tools.formats import native_metadata
from crs_tools.exports import partial_vendor_support
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage import workspace_index
from crs_tools.changes import xml_compare

MARKER='.crs-partial.json'
IO_WORKERS=32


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
                    require_link(base,prefix,shared[prefix])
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
    if checksum is not None and cf_versions.digest(raw)!=checksum:
        raise ValueError('Partial metadata changed after hashing: '+oid)
    return metadata_xml(raw,oid)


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
        return cf_versions.validate_inventory(container.files, service, state['root_id'], state['objects'])


def bind_companions(entries,files,xml):
    """Derive compound ownership from hashed exporter files without rewriting a basis."""
    from crs_tools.exports import export_coverage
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
        if cf_versions.digest(raw)!=files[name]['sha256']:raise ValueError('Partial compound resource changed after hashing')
        return raw
    expanded=export_coverage.companion_outputs(outputs,files,read_output)
    for key,paths in expanded.items():
        owner=entries[key]['owner_id'];entries[key]['outputs']=paths
        if owner is None:continue
        for name in paths:
            declared=set(files[name].get('owner_ids',()))
            if declared-{owner}:raise ValueError('Compound resource has inconsistent file ownership: '+name)
            files[name]['owner_ids']=[owner]


def dump_info(raw,state,*,permitted=()):
    """Refresh administrative versions without writing application XML rules."""
    wanted=expected_versions(state)
    present=version_map({'ConfigDumpInfo.xml':raw})
    if present.keys()-wanted.keys() or wanted.keys()-present.keys()-set(permitted):
        raise ValueError('Partial dump info inventory changed')
    root=ET.fromstring(raw)
    for row in root.iter(DUMP_INFO+'Metadata'):
        if row.get('configVersion') is not None:row.set('configVersion',wanted[row.get('id')])
    updated=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    check_dump_versions(version_map({'ConfigDumpInfo.xml':updated}),wanted,permitted)
    return updated


def check_dump_versions(actual, wanted, permitted=()):
    check_versions(actual,wanted,permitted,error='Partial export versions differ from native cache')


def coverage(state,cf,xml,report,*,index_file=None,missing_root=False):
    """Bind the complete storage report, XML version map and native cache."""
    if (not isinstance(report,dict) or report.get('schema_version')!=1
            or report.get('command')!='export'
            or Path(report.get('input','')).resolve()!=cf.resolve()
            or Path(report.get('output_dir','')).resolve()!=xml.resolve()):
        raise ValueError('Partial export report belongs to another CF or directory')
    require_export_disk_space(report)
    storage=report.get('export',{}).get('storage',{})
    rows=storage.get('entries')
    if storage.get('schema_version')!=1 or not isinstance(rows,list):
        raise ValueError('Partial export needs a complete storage report')
    errors=report.get('errors',[])
    if not isinstance(report.get('ok'),bool) or not isinstance(errors,list):
        raise ValueError('Invalid partial export report status')
    if missing_root:
        if (len(errors)!=1 or not isinstance(errors[0],dict) or errors[0].get('code')!='missing_root_descriptor'):
            raise ValueError('Expected only the missing root diagnostic')
    elif any(not isinstance(row,dict) or row.get('code')!='entry_export_failed' for row in errors):
        raise ValueError('Partial export has a non-entry compiler failure')
    owners={oid:oid for oid in state['objects']}
    for oid,row in state['objects'].items():
        for name in row['externals']:
            if name in owners:raise ValueError('Ambiguous partial native stream owner')
            owners[name]=oid
    native=native_versions(cf,state)
    expected=set(owners)|cf_versions.SERVICE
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
            or report['ok']!=(counts['failed']==0 and not missing_root)
            or bool(counts['failed'])!=(bool(errors) and not missing_root)):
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
        if (missing_root or root_entry['status']!='supported' or root_path not in root_entry['outputs']
                or any(root_path in row['outputs'] for key,row in entries.items() if key!=root_id)):
            raise ValueError('Partial configuration XML ownership differs from the native root')
        root=metadata(xml/root_path,root_id,files[root_path]['sha256'])
        if root.tag!=Q+'Configuration':raise ValueError('Partial export has no configuration root')
        vendor_support,opaque_support=partial_vendor_support.bind_partial(root,entries,files,xml)
    elif (root_entry['status']!='opaque' or root_entry['outputs']
          or any(name.casefold()==root_path.casefold() or partial_vendor_support.vendor_path(name) for name in files)):
        raise ValueError('Partial export needs Configuration.xml or an opaque native root without output files')
    if vendor_support:
        partial_vendor_support.verify_native(cf,vendor_support,files,
            opaque_versions={name:entries[name]['version'] for name in opaque_support})
    if 'ConfigDumpInfo.xml' in files:
        dump=(xml/'ConfigDumpInfo.xml').read_bytes()
        if cf_versions.digest(dump)!=files['ConfigDumpInfo.xml']['sha256']:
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
            definitions.append(dict(path=name,kind=node.tag.removeprefix(Q),
                                    name=node.findtext(Q+'Properties/'+Q+'Name')))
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


def _index_stamp(folder):
    database = folder.parent.parent / workspace_index.DATABASE
    return tuple(file_stamp(path) if path.exists() else None
                 for path in (database, database.with_name(database.name+'-wal')))


def _bound_coverage(folder,manifest,keyed,*,reuse=None):
    coverage=(manifest['coverage_ref'].encode() if 'coverage_ref' in manifest and 'git_xml' in manifest
              else (folder/'coverage.json').read_bytes())
    if cf_versions.digest(coverage)!=manifest['coverage_sha256']:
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
    data=_bound_coverage(folder,manifest,('objects','entries','files','shared_directories'),reuse=partial_snapshot.current_preparation() or None)
    _verify_critical(folder,data,manifest)
    return data


def verify(folder,manifest,*,all_files=False,keyed=()):
    saved=None if all_files else partial_snapshot.current_preparation()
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
            from crs_tools.repository import repository_metadata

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


def verify_working_directory(folder, target):
    marker = target/MARKER
    if (target.is_symlink() or target.resolve() != target or marker.is_symlink()
            or not marker.is_file() or marker.read_bytes() != (folder/'xml'/MARKER).read_bytes()):
        raise ValueError('Working directory belongs to another partial baseline')
