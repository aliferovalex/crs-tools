"""Initialize a partial XML baseline and materialize an isolated selection."""
from contextlib import ExitStack, suppress
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

from crs_tools.build import ibcmd_backend
from crs_tools.cache import repository_cache
from crs_tools.exports import export_checkpoint, platform_fallback
from crs_tools.storage.frozen_inputs import require_snapshot_id as key
from crs_tools.exports.partial_baseline import (
    MARKER, copy_files, coverage, json_file, verify, verify_working_directory,
)
from crs_tools.formats import cf_records
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage import workspace_index
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file


def working_path(cache,request,key):
    path=Path(request['working_directory']).resolve() if request.get('working_directory') else cache.directory/'workspaces'/key/'xml'
    if path==cache.directory or path in cache.directory.parents:
        raise ValueError('Working XML cannot contain the repository cache')
    for protected in (cache.directory/'baselines',cache.directory/'generations'):
        if path==protected or protected in path.parents:raise ValueError('Working XML cannot be inside immutable snapshots')
    if path.exists():raise ValueError('Partial working directory must be new; existing edits are never overwritten')
    return path


def initialize(request,*,adopt=False):
    from crs_tools.workspace import baseline_publication
    from crs_tools.cache.baseline_state import git_layout
    cache=repository_cache.Cache(request['cache_directory'],
                                 auto_remove_previous_cf=request.get('auto_remove_previous_cf',False))
    with cache.locked(), ExitStack() as scratch:
        state,cf=cache.load_state(expected_binding=request.get('expected_binding'))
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
            batch = scratch.enter_context(export_checkpoint.attempt())
            if inline:
                batch.bind(cache.directory, state, ['initial', 'src/cf', request['git_export'],
                                                     cache.index_checksum(state['generation'])], initial=True)
                xml=Path(scratch.enter_context(TemporaryDirectory(dir=cache.directory)))/'xml'
            else:
                folder.mkdir(parents=True)
            options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),
                         compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
            with ibcmd_backend.Compiler(options) as compiler:
                try:
                    report, xml, index = export_checkpoint.configuration(compiler, cf, xml, state, 'initial')
                except ibcmd_backend.CompilationRejected as error:
                    if error.report is not None:
                        with suppress(OSError):
                            json_file(report_path,error.report)
                    raise
                if not inline:
                    summary = (dict(tool=report.tool, reason=report.reason, files=report.count)
                               if isinstance(report, platform_fallback.PlatformCoverage) else report)
                    json_file(report_path,summary)
                data=coverage(state,cf,xml,report,index_file=None if inline else folder/'file-index.json',
                              verified_index=index)
                restore_standalone(data,state,cf,xml,compiler)
                if inline:
                    batch.restored_settings(xml, data['files'], report, cf)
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
            manifest.update(git_layout())
            if xml != folder/'xml':
                manifest['coverage_ref'] = ref.decode()
                manifest.pop('coverage_file')
                result = baseline_publication.publish_initial_git(cache,folder,manifest,request['git_export'],xml,data['files'])
                batch.finish()
                return result
        return baseline_publication.publish(cache,folder,manifest)


def initial_files(data):
    return {name:data['files'][name] for name in ('Configuration.xml','ConfigDumpInfo.xml') if name in data['files']}


def verify_clean_workspace(folder, basis, working):
    from crs_tools.workspace.baseline_publication import WorkspaceBindingError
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
    from crs_tools.changes.standalone_exchange import PATH,settings_need_restore
    from crs_tools.changes.partial_incoming import restore_standalone_baseline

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


def materialization_files(data,wanted):
    owners=set(wanted)
    return {name:row for name,row in data['files'].items()
            if name not in data.get('vendor_support',{}) and owners.intersection(row['owner_ids'])}


def materialize(request):
    """Copy selected owners for editing. No CF compiler and no repository I/O."""
    want_root_plan=request.get('root_collection_plan',False)
    if type(want_root_plan) is not bool:raise ValueError('root_collection_plan must be boolean')
    from crs_tools.workspace import baseline_reader as baseline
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
            from crs_tools.changes.root_registration_edits import template
            result['root_collection_plan']=template(data,Path(basis['base_cf']),basis['platform'])
        copy_files(folder/'xml',target,pending)
        return dict(baseline_id=basis['baseline_id'],working_directory=str(target),copied_files=sorted(pending),
                    objects={oid:data['objects'][oid] for oid in wanted},captured=False,committed=False,**result)
