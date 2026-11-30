"""Addressed changes.prepare without workspace initialization or a base CF."""
import base64,json
from pathlib import Path

import commit_artifacts,export_snapshot,object_commit,partial_baseline,repository_cache
import metadata_type_references,metadata_references,xml_namespaces,xml_compare
import object_bootstrap
from partial_resource_files import ROOT_RESOURCE_PLAN,root_resource_inputs


def prepare(params,config,reader,checker):
    directory=Path(params['directory']);snapshot=partial_baseline.scan(directory)
    documents=[];metadata_count=0
    for name in snapshot:
        if not name.endswith('.xml'):continue
        text=(directory/name).read_text(encoding='utf-8-sig')
        xml_compare.document(text)
        root,scopes=xml_namespaces.parse(text)
        if root.tag=='{'+xml_namespaces.MD+'}MetaDataObject':
            metadata_count+=1
        documents.append((text,root,scopes))
    lifecycle=bool(metadata_count) or ROOT_RESOURCE_PLAN in snapshot or bool(root_resource_inputs(snapshot))
    names=set()
    # Whole declarations and explicit root plans use lifecycle ownership checks
    # and selected resources. Scoped all-asset export is unnecessary even
    # for one form or one ordinary object with BSL/Help/templates.
    for text,root,scopes in (() if lifecycle else documents):
        for node in root.iter():
            if node.tag in ('{http://v8.1c.ru/8.1/data/core}Type','{http://v8.1c.ru/8.1/data/core}TypeSet'):
                value=metadata_type_references.declared_type(node,scopes)
                if value and '.' in value:names.add(value.split('.',1)[1])
        for value in metadata_references.required(text):
            _,name,_,_=metadata_references.reference_name(value)
            if name:names.add(name)
    # The scoped reader accepts at most 255 names. Large whole files use the
    # coherent graph and lazy addressed source reads instead of inheriting
    # that transport selection limit as a compiler/preparation restriction.
    if lifecycle or len(names)>255:
        graph=reader(dict(snapshot_ids=[],streams=[]));checked=checker(params['object_id'])
        if (graph['repository_id'],graph['repository_version'],graph['repository_version_after'])!=(checked['repository_id'],checked['repository_version'],checked['repository_version']):
            raise ValueError('Repository changed before addressed lifecycle preparation')
        if graph['platform']!=config['platform']:raise ValueError('Addressed lifecycle context belongs to another platform')
        current=dict(checked,repository=graph['repository'],context=graph['context'],snapshots=[],descriptions={},context_unavailable=False)
    else:current=reader(dict(object_id=params['object_id'],format='xml',scoped=True,context_names=sorted(names)))
    if config.get('repository') is not None and config['repository']!=current['repository']:raise ValueError('Addressed repository alias differs from profile')
    options=dict(object_id=params['object_id'],expected_version=params['expected_version'],sources=current,
        directory=str(directory),platform=config['platform'],executable=config['ibcmd'],compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    def fetcher(ids,streams):
        return reader(dict(snapshot_ids=ids,streams=streams,include_context=False,
                           expected_repository_version=current['repository_version']))
    try:result=object_commit.prepare(options,fetcher=fetcher)
    except object_bootstrap.ContextRequired:
        if current.get('context') is not None:raise
        graph=reader(dict(snapshot_ids=[],streams=[]))
        if (graph['repository_id'],graph['repository_version'],graph['repository_version_after'])!=(current['repository_id'],current['repository_version'],current['repository_version']):
            raise ValueError('Repository changed before addressed bootstrap context read')
        if graph['platform']!=config['platform'] or graph['repository']!=current['repository']:
            raise ValueError('Addressed bootstrap context belongs to another repository/platform')
        current=dict(current,context=graph['context']);options['sources']=current
        result=object_commit.prepare(options,fetcher=fetcher)
    check=checker(params['object_id'])
    if ((check['repository_version'],check['repository_id'])!=(current['repository_version'],current['repository_id'])
            or any(check['description'].get(key)!=value for key,value in current['description'].items())):
        raise ValueError('Repository or addressed source changed during preparation')
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed source files changed during preparation')
    output=Path(params['output_directory'])
    if not output.is_dir() or any(output.iterdir()):raise ValueError('Addressed output must be a new empty directory')
    review=dict(addressed=True,has_changes=result['has_changes'],captured=False,committed=False,baseline_required=False,
        baseline_updated=False,packet_file=None,plan=result['review'])
    export_snapshot.write_files(output/'original',result['source_files'],exclusive=True)
    export_snapshot.write_files(output/'submitted',result['target_files'],exclusive=True)
    diff=result['review']['diff'];(output/'plan.diff').write_text(diff,encoding='utf-8')
    review.update(diff=diff[:200000],diff_truncated=len(diff)>200000,diff_file=str(output/'plan.diff'))
    if result['has_changes']:
        packet=base64.b64decode(result['data'],validate=True);(output/'packet.bin').write_bytes(packet)
        fields=('repository_version','repository','platform','version_code','version_code_resolved','changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')
        commit_artifacts.save(dict(directory=str(output),binding=dict(url=config['url'],repository=current['repository'],platform=config['platform'],repository_id=current['repository_id']),
            packet={key:result[key] for key in fields},sources=result['source_descriptions']))
        files=[dict(path=name,action='modify' if name in result['source_files'] else 'create') for name in result['review']['changed_files']]
        files.extend(dict(path=name,action='delete') for name in result['review'].get('deleted_files',[]))
        review.update(packet_file=str(output/'packet.bin'),files=files)
    (output/'review.json').write_text(json.dumps(review,ensure_ascii=False,indent=2),encoding='utf-8')
    return review
