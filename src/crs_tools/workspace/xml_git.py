"""Versioned repository XML and three-way Git merges, without editing inputs."""
import json
import uuid
from xml.etree import ElementTree as E

from crs_tools.workspace.git_repository import DEFAULT_SOURCE_BRANCH, Git
from crs_tools.exports import configuration_export as export
from crs_tools.ibcmd import Driver, require_complete_export
from crs_tools.metadata import compiled_graph
from crs_tools.exports.export_snapshot import version_map,expected_versions,verify_complete_versions,write_files

def retain_unchanged(before,after,*,prefer_incoming=()):
    """Preserve unchanged exported bytes, including generated form helper IDs."""
    from crs_tools.exports.partial_vendor_support import vendor_path
    _,old_files,old,_=export.inventory(before);_,files,new,_=export.inventory(after)
    confirmed={name:files[name] for name in prefer_incoming if name in files}
    a,b=version_map(old_files),version_map(files)
    for oid,row in new.items():
        prior=old.get(oid)
        if prior is None or prior['path']!=row['path']:continue
        old_owners={oid,*compiled_graph.features(prior)}
        new_owners={oid,*compiled_graph.features(row)}
        old_streams={key:value for key,value in a.items() if '.' in key and key.partition('.')[0] in old_owners}
        new_streams={key:value for key,value in b.items() if '.' in key and key.partition('.')[0] in new_owners}
        same_body=a.get(oid)==b.get(oid)
        if same_body and old_streams==new_streams:
            for name in row['files']:
                if not vendor_path(name):files.pop(name,None)
            files.update({name:old_files[name] for name in prior['files'] if not vendor_path(name)})
        else:
            if same_body:files[row['path']]=old_files[prior['path']]
            if row['kind'] in ('Form','CommonForm','Template','CommonTemplate','CommonModule') and old_streams==new_streams:
                for name in row['files']:
                    if name!=row['path']:files.pop(name,None)
                files.update({name:old_files[name] for name in prior['files'] if name!=prior['path']})
    files.update(confirmed)
    return files


def verify_source_versions(state,files,image,*,error):
    from crs_tools.exports.partial_vendor_support import embedded_bindings,list_identity,verify_image
    bindings=embedded_bindings(files)
    if not bindings:
        oid=state['root_id'];streams=state['objects'][oid]['externals']
        for key in streams:
            if not key.endswith('.4') or key not in image:continue
            identity=list_identity(image[key])
            if identity and identity[1] is not None and oid+'.'+identity[0] in streams:
                raise ValueError('Missing vendor support pair in Git source: '+identity[1])
    verify_image(image,bindings,files)
    verify_complete_versions(files,state,bindings,error=error)


def record_source(git,state,files,image):
    """Record a verified received version, including one received after a put."""
    verify_source_versions(state,files,image,error='Source XML versions differ from cached repository')
    git.initialize();head,versions=git.history(state);version=state['repository_version']
    if version in versions:
        if versions[version]!=head:raise ValueError('Repository version moved backwards relative to XML history')
        return head
    message='CRS repository version '+version+'\n\nCRS-Repository: '+state['repository_id']+'\nCRS-Platform: '+state['platform']+'\nCRS-Root: '+state['root_id']
    commit=git.commit(files,message,[head] if head else [])
    git.execute('update-ref',git.source_ref,commit,head or '0'*40)
    return commit


def restore_checked_out_standalone(state,image,cf,remote,files,compiler_request):
    """Correct an older source commit in the merge copy without changing Git history."""
    from crs_tools.changes import standalone_exchange

    name=standalone_exchange.PATH
    if name not in files:return
    keys=[key for key in state['objects'][state['root_id']]['externals'] if key.endswith('.f')]
    if not keys:return
    if len(keys)!=1:raise ValueError('Git standalone export has no unique native stream')
    key,=keys
    if not standalone_exchange.settings_need_restore(files[name],image[key]):return
    _,_,records,_=export.inventory(remote)
    if require_complete_export(image,records,files).get(name)!=key:
        raise ValueError('Git standalone export differs from its native owner')
    from crs_tools.changes.partial_incoming import restore_complete_source
    restore_complete_source(compiler_request,cf,remote,state,files,records,key)


def reconcile(request):
    from crs_tools.changes import standalone_exchange

    from crs_tools.cache.repository_cache import Cache

    cache=Cache(request['cache_directory'])
    with cache.locked():
        state,image,cf=cache.load()
        if request['generation']!=state['generation']:raise ValueError('Cache changed before XML synchronization')
        base,base_files,_,base_root=export.inventory(request['baseline_directory'])
        local,local_files,_,local_root=export.inventory(request['directory'])
        if base==local or base in local.parents or local in base.parents:raise ValueError('Source and target XML directories must be separate')
        if base_root['id']!=state['root_id'] or local_root['id']!=state['root_id']:raise ValueError('XML belongs to another configuration root')
        version_map(base_files)
        fingerprints=(export.fingerprint(base_files),export.fingerprint(local_files))
        git=Git(request.get('xml_repository',cache.directory/'xml.git'),request.get('source_branch',DEFAULT_SOURCE_BRANCH));git.initialize()
        head,versions=git.history(state)
        run=cache.directory/'xml-runs'/uuid.uuid4().hex;run.mkdir(parents=True)
        compiler_request=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)))
        version=state['repository_version']
        if version not in versions:
            incoming=run/'export'
            with Driver(compiler_request) as compiler:
                compiler.export_configuration(cf,incoming,state['platform'])
            _,incoming_files,incoming_records,incoming_root=export.inventory(incoming)
            bindings=require_complete_export(image,incoming_records,incoming_files)
            if incoming_root['id']!=state['root_id']:raise ValueError('Exported XML versions differ from cached repository')
            verify_complete_versions(incoming_files,state,bindings,error='Exported XML versions differ from cached repository')
            name=standalone_exchange.PATH;stream=bindings.get(name);restored=set()
            if stream is not None and standalone_exchange.settings_need_restore(incoming_files[name],image[stream]):
                from crs_tools.changes.partial_incoming import restore_complete_source
                restore_complete_source(compiler_request,cf,incoming,state,incoming_files,incoming_records,stream)
                restored.add(name)
            if head:
                previous=run/'previous';write_files(previous,git.files(head))
                incoming_files=retain_unchanged(previous,incoming,prefer_incoming=restored)
            commit=record_source(git,state,incoming_files,image)
        else:
            commit=versions[version]
            if commit!=head:raise ValueError('Repository version moved backwards relative to XML history')
        remote=run/'remote';remote_files=git.files(commit)
        verify_source_versions(state,remote_files,image,error='Git source snapshot differs from cached repository versions')
        write_files(remote,remote_files)
        if version in versions:restore_checked_out_standalone(state,image,cf,remote,remote_files,compiler_request)
        # Matching native stream versions permit preserving the caller's export
        # representation (zero helper IDs can differ between XML exporters).
        incoming_files=retain_unchanged(base,remote,prefer_incoming={standalone_exchange.PATH})
        baseline=run/'baseline';write_files(baseline,incoming_files)
        local_files=dict(local_files);local_files['ConfigDumpInfo.xml']=base_files['ConfigDumpInfo.xml']
        base_commit=git.commit(base_files,'CRS merge base')
        local_commit=git.commit(local_files,'CRS local XML snapshot',[base_commit])
        incoming_commit=git.commit(incoming_files,'CRS incoming XML snapshot',[base_commit])
        tree,conflicts,output=git.merge(base_commit,local_commit,incoming_commit)
        report=dict(merged=not conflicts,repository_version=version,repository_commit=commit,
                    source_branch=git.source_branch,git_directory=str(git.directory),
                    conflicts=[dict(path=name,reason='Git merge conflict') for name in conflicts],
                    baseline_directory=str(baseline),original_baseline_directory=str(base),original_directory=str(local))
        if not conflicts:
            merged_commit=git.execute('commit-tree',tree,'-p',local_commit,'-p',commit,input=b'CRS merged XML workspace\n').stdout.decode().strip()
            branch='codex/crs-work/'+run.name;target=run/'target'
            git.execute('update-ref','refs/heads/'+branch,merged_commit,'0'*40)
            git.execute('worktree','add',target,branch)
            try:export.inventory(target)
            except (ValueError,E.ParseError) as error:
                report.update(merged=False,conflicts=[dict(path='',reason='Merged XML export is inconsistent: '+str(error))])
            report.update(directory=str(target),work_branch=branch,work_commit=merged_commit)
        (run/'merge-output.bin').write_bytes(output)
        after=(export.fingerprint(export.inventory(base)[1]),export.fingerprint(export.inventory(local)[1]))
        if after!=fingerprints:report.update(merged=False,conflicts=[dict(path='',reason='Input XML changed during synchronization')])
        report_path=run/'report.json';report['report_file']=str(report_path)
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return report
