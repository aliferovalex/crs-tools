"""Local conflict snapshots and resumable resolution after a confirmed put.

This module never contacts a repository or compiles application data. A merged
working file remains a local edit over the verified incoming native baseline.
"""
from crs_tools.storage.frozen_inputs import frozen_file, relative as relative_path
from pathlib import Path
import os
import uuid

from crs_tools.changes import commit_artifacts as artifacts
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace.partial_receipt_store import KIND
from crs_tools.changes import partial_refresh as refresh
from crs_tools.changes import preparation_journal as journal
from crs_tools.workspace import baseline_publication, baseline_reader
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits as limits


def marker_path(receipt):
    working=Path(receipt['working_directory'])
    path=working/partial.MARKER
    if working.is_symlink() or path.is_symlink() or working.resolve()!=working or path.resolve().parent!=working:
        raise ValueError('Unsafe partial working marker')
    return path


def check_marker(receipt,new=None):
    path=marker_path(receipt);raw=path.read_bytes()
    if repository_cache.digest(raw)!=receipt['old_marker_sha256'] and raw!=new:
        raise ValueError('Partial working marker changed; refusing to overwrite it')
    return path,raw


def finish_marker(receipt,basis,*,resolution=None):
    """Recover a crash between baseline pointer and workspace marker publication."""
    raw=(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
    path,current=check_marker(receipt,raw)
    if current!=raw:
        if resolution is not None:
            updates,resolved=resolution
            refresh.apply(path.parent,Path(basis['baseline_directory']),updates,resolved=resolved)
        elif basis.get('workspace_updates_sha256'):
            if receipt.get('workspace_policy')!=refresh.POLICY:raise ValueError('Receipt does not authorize clean workspace refresh')
            updates=Path(basis['manifest_file']).parent/'workspace-updates.json'
            if limits.file_digest(updates)!=basis['workspace_updates_sha256']:raise ValueError('Partial workspace update plan was modified')
            refresh.apply(path.parent,Path(basis['baseline_directory']),artifacts.load(updates))
        temporary=path.parent/('.crs-marker-'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('xb') as target:target.write(raw)
            check_marker(receipt,raw)
            os.replace(str(temporary),str(path))
        finally:
            if temporary.exists():temporary.unlink()
    return dict(basis,updated=True,committed=True)


def source_basis(cache,receipt):
    folder=cache.directory/'baselines'/partial.key(receipt['baseline_id'])
    manifest=artifacts.load(folder/'manifest.json');data=partial.verify(folder,manifest)
    if limits.file_digest(folder/'xml'/partial.MARKER)!=receipt['old_marker_sha256']:
        raise ValueError('Original partial conflict baseline was modified')
    return folder,data


def capture(cache,receipt,receipt_sha,basis,paths):
    """Freeze base/local/incoming whole files before reporting a conflict."""
    source,old=source_basis(cache,receipt);target=Path(basis['manifest_file']).parent
    current=partial.verify(target,basis);working=Path(receipt['working_directory'])
    key=uuid.uuid4().hex;pending=cache.directory/'pending'/partial.key(receipt['receipt_id'])
    folder=pending/'conflicts'/key;folder.mkdir(parents=True);rows=[];total=0
    aliases={os.path.normcase(name):name for name in old['files']}
    projected=receipt.get('projected_reference_files',{})
    for name in sorted(set(paths)):
        original=aliases.get(os.path.normcase(name),name)
        if (name in receipt['submitted_files'] and name not in projected
                or original not in old['files'] and name not in current['files']):
            raise ValueError('Invalid partial conflict file scope')
        if name in projected:
            before=projected[name]
            partial.copy_files(pending/'unprojected',folder/'base',{name:before})
        else:
            before=old['files'].get(original)
            if before is not None:partial.copy_files(source/'xml',folder/'base',{original:before})
        incoming=current['files'].get(name)
        if incoming is not None:partial.copy_files(target/'xml',folder/'incoming',{name:incoming})
        path=refresh.working_file(working,name);local=None
        if path.is_file():
            size=path.stat().st_size;total+=size
            if size>limits.get('export_file_bytes') or total>limits.get('export_total_bytes'):
                raise ValueError('Local conflict files exceed export byte limits')
            local=dict(bytes=size,sha256=limits.file_digest(path))
            partial.copy_files(working,folder/'local',{name:local})
        rows.append(dict(path=name,base=before,local=local,incoming=incoming))
    data=dict(schema=1,kind='partial-workspace-conflict',report_id=key,receipt_id=receipt['receipt_id'],
        receipt_sha256=receipt_sha,candidate_id=basis['baseline_id'],candidate_manifest_sha256=limits.file_digest(target/'manifest.json'),
        working_directory=str(working),files=rows)
    checksum=artifacts.seal(folder/'conflict.json',data)
    journal.atomic(pending/'conflict.json',dict(report_id=key,sha256=checksum))
    return dict(conflict_file=str(folder/'conflict.json'),conflict_sha256=checksum)


def context(request):
    cache=repository_cache.Cache(request['cache_directory']);key=partial.key(request['receipt_id'])
    pending=cache.directory/'pending'/key;raw=artifacts.read_raw(pending/'receipt.json')
    if repository_cache.digest(raw)!=request['receipt_sha256']:raise ValueError('Partial recovery receipt checksum mismatch')
    receipt=artifacts.decode(raw)
    if (receipt.get('kind')!=KIND or receipt['receipt_id']!=key
            or receipt['packet_sha256']!=request['packet_sha256']
            or receipt.get('workspace_policy')!=refresh.POLICY or request.get('workspace_policy')!=refresh.POLICY):
        raise ValueError('Prepared context does not authorize partial workspace recovery')
    binding=request['binding']
    if any(receipt[k]!=binding[k] for k in ('repository_id','platform')):raise ValueError('Recovery belongs to another repository')
    return cache,pending,receipt


def saved_report(receipt,pending,expected=None):
    locator=artifacts.load(pending/'conflict.json');folder=pending/'conflicts'/partial.key(locator['report_id'])
    if expected is not None and expected!=locator['sha256']:raise ValueError('Conflict report changed; inspect conflicts again')
    report=artifacts.unseal(folder/'conflict.json',locator['sha256'])
    if (report['kind']!='partial-workspace-conflict' or report['report_id']!=locator['report_id']
            or report['receipt_id']!=receipt['receipt_id'] or report['receipt_sha256']!=limits.file_digest(pending/'receipt.json')):
        raise ValueError('Conflict report belongs to another preparation')
    return folder,report,locator['sha256']


def candidate(cache,receipt,pending,expected=None,*,snapshot=None):
    folder,report,checksum=snapshot or saved_report(receipt,pending,expected)
    target=cache.directory/'baselines'/partial.key(report['candidate_id']);raw=artifacts.read_raw(target/'manifest.json')
    if repository_cache.digest(raw)!=report['candidate_manifest_sha256']:raise ValueError('Conflict candidate manifest was modified')
    manifest=artifacts.decode(raw)
    if (manifest['receipt_id']!=receipt['receipt_id'] or manifest['working_directory']!=receipt['working_directory']
            or any(manifest[k]!=receipt[k] for k in ('repository_id','platform','root_id'))):
        raise ValueError('Invalid conflict candidate binding')
    partial.verify(target,manifest)
    for row in report['files']:
        name=relative_path(row['path'])
        if row['base'] is not None:frozen_file(folder/'base',name,row['base'])
        elif (folder/'base'/name).exists():raise ValueError('New conflict path has an unexpected base file')
        if row['incoming'] is not None:frozen_file(folder/'incoming',name,row['incoming'])
        elif (target/'xml'/name).exists():raise ValueError('Deleted conflict file is present in the candidate')
        if row['local'] is not None:frozen_file(folder/'local',name,row['local'])
    active=baseline_reader.read(cache.directory)
    if active['baseline_id'] not in (receipt['baseline_id'],manifest['baseline_id']):raise ValueError('Another baseline is active; recovery retained')
    basis=dict(manifest,manifest_file=str(target/'manifest.json'),baseline_directory=str(target/'xml'),
               base_cf=str(cache.directory/'generations'/manifest['cache_generation']/'base.cf'))
    check_marker(receipt,(target/'xml'/partial.MARKER).read_bytes())
    return folder,report,basis,active,checksum


def inspect(request):
    cache,pending,receipt=context(request)
    with cache.locked():
        snapshot=saved_report(receipt,pending) if (pending/'conflict.json').exists() else None
        active=baseline_reader.read(cache.directory)
        rediscovered=(active.get('receipt_id')==receipt['receipt_id']
                      and (snapshot is None or snapshot[1]['candidate_id']!=active['baseline_id']))
        if request.get('refresh') or snapshot is None or rediscovered:
            if rediscovered:basis=active
            elif snapshot is not None:_,_,basis,_,_=candidate(cache,receipt,pending,snapshot=snapshot)
            else:raise ValueError('No saved partial conflict candidate for this preparation')
            paths=[];working=Path(receipt['working_directory'])
            done=(working/partial.MARKER).read_bytes()==(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
            if not done:
                _,old=source_basis(cache,receipt);data=partial.verify(Path(basis['manifest_file']).parent,basis)
                try:refresh.plan(working,old,data,receipt['submitted_files'],
                    obsolete_files=receipt.get('structure',{}).get('obsolete_workspace_files'),
                    projected=receipt.get('projected_reference_files'))
                except refresh.WorkspaceConflict as error:paths=error.paths
                if snapshot is not None and not rediscovered:paths=sorted(set(paths)|{row['path'] for row in snapshot[1]['files']})
            capture(cache,receipt,request['receipt_sha256'],basis,paths)
        folder,report,basis,active,checksum=candidate(cache,receipt,pending)
        working=Path(receipt['working_directory']);files=[]
        for row in report['files']:
            name=row['path'];path=refresh.working_file(working,name)
            current=limits.file_digest(path) if path.is_file() else None
            files.append(dict(path=name,working_file=str(path),base_file=str(folder/'base'/name) if row['base'] else None,local_file=str(folder/'local'/name) if row['local'] else None,
                incoming_file=str(folder/'incoming'/name) if row['incoming'] else None,base_sha256=row['base']['sha256'] if row['base'] else None,
                local_sha256=row['local']['sha256'] if row['local'] else None,incoming_sha256=row['incoming']['sha256'] if row['incoming'] else None,
                current_local_sha256=current,local_changed_since_snapshot=current!=(row['local']['sha256'] if row['local'] else None)))
        done=(working/partial.MARKER).read_bytes()==(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
        return dict(conflict_file=str(folder/'conflict.json'),conflict_sha256=checksum,files=files,
            candidate_id=basis['baseline_id'],repository_version=basis['repository_version'],baseline_active=active['baseline_id']==basis['baseline_id'],
            workspace_updated=done,repository_writes=False,commit_replayed=False)


def selection_fingerprint(rows):return repository_cache.digest(journal.encoded(sorted(rows,key=lambda row:row['path'])))


def stage_resolution(folder,report,basis,receipt,rows):
    selected={row['path']:row for row in rows}
    if len(selected)!=len(rows) or set(selected)!={row['path'] for row in report['files']}:raise ValueError('Resolve every conflict path exactly once')
    working=Path(receipt['working_directory']);root=folder/('resolution-'+uuid.uuid4().hex);root.mkdir()
    result=[];total=0
    for name,row in sorted(selected.items()):
        path=refresh.working_file(working,name);checksum=limits.file_digest(path) if path.is_file() else None
        if checksum!=row['expected_local_sha256']:raise ValueError('Local conflict file changed: '+name)
        if row['choice']=='local':source=path if checksum is not None else None
        elif row['choice']=='incoming':
            evidence=next(item['incoming'] for item in report['files'] if item['path']==name)
            source=frozen_file(Path(basis['baseline_directory']),name,evidence) if evidence is not None else None
        elif row['choice']=='file':source=Path(row['source_file'])
        else:raise ValueError('Unknown local resolution choice')
        desired=None;size=0
        if source is not None:
            size=source.stat().st_size
            total+=size
            if size>limits.get('export_file_bytes') or total>limits.get('export_total_bytes'):raise ValueError('Resolved files exceed export byte limits')
            desired=limits.file_digest(source)
            if row['choice']=='local' and desired!=checksum:raise ValueError('Local conflict file changed while staging: '+name)
            if row['choice']=='file' and desired!=row['source_sha256']:raise ValueError('Merged file checksum changed')
            destination=root/'files'/name;destination.parent.mkdir(parents=True,exist_ok=True)
            import shutil
            with source.open('rb') as incoming,destination.open('xb') as outgoing:shutil.copyfileobj(incoming,outgoing,1024*1024)
            if limits.file_digest(destination)!=desired:raise ValueError('Resolved file changed while staging')
        result.append(dict(path=name,before_sha256=checksum,after_sha256=desired,bytes=size,source='resolved'))
    return root,result


def resolve(request):
    cache,pending,receipt=context(request)
    with cache.locked():
        folder,report,basis,active,checksum=candidate(cache,receipt,pending,request['conflict_sha256'])
        fingerprint=selection_fingerprint(request['resolutions']);plan_file=folder/'resolution.json'
        if plan_file.exists():
            resolution=artifacts.unseal(plan_file)
            if resolution['selection_sha256']!=fingerprint:raise ValueError('Resolution already staged; refresh conflict snapshots for another selection')
        else:
            state,_,cf=cache.load_metadata()
            if (state['generation'],state['cf_sha256'])!=(basis['cache_generation'],basis['cf_sha256']):raise ValueError('Cache changed since conflict snapshot; refresh the incoming basis first')
            source,old=source_basis(cache,receipt);data=partial.verify(Path(basis['manifest_file']).parent,basis)
            root,chosen=stage_resolution(folder,report,basis,receipt,request['resolutions'])
            chosen_paths={row['path'] for row in chosen}
            excluded=set(receipt['submitted_files'])|chosen_paths
            projected={name:row for name,row in receipt.get('projected_reference_files',{}).items() if name not in chosen_paths}
            clean=refresh.plan(Path(receipt['working_directory']),old,data,excluded,
                obsolete_files=receipt.get('structure',{}).get('obsolete_workspace_files'),projected=projected)
            resolution=dict(schema=1,selection_sha256=fingerprint,conflict_sha256=checksum,
                directory=root.name,updates=clean+chosen)
            artifacts.seal(plan_file,resolution)
        if resolution['conflict_sha256']!=checksum:raise ValueError('Resolution belongs to another conflict report')
        resolved=folder/relative_path(resolution['directory'])/'files'
        if resolved.resolve().parent.parent!=folder.resolve():raise ValueError('Unsafe resolution directory')
        # A completed retry does not overwrite later edits or demand the merged
        # source file again. An incomplete retry still checks the pinned cache.
        done=(Path(receipt['working_directory'])/partial.MARKER).read_bytes()==(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
        if not done:
            state,_,cf=cache.load_metadata()
            if (state['generation'],state['cf_sha256'])!=(basis['cache_generation'],basis['cf_sha256']):raise ValueError('Cache changed before conflict resolution')
            if active['baseline_id']!=basis['baseline_id']:
                baseline_publication.publish(cache,Path(basis['manifest_file']).parent,{k:v for k,v in basis.items() if k not in ('manifest_file','baseline_directory','base_cf')})
        result=finish_marker(receipt,basis,resolution=(resolution['updates'],resolved))
        return dict(updated=result['updated'],baseline_id=result['baseline_id'],repository_version=result['repository_version'],
            workspace_updated=True,already_resolved=done,repository_writes=False,commit_replayed=False)
