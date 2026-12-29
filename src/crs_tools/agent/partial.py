"""Read-only partial workspace preparation behind the common CLI/MCP entry."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from crs_tools.agent.reports import publish_packet
from crs_tools.agent.reports import existing_diff,publish_review,sparse_files
from collections import ChainMap

from crs_tools.exports import partial_baseline
from crs_tools.formats import cf_records
from crs_tools.build import partial_compilation
from crs_tools.changes import partial_exchange_content
from crs_tools.build import partial_preparation
from crs_tools.workspace import partial_receipts
from crs_tools.changes import partial_structure
from crs_tools.workspace import baseline_reader
from crs_tools.cache import repository_cache


def baseline(config):
    cache=Path(config['cache_directory'])
    if not (cache/'baseline.json').exists():return None
    value=baseline_reader.header(cache)
    return baseline_reader.locate(cache,value) if value.get('kind')=='partial' else None


def bind_complete(result, basis):
    """Keep the original pin on a review compiled in a temporary directory."""
    pin = basis['git_xml']
    result.update(baseline_kind='complete', addressed=True)
    result['plan'].update(baseline_id=basis['baseline_id'], baseline_commit=pin['commit'],
                          baseline_tree=pin['tree'], cache_generation=basis['cache_generation'])


def prepare(params,config,basis,reader,*,verify_source=None):
    output=Path(params['output_directory']).resolve()
    if not output.is_dir() or any(output.iterdir()):raise ValueError('Partial preparation output must be a new empty directory')
    with (repository_cache.preparation_generation(basis), partial_baseline.preparation_coverage(),
          cf_records.source_catalog(basis.get('base_cf')), TemporaryDirectory(prefix='crs-packet-',dir=output) as stage):
        return _prepare(params,config,basis,reader,Path(stage)/'packet.bin',verify_source)


def _prepare(params,config,basis,reader,packet_output,verify_source):
    working=baseline_reader.editable_directory(basis).resolve();output=Path(params['output_directory']).resolve()
    if Path(params['directory']).resolve()!=working:raise ValueError('Partial preparation requires its bound working directory')
    if params.get('baseline_directory') and Path(params['baseline_directory']).resolve()!=Path(basis['baseline_directory']).resolve():
        raise ValueError('Partial preparation belongs to another baseline directory')
    if config['platform']!=basis['platform']:raise ValueError('Partial preparation profile platform differs from baseline')
    before=partial_baseline.scan(working)
    request=dict(cache_directory=config['cache_directory'],baseline_id=basis['baseline_id'],executable=config['ibcmd'],minimal_cf=True,
                 output_directory=str(output/'compiled'),compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    request.update({name:params[name] for name in ('form_cf','resource_cf') if name in params})
    compiled=partial_compilation.compile_xml(request)
    result=dict(baseline_kind='partial',baseline_directory=basis['baseline_directory'],baseline_id=basis['baseline_id'],
                has_changes=compiled['has_changes'],captured=False,committed=False,packet_file=None,
                baseline_updated=False,baseline_refresh_required=False,baseline_update_planned=bool(compiled['has_changes']),plan=compiled)
    if compiled.get('unmaterialized_form_modules'):result['unmaterialized_form_modules']=compiled['unmaterialized_form_modules']
    if compiled.get('ignored_empty_files'):result['ignored_empty_files']=compiled['ignored_empty_files']
    if compiled['has_changes']:
        coverage=partial_baseline.lookup(Path(basis['manifest_file']).parent,basis)
        old_deltas=set(compiled['changed_records'])|compiled.get('resource_lifecycle',{}).get('removed_streams',{}).keys()
        changed={coverage['entries'][key]['owner_id'] for key in old_deltas}
        changed.update(row['owner_id'] for row in compiled.get('new_entries',{}).values() if row['owner_id'] not in compiled.get('new_ids',()))
        required=set(changed)
        for field in ('compilation_context','branch_compilation_context'):
            context=compiled.get(field,{})
            owners=set(context.get('object_ids',()))|set(context.get('external_type_owners',()))
            required.update(owners-set(compiled.get('new_ids',())))
        required.update(compiled.get('removed_ids',()))
        required.update(compiled.get('source_type_owners',()))
        required.update(compiled.get('external_branch_dependencies',()))
        required.update(compiled.get('retained_external_registration_ids',()))
        required.update(compiled.get('collection_position_ids',()))
        required.update(partial_structure.carried_position_ids(compiled))
        required.update(compiled.get('opaque_relocations',{}))
        required.update(compiled.get('relocated_objects',{}))
        required.update(partial_exchange_content.owner_ids(compiled.get('exchange_plan_target_context',{})))
        for oid in changed:
            definition=coverage['objects'][oid]['definition']
            if definition is not None and definition['kind'].endswith('Form'):required.add(coverage['objects'][oid]['parent_id'])
        streams=[dict(name=key,owner_id=coverage['entries'][key]['owner_id']) for key in sorted(old_deltas) if key not in changed]
        current=reader(dict(snapshot_ids=sorted(required),streams=streams))
        if config.get('repository') is not None and config['repository']!=current['repository']:
            raise ValueError('Current repository alias differs from profile')
        dto=partial_preparation.prepare(dict(current,cache_directory=config['cache_directory'],compilation_directory=str(output/'compiled'),
                                            review_sha256=compiled['review_sha256'],packet_output=packet_output))
        if partial_baseline.scan(working)!=before:raise ValueError('Partial working files changed during preparation')
        if verify_source is None:
            update=partial_receipts.register(dict(cache_directory=config['cache_directory'],compilation_directory=str(output/'compiled'),
                review_sha256=compiled['review_sha256'],executable=config['ibcmd'],python=config['python']),dto,Path(dto['packet_file']))
            if update.get('workspace_policy'):result['baseline_workspace_policy']=update['workspace_policy']
            dto['baseline_update']=update
        shutil.copyfile(output/'compiled/changes.diff',output/'plan.diff')
        diff=existing_diff(output/'plan.diff')
        if diff['diff_sha256']!=dto['review']['diff_sha256']:raise ValueError('Partial review diff changed during publication')
        originals=ChainMap(coverage['files'],dto['review'].get('unavailable_source_xml',{}),
                           compiled.get('source_proof',{}).get('source_files',{}))
        result.update(diff,plan=dto['review'],files=sparse_files(compiled,originals))
    if partial_baseline.scan(working)!=before:raise ValueError('Partial working files changed during preparation')
    active=baseline_reader.read(config['cache_directory'])
    if active!=basis:raise ValueError('Partial baseline changed during preparation')
    if verify_source is not None:
        original=verify_source(compiled)
        if original['kind']=='complete':
            bind_complete(result, original)
        result.update(baseline_directory=original['baseline_directory'],
                      baseline_id=original['baseline_id'],baseline_update_planned=False,
                      baseline_refresh_required=bool(compiled['has_changes']))
    if result['has_changes']:
        result['packet_file']=publish_packet(output,dto,current['repository_id'],dto['source_descriptions'],config)
    publish_review(output,result)
    return result
