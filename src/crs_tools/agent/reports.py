"""Local review artifacts and bounded JSON results for group operations."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from crs_tools.exports import configuration_export
from crs_tools.formats.native_storage_file import publish_new
from crs_tools.changes.object_changes import file_diff_lines,file_origins,native_file_changes,native_file_note,rename_header,review_paths
from crs_tools.runtime import resource_limits as limits
from crs_tools.agent.actions import PREPARATION_ACTIONS
from crs_tools.changes import commit_artifacts


INLINE_RESULT_BYTES = 1024 * 1024
DIFF_PREVIEW_CHARS = 100000
PREPARE_ACTIONS = set(PREPARATION_ACTIONS)
FILE_ACTIONS = PREPARE_ACTIONS | {'changes.plan','changes.commit','changes.status'}


PACKET_FIELDS = ('repository_version', 'repository', 'platform', 'version_code', 'version_code_resolved',
                 'changed_ids', 'new_ids', 'removed_ids', 'descriptions', 'requested', 'externals', 'verification')


def publish_packet(output, dto, repository_id, sources, config):
    output = Path(output)
    packet = {key: dto[key] for key in PACKET_FIELDS}
    if 'source_metadata_revision' in dto:
        packet['source_metadata_revision']=dto['source_metadata_revision']
    for key in ('retained_form_verification', 'retained_language_verification'):
        if key in dto:
            packet[key] = dto[key]
    path = output / 'packet.bin'
    publish_new(Path(dto['packet_file']), path)
    try:
        commit_artifacts.save(dict(directory=str(output), binding=dict(url=config['url'], repository=dto['repository'],
            platform=dto['platform'], repository_id=repository_id),
            packet=packet, sources=sources,
            baseline_update=dto.get('baseline_update'), packet_sha256=dto['packet_sha256']))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return str(path)


@contextmanager
def new_report(path):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent,prefix='.report-',delete=False) as stream:
            temporary = Path(stream.name)
            space = limits.OutputSpace(path.parent,purpose='change review')

            def write(text):
                raw=text.encode('utf-8')
                space.consume(len(raw))
                stream.write(raw)

            yield write
            stream.flush()
            os.fsync(stream.fileno())
        publish_new(temporary,path)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)


def write_json(path,value):
    enc=json.JSONEncoder(ensure_ascii=False,allow_nan=False,indent=2)
    with new_report(path) as write:
        for text in enc.iterencode(value):write(text)
        write('\n')


def diff_info(path):
    return dict(diff_file=str(path),diff_sha256=limits.file_digest(path))


def text_diff(output,text):
    path=output/'plan.diff'
    with new_report(path) as write:
        write(text)
    return dict(diff_info(path),diff=text[:DIFF_PREVIEW_CHARS],diff_truncated=len(text)>DIFF_PREVIEW_CHARS)


def existing_diff(path):
    with path.open('r',encoding='utf-8',newline='') as source:
        preview=source.read(DIFF_PREVIEW_CHARS+1)
    return dict(diff_info(path),diff=preview[:DIFF_PREVIEW_CHARS],diff_truncated=len(preview)>DIFF_PREVIEW_CHARS)


def sparse_files(review,originals):
    """Use the same file transitions as the sealed diff without rereading the workspace."""
    deleted=set(review.get('deleted_files',()))
    changed=[name for name in review['changed_files'] if name not in deleted]
    moves=review.get('file_moves',{})
    renamed={row['previous_path']:name for name,row in moves.items()}
    origins=file_origins(renamed,set(changed),review.get('replaced_paths',()))
    if not origins:
        return ([dict(path=name,action='modify' if name in originals else 'create') for name in changed]
                +[dict(path=name,action='delete') for name in review.get('deleted_files',())])
    files=[]
    for name,prior,removed in review_paths(changed,deleted,origins,set(changed),{},
                                           sources=review.get('reoccupied_paths',())):
        if removed:
            files.append(dict(path=name,action='delete'))
        elif name in moves:
            files.append(dict(path=name,action='rename',**moves[name]))
        else:
            files.append(dict(path=name,action='modify' if prior in originals else 'create'))
    return files


def complete_diff(output,before,after,native_changes=None,*,moves=None,replacements=(),native_outputs=None):
    path=output/'plan.diff'
    files=[];remaining=DIFF_PREVIEW_CHARS
    moves=moves or {}
    if any(old not in before for old in moves) or len(set(moves.values()))!=len(moves):
        raise ValueError('Invalid source or ambiguous destination in verified file moves')
    if any(name not in before for name in replacements):
        raise ValueError('Missing source of a verified file replacement')
    origins=file_origins(moves,after,replacements)
    def edited(name):
        prior=origins.get(name,name)
        return prior not in before or not configuration_export.file_equal(name,before,after,before_name=prior)
    content_changes={name for name in after if edited(name)}
    changed=content_changes | (origins.keys() & after.keys())
    notes=dict(native_changes or {})
    if native_outputs:
        bindings={name:key for key,names in native_outputs.items() for name in names}
        notes.update(native_file_changes(bindings,native_outputs,lambda name:name in after and name not in content_changes))
    with new_report(path) as write:
        for name,prior,deleted in review_paths(changed,before.keys()-after.keys(),origins,after,{},sources=before):
            added=prior is None or prior not in before
            row=dict(path=name,action='delete' if deleted else 'create' if added else 'modify')
            if not deleted and name in notes:
                row['native_record']=notes.pop(name)
                write(native_file_note(name,row['native_record']))
            if not added and prior!=name:
                row.update(action='rename',previous_path=prior,content_changed=name in content_changes)
                write(rename_header(prior,name))
                if name not in content_changes:
                    files.append(row)
                    continue
            left=b'' if added else before[prior]
            right=b'' if deleted else after[name]
            lines=file_diff_lines(left,right,name,before_name=prior)
            if lines is None:
                row['binary']=True
                write('Binary file '+name+' '+('modify' if row['action']=='rename' else row['action'])+'\n')
            else:
                pieces=[];truncated=False
                written=False
                for line in lines:
                    written=True
                    write(line)
                    if remaining:
                        pieces.append(line[:remaining])
                    truncated=truncated or len(line)>remaining
                    remaining=max(0,remaining-len(line))
                if not written and row['action'] in ('create','delete'):
                    write('Empty file '+name+' '+row['action']+'\n')
                row.update(diff=''.join(pieces),diff_truncated=truncated)
            files.append(row)
        for name,key in sorted(notes.items()):
            write(native_file_note(name,key))
            files.append(dict(path=name,action='modify',native_record=key))
    return dict(diff_info(path),files=files)


def publish_review(directory,result):
    path=directory/'review.json'
    result['review_file']=str(path)
    write_json(path,result)


def pick(value,*keys):
    return {key:value[key] for key in keys if key in value}


def review_summary(review):
    result=pick(review,'has_changes','prepared_directory','prepared_file','prepared_sha256','review_file',
                'diff_file','diff_sha256','packet_file','captured','committed','addressed','baseline_kind','restored_from',
                'target_profile','component','component_version','preparation_action','workspace_diff_sha256',
                'environment_commit','task_commit','other_components',
                'baseline_refresh_required','baseline_update_planned')
    if isinstance(review.get('files'),list):result['file_count']=len(review['files'])
    plan=review.get('plan',{})
    if isinstance(plan.get('operations'),list):result['operation_count']=len(plan['operations'])
    return result


def outcome_summary(result):
    summary=pick(result,'committed','outcome_unknown','readback_verified','version','phase','operation_directory',
                 'baseline_updated','fully_completed','already_executed','failure_code','journal_error')
    if 'label' in result:summary['label']=pick(result['label'],'name','status')
    return summary


def compact_result(action,result,params,config):
    if action not in FILE_ACTIONS:return result
    size=0
    for text in json.JSONEncoder(ensure_ascii=False,allow_nan=False).iterencode(result):
        size+=len(text.encode('utf-8'))
        if size>INLINE_RESULT_BYTES:break
    else:return result

    if action in PREPARE_ACTIONS:
        review=Path(params['output_directory'])/'review.json'
        return dict(review_summary(result),summary_only=True,review_file=str(review),
                    review_sha256=limits.file_digest(review))
    if action=='changes.plan':
        plan=result['plan']
        summary=pick(plan,'plan_id','target','source_repository_version','comment','configuration_version',
                     'ready','operation_directory','automatic_retry','baseline_effect','review_file','review_sha256',
                     'diff_file','diff_sha256','packet_sha256')
        summary['label']=pick(plan['label'],'name','comment','status')
        for field in ('capture_ids','changes','removed_ids','conflicts'):
            summary[field+'_count']=len(plan[field])
        return dict(pick(result,'plan_file','plan_sha256','executed','captured','committed'),
                    summary_only=True,plan=summary,review=review_summary(result['review']))
    if action=='changes.commit':
        report=Path(result['operation_directory'])/'result.json'
        summary=outcome_summary(result)
    else:
        root=Path(config['state_directory'])/'reports'
        root.mkdir(parents=True,exist_ok=True)
        report=root/('status-'+uuid4().hex+'.json')
        write_json(report,result)
        summary=pick(result,'operation_directory','attempted','automatic_retry','observation_error','journal_error',
                     'label_observed_verified','commit_comment_verified')
        if 'result' in result:summary['result']=outcome_summary(result['result'])
        if 'journal' in result:
            evidence=result['journal']
            snapshot=evidence['snapshot']
            summary['journal']=dict(pick(evidence,'revision','incomplete_tail'),state=snapshot['state'],
                                    pending_count=len(snapshot.get('pending',{})))
        if 'observed' in result:
            observed=result['observed']
            summary['observed']=pick(observed,'repository_version','configuration_version','ready')
            if 'postconditions' in observed:
                state=observed['postconditions']
                postconditions=pick(state,'repository_version','version','descriptors_match')
                for field in ('matched_ids','missing_ids','different_ids','remaining_removed_ids'):
                    postconditions[field+'_count']=len(state[field])
                summary['observed']['postconditions']=postconditions
    return dict(summary,summary_only=True,result_file=str(report),result_sha256=limits.file_digest(report))
