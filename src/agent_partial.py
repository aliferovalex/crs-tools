"""Read-only partial workspace preparation behind the common CLI/MCP entry."""
import base64
import json
from pathlib import Path
import shutil

import commit_artifacts
import partial_baseline
import partial_compilation
import partial_preparation
import partial_receipts
import partial_structure
import repository_baseline
import resource_limits as limits


def baseline(config):
    cache=Path(config['cache_directory'])
    if not (cache/'baseline.json').exists():return None
    value=repository_baseline.header(cache)
    return repository_baseline.read(cache) if value.get('kind')=='partial' else None


def prepare(params,config,basis,reader):
    working=Path(basis['working_directory']).resolve();output=Path(params['output_directory']).resolve()
    if Path(params['directory']).resolve()!=working:raise ValueError('Partial preparation requires its bound working directory')
    if params.get('baseline_directory') and Path(params['baseline_directory']).resolve()!=Path(basis['baseline_directory']).resolve():
        raise ValueError('Partial preparation belongs to another baseline directory')
    if config['platform']!=basis['platform']:raise ValueError('Partial preparation profile platform differs from baseline')
    if not output.is_dir() or any(output.iterdir()):raise ValueError('Partial preparation output must be a new empty directory')
    before=partial_baseline.scan(working)
    request=dict(cache_directory=config['cache_directory'],baseline_id=basis['baseline_id'],executable=config['ibcmd'],
                 output_directory=str(output/'compiled'),compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    compiled=partial_compilation.compile_xml(request)
    result=dict(baseline_kind='partial',baseline_directory=basis['baseline_directory'],baseline_id=basis['baseline_id'],
                has_changes=compiled['has_changes'],captured=False,committed=False,packet_file=None,
                baseline_updated=False,baseline_refresh_required=False,baseline_update_planned=bool(compiled['has_changes']),plan=compiled)
    if compiled.get('unmaterialized_form_modules'):result['unmaterialized_form_modules']=compiled['unmaterialized_form_modules']
    if compiled.get('ignored_empty_files'):result['ignored_empty_files']=compiled['ignored_empty_files']
    if compiled['has_changes']:
        coverage=partial_baseline.verify(Path(basis['manifest_file']).parent,basis)
        old_deltas=set(compiled['changed_records'])|compiled.get('resource_lifecycle',{}).get('removed_streams',{}).keys()
        changed={coverage['entries'][key]['owner_id'] for key in old_deltas}
        changed.update(row['owner_id'] for row in compiled.get('new_entries',{}).values() if row['owner_id'] not in compiled.get('new_ids',()))
        required=set(changed)
        required.update(set(compiled.get('compilation_context',{}).get('object_ids',()))-set(compiled.get('new_ids',())))
        required.update(compiled.get('removed_ids',()))
        required.update(partial_structure.carried_position_ids(compiled))
        required.update(compiled.get('opaque_relocations',{}))
        for oid in changed:
            definition=coverage['objects'][oid]['definition']
            if definition is not None and definition['kind'].endswith('Form'):required.add(coverage['objects'][oid]['parent_id'])
        streams=[dict(name=key,owner_id=coverage['entries'][key]['owner_id']) for key in sorted(old_deltas) if key not in changed]
        current=reader(dict(snapshot_ids=sorted(required),streams=streams))
        if config.get('repository') is not None and config['repository']!=current['repository']:
            raise ValueError('Current repository alias differs from profile')
        dto=partial_preparation.prepare(dict(current,cache_directory=config['cache_directory'],compilation_directory=str(output/'compiled'),review_sha256=compiled['review_sha256']))
        if partial_baseline.scan(working)!=before:raise ValueError('Partial working files changed during preparation')
        packet=base64.b64decode(dto['data'],validate=True)
        if len(packet)>limits.get('packet_bytes'):raise ValueError('Partial packet exceeds packet_bytes')
        with (output/'packet.bin').open('xb') as target:target.write(packet)
        update=partial_receipts.register(dict(cache_directory=config['cache_directory'],compilation_directory=str(output/'compiled'),
            review_sha256=compiled['review_sha256'],executable=config['ibcmd'],python=config['python']),dto,packet)
        if update.get('workspace_policy'):result['baseline_workspace_policy']=update['workspace_policy']
        fields=('repository_version','repository','platform','version_code','version_code_resolved','changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')
        commit_artifacts.save(dict(directory=str(output),binding=dict(url=config['url'],repository=current['repository'],platform=config['platform'],repository_id=current['repository_id']),
            packet={key:dto[key] for key in fields},sources=dto['source_descriptions'],baseline_update=update))
        shutil.copyfile(output/'compiled/changes.diff',output/'plan.diff')
        if limits.file_digest(output/'plan.diff')!=dto['review']['diff_sha256']:raise ValueError('Partial review diff changed during publication')
        raw=(output/'plan.diff').read_text(encoding='utf-8')
        result.update(packet_file=str(output/'packet.bin'),plan=dto['review'],diff=raw[:200000],diff_truncated=len(raw)>200000,
                      diff_file=str(output/'plan.diff'),files=[dict(path=name,action='modify' if name in coverage.get('files',{}) else 'create') for name in compiled['changed_files'] if name not in compiled.get('deleted_files',())]
                          +[dict(path=name,action='delete') for name in compiled.get('deleted_files',())])
    if partial_baseline.scan(working)!=before:raise ValueError('Partial working files changed during preparation')
    active=repository_baseline.read(config['cache_directory'])
    if active['baseline_id']!=basis['baseline_id']:raise ValueError('Partial baseline changed during preparation')
    (output/'review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result
