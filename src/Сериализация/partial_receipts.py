"""Immutable partial submissions and verified local baseline promotion.

Unchanged data uses a compiler-free path. Incoming content/structure changes
use a verified ibcmd export and explicit recovery of clean working files.
No repository write occurs during promotion.
"""
from frozen_inputs import frozen_file
import copy
import os
from pathlib import Path
import uuid
from xml.etree import ElementTree as ET

import commit_artifacts
import configuration_export as export
from export_snapshot import expected_versions,version_map
import cf_records
from packet_builder import payload_digest
import partial_baseline as partial
import partial_compilation
import partial_refresh
import partial_form_files
import partial_incoming
import partial_resource_files
import partial_vendor_support
import repository_baseline as baseline
import repository_cache
import workspace_index
import repository_metadata
import resource_limits as limits


KIND='partial-baseline-update'


def submitted(directory,review):
    rows=review.get('submitted_files')
    root_plan=partial_resource_files.root_control_paths(review) or partial_resource_files.root_control_paths(review.get('structure',{}))
    if not isinstance(rows,dict) or not (rows or root_plan):raise ValueError('Reprepare partial packet with a submitted XML snapshot')
    expected={name:{k:row[k] for k in ('bytes','sha256')} for name,row in rows.items()}
    if partial.scan(directory)!=expected:raise ValueError('Submitted partial XML snapshot was modified')
    return rows


def register(request,dto,payload):
    """Bind the exact whole-file submission to one reviewed native packet."""
    directory=Path(request['compilation_directory']).resolve()
    review,actual=commit_artifacts.read_document(directory/'review.json')
    if actual!=request['review_sha256']:raise ValueError('Partial compilation review changed')
    if review.get('kind')=='partial-structure-compilation':
        import partial_structure_receipts
        return partial_structure_receipts.register(request,dto,payload,review)
    if (review.get('kind')!='partial-compilation' or review.get('has_changes') is not True
            or dto['review']['packet_sha256']!=payload_digest(payload)
            or dto['review']['compilation_sha256']!=request['review_sha256']):
        raise ValueError('Partial packet differs from reviewed compilation')
    rows=submitted(directory/'submitted',review)
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        basis,coverage=baseline.read_with_coverage(cache.directory)
        state,cf=cache.load_state()
        if (basis.get('kind')!='partial' or basis['baseline_id']!=review['baseline_id']
                or state['generation']!=review['cache_generation'] or state['cf_sha256']!=review['source_cf_sha256']
                or basis['cache_generation']!=state['generation']):
            raise ValueError('Partial baseline changed before saving receipt')
        if limits.file_digest(cf.parent/'repository-state.json')!=review['source_state_sha256']:
            raise ValueError('Partial source state was modified')
        if limits.file_digest(directory/'compiled.cf')!=review['compiled_cf_sha256']:
            raise ValueError('Partial compiled CF was modified')
        owners=set(review['object_ids'])
        replacement=partial_vendor_support.submitted_replacement(coverage,directory/'submitted',rows)
        file_rows=partial_resource_files.resolve(coverage,Path(basis['baseline_directory']),rows)['files']
        expected_files={name for name,row in file_rows.items() if owners & set(row['owner_ids'])}
        if not replacement:expected_files.difference_update(coverage.get('vendor_support',{}))
        if set(rows)!=expected_files or any(rows[name]['owner_ids']!=file_rows[name]['owner_ids'] for name in rows):
            raise ValueError('Submitted partial owner file coverage changed')
        changed=set(review['changed_records'])
        protected=partial_vendor_support.protected_records(coverage)-replacement.keys()
        if coverage['objects'][state['root_id']]['definition'] is None:
            protected.add(state['root_id'])
        if not changed or changed & (repository_cache.SERVICE|protected) or not changed<=coverage['entries'].keys():
            raise ValueError('Invalid partial receipt native changes')
        wanted={coverage['entries'][name]['owner_id'] for name in changed}
        if set(dto['changed_ids'])!=wanted or dto['new_ids'] or dto['removed_ids']:
            raise ValueError('Partial receipt packet scope changed')
        targets=cf_records.read_records(directory/'compiled.cf',changed)
        partial_vendor_support.verify_replacement(coverage,replacement,changed,targets)
        expected={name:value for name,value in state['entries'].items() if name not in repository_cache.SERVICE}
        expected.update({name:repository_cache.digest(raw) for name,raw in targets.items()})
        objects={oid:copy.deepcopy(state['objects'][oid]) for oid in wanted}
        proofs={row['id']:row for row in dto['verification']}
        packed=dto.get('source_metadata_revision')==6
        for row in dto['descriptions']:
            oid=row['id'];objects[oid]['local']=repository_metadata.cached_version(row['local'],packed=packed)
            if (row['class_id'],row['parent_id'])!=(objects[oid]['class_id'],objects[oid]['parent_id']):
                raise ValueError('Partial receipt changed object identity')
            if proofs[oid]['body_sha256']!=expected[oid]:raise ValueError('Partial receipt body proof changed')
        sent_streams={row['name'] for row in dto['externals'] if row['action']==1}
        if sent_streams!=changed-wanted:raise ValueError('Partial receipt changed stream coverage')
        for row in dto['externals']:
            oid=row['object_id'];name=row['name'];original=objects[oid]['externals']
            if name not in original or row['action'] not in (0,1):raise ValueError('Partial receipt changed stream topology')
            version=repository_metadata.cached_version(row['version'],packed=packed)
            if name in protected and (row['action']!=0 or version!=original[name]):
                raise ValueError('Partial receipt changed vendor support version: '+name)
            if name in replacement and version==original[name]:
                raise ValueError('Replacement vendor support kept its source version: '+name)
            original[name]=version
            if row['action']==1:
                proof=next(p for p in proofs[oid]['streams'] if p['name']==name)
                if name not in targets or proof.get('sha256')!=expected[name]:raise ValueError('Partial receipt stream proof changed')
        return store(request,dto,payload,review,rows,state,basis,cache,expected,objects)


def store(request,dto,payload,review,rows,state,basis,cache,expected,objects,*,structure=None):
    """Publish one immutable receipt while the caller holds the cache lock."""
    directory=Path(request['compilation_directory']).resolve()
    working=baseline.editable_directory(basis);old_marker=(Path(basis['baseline_directory'])/partial.MARKER).read_bytes()
    promoted_rows=review['submitted_files']
    if structure:
        control=partial_resource_files.root_control_paths(structure)
        promoted_rows={name:row for name,row in promoted_rows.items() if name not in control}
    if rows!=promoted_rows:raise ValueError('Partial receipt file scope changed')
    if (working/partial.MARKER).is_symlink() or (working/partial.MARKER).read_bytes()!=old_marker:
        raise ValueError('Partial working marker changed')
    originals=partial_compilation.unprojected_files(directory,review)
    if not originals.keys()<=rows.keys():raise ValueError('Partial projected file escapes receipt scope')
    key=uuid.uuid4().hex;folder=cache.directory/'pending'/key;folder.mkdir(parents=True)
    (folder/'submitted').mkdir()
    partial.copy_files(directory/'submitted',folder/'submitted',rows)
    submitted(folder/'submitted',dict(review,submitted_files=rows))
    if originals:
        from export_snapshot import write_files

        write_files(folder/'unprojected',originals,exclusive=True)
    receipt=dict(schema=1,kind=KIND,receipt_id=key,baseline_id=basis['baseline_id'],repository_id=state['repository_id'],
        root_id=state['root_id'],platform=state['platform'],source_version=dto['repository_version'],
        working_directory=str(working),old_marker_sha256=repository_cache.digest(old_marker),
        packet_sha256=payload_digest(payload),submitted_files=rows,expected_entries=expected,
        expected_objects=baseline.object_versions(objects),source_objects=baseline.object_versions(state['objects']),
        workspace_policy=partial_refresh.POLICY)
    if review.get('inline_changes') or structure or originals:receipt['refresh_representations']=True
    if originals:receipt['projected_reference_files']=review['projected_reference_files']
    if structure:receipt['structure']=structure
    partial.json_file(folder/'receipt.json',receipt)
    # Recheck immutable inputs after copying; publication never reads later
    # working edits to reconstruct what was sent.
    submitted(directory/'submitted',review)
    if limits.file_digest(directory/'review.json')!=request['review_sha256']:raise ValueError('Partial review changed during receipt registration')
    result=dict(kind=KIND,cache_directory=str(cache.directory),receipt_id=key,
        receipt_sha256=limits.file_digest(folder/'receipt.json'),executable=request['executable'],python=request['python'],
        workspace_policy=partial_refresh.POLICY)
    if receipt.get('refresh_representations'):result['refresh_representations']=True
    return result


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
            partial_refresh.apply(path.parent,Path(basis['baseline_directory']),updates,resolved=resolved)
        elif basis.get('workspace_updates_sha256'):
            if receipt.get('workspace_policy')!=partial_refresh.POLICY:raise ValueError('Receipt does not authorize clean workspace refresh')
            updates=Path(basis['manifest_file']).parent/'workspace-updates.json'
            if limits.file_digest(updates)!=basis['workspace_updates_sha256']:raise ValueError('Partial workspace update plan was modified')
            partial_refresh.apply(path.parent,Path(basis['baseline_directory']),commit_artifacts.load(updates))
        temporary=path.parent/('.crs-marker-'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('xb') as target:target.write(raw)
            check_marker(receipt,raw)
            os.replace(str(temporary),str(path))
        finally:
            if temporary.exists():temporary.unlink()
    return dict(basis,updated=True,committed=True)


def dump_info(raw,state,*,permitted=()):
    """Refresh administrative versions without writing application XML rules."""
    wanted=expected_versions(state)
    present=version_map({'ConfigDumpInfo.xml':raw})
    if present.keys()-wanted.keys() or wanted.keys()-present.keys()-set(permitted):
        raise ValueError('Partial dump info inventory changed')
    root=ET.fromstring(raw)
    for row in root.iter(export.D+'Metadata'):
        if row.get('configVersion') is not None:row.set('configVersion',wanted[row.get('id')])
    updated=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    partial.check_dump_versions(version_map({'ConfigDumpInfo.xml':updated}),wanted,permitted)
    return updated


def advance(request,cache,pending,receipt,basis):
    """Called under the common baseline/cache lock after receipt authentication."""
    refresh_allowed=(receipt.get('workspace_policy')==partial_refresh.POLICY
                     and request.get('workspace_policy')==partial_refresh.POLICY)
    if basis.get('receipt_id')==receipt['receipt_id'] and basis.get('workspace_updates_sha256') and not refresh_allowed:
        raise ValueError('Approved context does not authorize clean workspace refresh')
    if basis.get('receipt_id')==receipt['receipt_id']:
        try:return finish_marker(receipt,basis)
        except partial_refresh.WorkspaceConflict as error:
            import workspace_recovery
            workspace_recovery.capture(cache,receipt,request['receipt_sha256'],basis,error.paths)
            raise
    if basis['baseline_id']!=receipt['baseline_id'] or basis.get('kind')!='partial':
        raise ValueError('Active partial baseline changed; refusing to replace it')
    if basis['working_directory']!=receipt['working_directory']:raise ValueError('Partial receipt workspace changed')
    check_marker(receipt)
    submitted(pending/'submitted',receipt)
    state,_,cf=cache.load_metadata()
    if state['generation']!=request['generation']:raise ValueError('Cache changed before partial baseline promotion')
    if any(state[k]!=receipt[k] for k in ('repository_id','root_id','platform')):raise ValueError('Partial receipt belongs to another repository')
    if state['repository_version']==receipt['source_version']:raise ValueError('Repository has not confirmed a new version')
    entries={name:value for name,value in state['entries'].items() if name not in repository_cache.SERVICE}
    wanted={oid for oid in receipt['expected_objects']}
    wanted.update(name for row in receipt['expected_objects'].values() for name in row['externals'])
    expected_ids=set(receipt['source_objects'])
    removed_support=()
    if receipt.get('structure'):
        expected_ids.difference_update(receipt['structure']['removed_ids']);expected_ids.update(receipt['structure']['new_ids'])
        removed_support=receipt['structure'].get('vendor_support_delta',{}).get('removed',())
    if (not wanted<=entries.keys() or any(entries[name]!=receipt['expected_entries'][name] for name in wanted)
            or set(receipt.get('structure',{}).get('removed_ids',[])) & state['objects'].keys()
            or set(removed_support)&entries.keys()):
        raise ValueError('Received partial native contents differ from submission; baseline retained')
    if request.get('refresh_representations',False)!=receipt.get('refresh_representations',False):
        raise ValueError('Partial representation refresh differs from reviewed effect')
    incoming=(entries!=receipt['expected_entries'] or state['objects'].keys()!=expected_ids
              or receipt.get('refresh_representations',False))
    if incoming and not refresh_allowed:
        raise ValueError('Received partial native contents differ from old receipt; baseline retained')
    objects=baseline.object_versions(state['objects'])
    for oid,row in objects.items():
        source=receipt['source_objects'].get(oid);expected=receipt['expected_objects'].get(oid)
        # Unselected version-only changes are safe when their raw contents and
        # complete stream topology are unchanged. Incoming content is exported
        # only for receipts whose reviewed effect includes clean-file updates.
        if expected is not None and row!=expected or expected is None and source is not None and (
                (row['class_id'],row['parent_id'])!=(source['class_id'],source['parent_id'])):
            raise ValueError('Received partial object versions differ from submission; baseline retained')
    if not receipt['expected_objects'].keys()<=objects.keys():
        raise ValueError('Received partial submitted object is missing; baseline retained')
    source_folder=Path(basis['manifest_file']).parent
    original=partial.verify(source_folder,basis)
    root=state['root_id']
    root_version=receipt['expected_objects'].get(root,receipt['source_objects'][root])['local']
    native_root_changes=None
    opaque_root=original['objects'][root]['definition'] is None
    root_changed=entries.get(root)!=receipt['expected_entries'][root] or state['objects'][root]['local']!=root_version
    root_streams=set()
    if root not in receipt['expected_objects']:
        codecs=partial_incoming.ROOT_STREAM_CODECS if opaque_root else {'StandaloneContent'}
        root_streams=partial_incoming.root_stream_scope(receipt['source_objects'][root]['externals'],
            state['objects'][root]['externals'],receipt['expected_entries'],entries,codecs=codecs)
    if root_streams or (opaque_root and root_changed):
        problem=('Received opaque configuration root changed during submission' if opaque_root else
                 'Cannot verify incoming configuration root resource')
        if not incoming or not refresh_allowed:
            raise ValueError(problem)
        try:
            native_root_changes=partial_incoming.verify_root_changes(original,receipt,state,Path(basis['base_cf']),cf,
                stream_scope=None if opaque_root and root_changed else root_streams)
        except ValueError as error:
            raise ValueError(problem+': '+str(error)) from error
    if original.get('opaque_vendor_streams'):
        prior=receipt['source_objects'][root]['externals']
        received=state['objects'][root]['externals']
        for key in partial_vendor_support.protected_records(original):
            if entries.get(key)!=receipt['expected_entries'][key] or received.get(key)!=prior[key]:
                raise ValueError('Received opaque vendor support changed during submission: '+key)
    data=copy.deepcopy(original)
    key=uuid.uuid4().hex;folder=cache.directory/'baselines'/key;folder.mkdir(parents=True);xml=folder/'xml'
    updates=[]
    conflict=None
    if incoming:
        data=partial_refresh.freeze(request,receipt,state,cf,folder,original,source_folder,pending,
            native_root_changes=native_root_changes)
        try:updates=partial_refresh.plan(Path(basis['working_directory']),original,data,receipt['submitted_files'],
            obsolete_files=receipt.get('structure',{}).get('obsolete_workspace_files'),
            projected=receipt.get('projected_reference_files'))
        except partial_refresh.WorkspaceConflict as error:conflict=error;updates=error.updates
    else:
        freeze_unchanged(data,state,source_folder,pending,receipt,xml)
    data['cache_index_sha256'] = cache.index_checksum(state['generation'])
    workspace_index.write_coverage(folder,data);coverage_sha=limits.file_digest(folder/'coverage.json')
    partial.json_file(xml/partial.MARKER,dict(schema=1,baseline_id=key,coverage_sha256=coverage_sha))
    manifest={k:v for k,v in basis.items() if k not in ('base_cf','baseline_directory','manifest_file','workspace_updates_sha256','xml_retention')}
    manifest.update(baseline_id=key,repository_version=state['repository_version'],cache_generation=state['generation'],
        cf_sha256=state['cf_sha256'],coverage_sha256=coverage_sha,coverage_file=str(folder/'coverage.json'),
        receipt_id=receipt['receipt_id'],working_directory_created=False,export_counts=data['counts'],
        file_count=len(data['files']),object_count=len(data['objects']))
    if updates:
        partial.json_file(folder/'workspace-updates.json',updates)
        manifest['workspace_updates_sha256']=limits.file_digest(folder/'workspace-updates.json')
    partial.verify(folder,manifest)
    submitted(pending/'submitted',receipt);check_marker(receipt)
    if limits.file_digest(cf)!=state['cf_sha256']:raise ValueError('Partial cache CF changed before baseline publication')
    if conflict is not None:
        import workspace_recovery
        workspace_recovery.capture(cache,receipt,request['receipt_sha256'],baseline.store(cache,folder,manifest),conflict.paths)
        raise conflict
    published=baseline.publish(cache,folder,manifest)
    try:return finish_marker(receipt,published)
    except partial_refresh.WorkspaceConflict as error:
        import workspace_recovery
        workspace_recovery.capture(cache,receipt,request['receipt_sha256'],published,error.paths)
        raise


def freeze_unchanged(data,state,source_folder,pending,receipt,xml):
    data.pop('refresh',None)
    data.pop('shared_directories',None)
    xml.mkdir()
    original_files=set(data['files'])
    partial_resource_files.apply_submission(data,receipt['submitted_files'],source_folder/'xml')
    # Copy incrementally, verifying every frozen input. Never retain all XML
    # files in memory and never alias a writable working inode.
    for name,row in data['files'].items():
        if name in receipt['submitted_files'] and name in original_files:
            frozen_file(source_folder/'xml',name,row)
        source=pending/'submitted' if name in receipt['submitted_files'] else source_folder/'xml'
        selected=receipt['submitted_files'].get(name,row)
        frozen_file(source,name,selected)
        if name=='ConfigDumpInfo.xml':
            raw=dump_info((source/name).read_bytes(),state,
                          permitted=partial_vendor_support.partial_version_gaps(data))
            (xml/name).write_bytes(raw)
            row.update(bytes=len(raw),sha256=repository_cache.digest(raw))
        else:
            partial.copy_files(source,xml,{name:selected});row.update(bytes=selected['bytes'],sha256=selected['sha256'])
    versions={oid:row['local'] for oid,row in state['objects'].items()}
    for row in state['objects'].values():versions.update(row['externals'])
    for name,row in data['entries'].items():row['version']=versions.get(name)
    for oid,row in data['objects'].items():row['local_version']=state['objects'][oid]['local']
    data.update(repository_version=state['repository_version'],cache_generation=state['generation'],cf_sha256=state['cf_sha256'])
