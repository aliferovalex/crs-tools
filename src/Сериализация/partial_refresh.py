"""Reconcile confirmed incoming CF changes with a sparse workspace.

ibcmd exports current application data. Only proven unchanged representations
and the exact submitted owner files replace its outputs. Working-file updates
are planned before publication and recovered under the baseline marker fence.
"""
from frozen_inputs import frozen_bytes, frozen_file, relative as relative_path
import os
from pathlib import Path
import stat
import uuid

import cf_records, ibcmd_backend
import native_streams
import partial_baseline as partial
import repository_cache
import resource_limits as limits
import partial_form_files
import partial_resource_files
import partial_incoming
import standalone_exchange
import xml_compare


POLICY='update_clean_unselected_files'


class WorkspaceConflict(ValueError):
    def __init__(self,paths,updates=None):
        self.paths=sorted(paths)
        self.updates=updates or []
        super().__init__('Workspace update conflicts with local files: '+', '.join(self.paths))


def restore_standalone(current,old,received,state,receipt,source):
    """Keep a verified standalone file if the exporter has lost its decoder context."""
    name=standalone_exchange.PATH
    if name not in old['files'] or name in current['files']:return
    routes=partial_resource_files.root_resource_routes(old)
    keys={key for key,route in routes.items() if route['path']==name}
    if not keys:return
    key,=keys
    entry=current['entries'].get(key);prior=old['entries'][key]
    if (entry is None or entry['version']!=prior['version']
            or state['entries'][key]!=receipt['expected_entries'].get(key)
            or native_streams.decoder_context('Configuration',{key},current['entries'],required=False)):
        return
    row=old['files'][name]
    if (entry['owner_id']!=prior['owner_id'] or entry['outputs'] or (received/name).exists()
            or len(current['files'])>=limits.get('export_files')
            or sum(item['bytes'] for item in current['files'].values())+row['bytes']>limits.get('export_total_bytes')):
        raise ValueError('Cannot retain verified standalone export')
    partial.copy_files(source,received,{name:row})
    current['files'][name]=dict(row)
    entry.update(status='supported',outputs=[name],reason='Retained standalone export with unchanged native bytes')


def restore_retained_root_resources(current,old,received,cf,receipt,source,platform):
    proofs=receipt.get('structure',{}).get('retained_root_resources',{})
    if not proofs:return
    partial_resource_files.verify_retained_root_resources(proofs,lambda keys:cf_records.read_records(cf,keys),
        {key:current['entries'].get(key,{}).get('version') for key in proofs},platform)
    total=sum(row['bytes'] for row in current['files'].values())
    for key,proof in proofs.items():
        name=proof['path'];entry=current['entries'][key];prior=old['entries'][key]
        row=old['files'][name]
        if (receipt['expected_entries'].get(key)!=proof['sha256'] or entry['owner_id']!=prior['owner_id']
                or prior['version']!=proof['version'] or prior['outputs']!=[name]):
            raise ValueError('Cannot retain verified root resource ownership: '+key)
        if name in current['files']:
            found=current['files'][name]
            if entry['outputs']!=[name] or found['owner_ids']!=row['owner_ids']:
                raise ValueError('Incoming root resource output changed ownership: '+name)
            original=frozen_bytes(source,name,row)
            exported=frozen_bytes(received,name,found)
            if not xml_compare.file_equal(name,original,exported):
                raise ValueError('Incoming retained root resource differs from its verified XML: '+name)
            continue
        if (entry['outputs'] or (received/name).exists() or len(current['files'])>=limits.get('export_files')
                or total+row['bytes']>limits.get('export_total_bytes')):
            raise ValueError('Cannot restore retained root resource output: '+name)
        partial.copy_files(source,received,{name:row})
        current['files'][name]=dict(row);total+=row['bytes']
        entry.update(status='supported',outputs=[name],reason='Verified retained root resource')


def freeze(request,receipt,state,cf,folder,old,source_folder,pending,*,native_root_changes=None):
    """Export once, verify coverage, retain proven representations file by file."""
    received=folder/'received'
    exchange=receipt.get('structure',{}).get('standalone_exchange')
    options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),
                 compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(options) as compiler:
        report=compiler.export_configuration(cf,received,state['platform'],allow_partial=True,
            recover_standalone=not (exchange and exchange.get('without_export')))
        current=partial.coverage(state,cf,received,report)
        partial.json_file(folder/'received-report.json',report)
        import copy
        if receipt.get('structure'):
            import partial_structure_receipts
            reference=partial_structure_receipts.reference(old,receipt)
        else:
            reference=copy.deepcopy(old)
            partial_resource_files.apply_submission(reference,receipt['submitted_files'],source_folder/'xml')
        partial_form_files.restore_empty_files(cf,current,reference,received,receipt['submitted_files'],pending,source_folder)
        partial_resource_files.restore_empty_files(cf,current,reference,received,receipt['submitted_files'],pending,source_folder,
            platform=state['platform'])
        restore_standalone(current,old,received,state,receipt,source_folder/'xml')
        restore_retained_root_resources(current,old,received,cf,receipt,source_folder/'xml',state['platform'])
        streams=(native_root_changes or {}).get('native_root_streams',{})
        verified_empty=partial_incoming.verify_root_exports(current,received,streams,cf=cf,compiler=compiler,platform=state['platform'])
        partial_resource_files.restore_incoming_empty_modules(current,received,streams,verified_empty)
    delta=partial_incoming.inspect(reference,current,state,receipt,cf,received,old,source_folder,verified_empty=verified_empty)
    if native_root_changes:
        delta.update(structural=True,**native_root_changes)
    if exchange:
        key=exchange['key']
        standalone_exchange.verify(cf_records.read_records(cf,{key})[key],exchange,version=current['entries'][key]['version'])
    for name,row in receipt['submitted_files'].items():
        found=current['files'].get(name)
        if found is None or found['owner_ids']!=row['owner_ids']:
            raise ValueError('Incoming structure changed submitted file ownership: '+name)
        projected=exchange and name==standalone_exchange.PATH
        if delta['structural'] or projected or name in receipt.get('projected_reference_files',{}):
            before=frozen_bytes(pending/'submitted',name,row)
            if projected:before=standalone_exchange.project(before,exchange)
            after=frozen_bytes(received,name,found)
            if not xml_compare.file_equal(name,before,after):
                raise ValueError('Incoming structure changed submitted representation: '+name)
    producers={name:set() for name in current['files']}
    for key,row in current['entries'].items():
        for name in row['outputs']:producers[name].add(key)
    xml=folder/'xml';xml.mkdir()
    retained=[];incoming=[]
    for name,row in current['files'].items():
        prior=reference['files'].get(name)
        if name in old['files']:frozen_file(source_folder/'xml',name,old['files'][name])
        can_retain=(prior is not None and row['owner_ids']==prior['owner_ids']
            and name!='ConfigDumpInfo.xml' and producers[name] and not producers[name]&repository_cache.SERVICE
            and all(state['entries'][key]==receipt['expected_entries'].get(key)
                    and current['entries'][key]['outputs']==reference['entries'][key]['outputs'] for key in producers[name]))
        if (can_retain and name not in receipt['submitted_files'] and name.endswith('.xml')
                and (receipt.get('refresh_representations') or delta['structural'])):
            before=frozen_bytes(source_folder/'xml',name,prior)
            after=frozen_bytes(received,name,row)
            can_retain=xml_compare.file_equal(name,before,after)
        if name in receipt['submitted_files']:
            source=pending/'submitted';selected=receipt['submitted_files'][name]
        elif can_retain:
            source=source_folder/'xml';selected=prior;retained.append(name)
        else:
            source=received;selected=row
            if name!='ConfigDumpInfo.xml' and (prior is None or row['sha256']!=prior['sha256']):incoming.append(name)
        partial.copy_files(source,xml,{name:selected})
        row.update(bytes=selected['bytes'],sha256=selected['sha256'])
    current['refresh']=dict(kind='verified_incoming_export',retained_files=retained,incoming_files=incoming,structure=delta)
    return current


def working_file(working,name):
    relative_path(name);path=working/name
    if working.is_symlink() or path.is_symlink() or working.resolve()!=working or working not in path.resolve().parents:
        raise ValueError('Unsafe partial workspace path: '+name)
    if path.exists() and not path.is_file():raise ValueError('Partial workspace file is not regular: '+name)
    for ancestor in [path,*path.parents]:
        if ancestor.is_symlink() or ancestor.exists() and getattr(ancestor.lstat(),'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):
            raise ValueError('Partial workspace contains a link or reparse point: '+name)
        if ancestor==working:break
    return path


def plan(working,old,current,selected,*,obsolete_files=None,projected=None,include_dump=False):
    """Sparse absence stays sparse. Divergent local files are never overwritten."""
    result=[];conflicts=[]
    # Inspect the sparse folder once rather than resolving every path in a
    # potentially 100k-file frozen export merely to learn what is checked out.
    local=partial.scan(working);materialized=set()
    local_aliases={os.path.normcase(name) for name in local}
    aliases={os.path.normcase(name):name for name in old['files']}
    targets={os.path.normcase(name) for name in current['files']}
    if len(aliases)!=len(old['files']) or len(targets)!=len(current['files']):
        raise ValueError('Partial file inventory contains filesystem path aliases')
    for name in local.keys()-{'ConfigDumpInfo.xml'}:
        materialized.update(old['files'].get(name,{}).get('owner_ids',[]))
        materialized.update(current['files'].get(name,{}).get('owner_ids',[]))
    projected=projected or {}
    for name,row in current['files'].items():
        if (name=='ConfigDumpInfo.xml' and not include_dump) or name in selected and name not in projected:continue
        if name in current.get('vendor_support',{}) and os.path.normcase(name) not in local_aliases:continue
        prior=projected.get(name) or old['files'].get(aliases.get(os.path.normcase(name),name))
        if prior is not None and row['sha256']==prior['sha256']:continue
        if prior is None and not materialized.intersection(row['owner_ids']):continue
        path=working_file(working,name)
        if prior is not None and not path.exists():continue
        checksum=limits.file_digest(path) if path.is_file() else None
        if checksum==row['sha256']:continue
        before=prior['sha256'] if prior else None
        if checksum!=before:conflicts.append(name)
        result.append(dict(path=name,before_sha256=before,after_sha256=row['sha256'],bytes=row['bytes']))
    retired={name:old['files'][name]['sha256'] for name in old['files'].keys()-current['files'].keys()}
    retired.update(obsolete_files or {})
    for name,before in sorted(retired.items()):
        if name in selected or name=='ConfigDumpInfo.xml':continue
        # A case-only rename on Windows updates one physical file. Never
        # schedule a subsequent unlink through the obsolete spelling.
        if os.path.normcase(name) in targets:continue
        path=working_file(working,name)
        if not path.is_file():continue
        checksum=limits.file_digest(path)
        if checksum!=before:conflicts.append(name)
        result.append(dict(path=name,before_sha256=before,after_sha256=None,bytes=0))
    if conflicts:raise WorkspaceConflict(conflicts,result)
    return result


def apply(working,frozen,updates,*,resolved=None,applied=None):
    """The caller keeps the old workspace marker until all updates finish.

    A retry accepts old or new bytes. A concurrent third version is a conflict,
    so a crash can never cause a later local edit to be overwritten silently.
    """
    pending=[];conflicts=[]
    for row in updates:
        name=row['path'];path=working_file(working,name)
        checksum=limits.file_digest(path) if path.is_file() else None
        if checksum==row['after_sha256']:continue
        if checksum!=row['before_sha256']:conflicts.append(name)
        else:pending.append((path,row))
    if conflicts:raise WorkspaceConflict(conflicts)
    for path,row in pending:
        if row['after_sha256'] is None:
            working_file(working,row['path'])
            if (limits.file_digest(path) if path.is_file() else None)!=row['before_sha256']:raise WorkspaceConflict([row['path']])
            path.unlink()
            if applied is not None:applied.append(row)
            continue
        name=row['path'];root=frozen
        if row.get('source','frozen')=='resolved':
            if resolved is None:raise ValueError('Missing resolved partial file directory')
            root=resolved
        elif row.get('source','frozen')!='frozen':raise ValueError('Invalid partial update source')
        source=frozen_file(root,name,dict(bytes=row['bytes'],sha256=row['after_sha256']))
        path.parent.mkdir(parents=True,exist_ok=True);working_file(working,name)
        temporary=path.parent/('.crs-workspace-'+uuid.uuid4().hex+'.tmp')
        try:
            with source.open('rb') as incoming,temporary.open('xb') as outgoing:
                import shutil
                shutil.copyfileobj(incoming,outgoing,1024*1024)
            if limits.file_digest(temporary)!=row['after_sha256']:raise ValueError('Partial workspace update copy changed')
            working_file(working,name)
            before=limits.file_digest(path) if path.is_file() else None
            if before!=row['before_sha256']:raise WorkspaceConflict([name])
            os.replace(str(temporary),str(path))
            if applied is not None:applied.append(row)
        finally:
            if temporary.exists():temporary.unlink()
