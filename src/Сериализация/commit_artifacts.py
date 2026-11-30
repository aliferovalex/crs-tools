"""Reviewed, one-attempt agent commits. Transport stays in the OneScript API."""
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

import external_data
import native_metadata as native
from native_storage_file import FileStorage
import preparation_journal as journal
import repository_cache
import resource_limits as limits

MAX_JSON=128*1024*1024


class CommitError(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code


def fail(message,code='commit_conflict'):raise CommitError(code,message)
def digest(raw):return hashlib.sha256(raw).hexdigest()
def encoded(value):return journal.encoded(value)


def read_raw(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX_JSON:fail('Missing/oversized commit JSON')
    with path.open('rb') as stream:raw=stream.read(MAX_JSON+1)
    if len(raw)>MAX_JSON:fail('Oversized commit JSON')
    return raw


def load(path):return decode(read_raw(path))


def decode(raw):
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:fail('Duplicate commit JSON key')
            result[k]=v
        return result
    return json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique,
                      parse_constant=lambda _:fail('Non-finite commit JSON'))


def seal(path,data):
    journal.atomic(Path(path),dict(schema=1,data=data,sha256=digest(encoded(data))))
    return limits.file_digest(path)


def unseal(path,expected=None):
    raw=read_raw(path)
    if expected is not None and digest(raw)!=expected:fail('Approved commit file changed')
    envelope=decode(raw)
    if envelope.get('schema')!=1 or envelope.get('sha256')!=digest(encoded(envelope['data'])):fail('Commit metadata checksum mismatch')
    return envelope['data']


def checksum(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):fail('Expected lowercase SHA256')
    return value


def artifact(directory,expected=None):
    directory=Path(directory).resolve();path=directory/'prepared.json'
    data=unseal(path,expected)
    packet=directory/'packet.bin'
    if packet.is_symlink() or directory not in packet.resolve().parents:fail('Packet path escapes prepared directory')
    if (not packet.is_file() or not 0<packet.stat().st_size<=limits.get('packet_bytes')
            or limits.file_digest(packet)!=data['packet_sha256']):fail('Prepared packet changed')
    validate(data)
    return data


def validate(data):
    if data.get('schema')!=1:fail('Unknown prepared artifact schema')
    binding=data['binding'];uuid.UUID(binding['repository_id']);uuid.UUID(data['packet']['repository_version'])
    dto=data['packet'];sources=data['sources']
    def ids(rows):
        values=[str(uuid.UUID(row['id'])) for row in rows]
        if len(values)!=len(set(values)):fail('Duplicate prepared object')
        return values
    source_ids=ids(sources);changed=dto['changed_ids'];created=dto['new_ids'];removed=dto['removed_ids']
    for values in (changed,created,removed):
        if not isinstance(values,list) or ids([dict(id=value) for value in values])!=values:fail('Invalid prepared object IDs')
    if not sources or not changed:fail('A commit requires existing changed parent/object sources')
    if ids(dto['descriptions'])!=changed+created or set(source_ids)!=set(changed)|set(removed):fail('Prepared object scope mismatch')
    if set(changed)&set(created) or set(removed)&(set(changed)|set(created)):fail('Overlapping prepared operations')
    if set(ids(dto['verification']))!=set(changed)|set(created):fail('Prepared readback coverage mismatch')
    descriptions={row['id']:row for row in dto['descriptions']}
    for row in sources:
        for k in ('original','local'):
            if not re.fullmatch('[0-9a-f]{40}',row[k]):fail('Invalid source object version')
        if type(row['version']) is not int or type(row['own_version']) is not int:fail('Invalid source version number')
    for row in dto['verification']:
        checksum(row['body_sha256'])
        validate_metadata_proof(row)
        if any(key in row and descriptions[row['id']].get(key)!=row[key] for key in ('parent_id','owner_id')):
            fail('Readback owner proof differs from prepared description')
        names=[stream['name'] for stream in row['streams']]
        if len(names)!=len(set(names)):fail('Duplicate readback stream')
        validate_stream_proof(row)
        entries=[stream for stream in dto['externals'] if stream['object_id']==row['id']]
        external={stream['name']:stream for stream in entries}
        if len(external)!=len(entries) or set(external)!=set(names):fail('Readback proof has incomplete stream coverage')
        for stream in row['streams']:
            if 'version' in stream and (external[stream['name']]['action']!=0 or external[stream['name']]['version']!=stream['version']):
                fail('Readback version proof must refer to a preserved stream')
    checksum(data['packet_sha256'])
    if dto['repository']!=binding['repository'] or dto['platform']!=binding['platform']:fail('Prepared repository binding mismatch')
    if 'partial_basis' in data:
        basis=data['partial_basis']
        if (not isinstance(basis,dict) or set(basis)!={'baseline_id','cache_directory','refresh_required'}
                or not isinstance(basis.get('baseline_id'),str) or not re.fullmatch('[0-9a-f]{32}',basis['baseline_id'])
                or basis['refresh_required'] is not True or not isinstance(basis['cache_directory'],str)
                or not Path(basis['cache_directory']).is_absolute()):fail('Invalid partial baseline effect')
    if data.get('baseline_update',{}).get('kind')=='partial-baseline-update':
        update=data['baseline_update']
        if 'partial_basis' in data:fail('Contradictory partial baseline effects')
        if (not isinstance(update.get('receipt_id'),str) or not re.fullmatch('[0-9a-f]{32}',update['receipt_id'])
                or not isinstance(update.get('cache_directory'),str) or not Path(update['cache_directory']).is_absolute()
                or not all(isinstance(update.get(k),str) and update[k] for k in ('python','executable'))):fail('Invalid partial baseline update')
        checksum(update['receipt_sha256'])
        if update.get('workspace_policy') not in (None,'update_clean_unselected_files'):fail('Unknown partial workspace policy')
        if type(update.get('refresh_representations',False)) is not bool:fail('Invalid partial representation refresh effect')


def save(request):
    directory=Path(request['directory']).resolve();packet=directory/'packet.bin'
    data=dict(schema=1,binding=request['binding'],sources=request['sources'],packet=request['packet'],packet_sha256=limits.file_digest(packet))
    if 'partial_basis' in request:data['partial_basis']=request['partial_basis']
    if request.get('baseline_update') is not None:data['baseline_update']=request['baseline_update']
    validate(data)
    path=directory/'prepared.json'
    if path.exists():fail('Prepared artifact already exists')
    value=seal(path,data)
    return dict(prepared_file=str(path),prepared_sha256=value)


def compatible(binding,config):
    if binding['url']!=config['url'] or binding['platform']!=config['platform']:fail('Prepared packet belongs to another repository/profile')
    if config.get('repository') is not None and config['repository']!=binding['repository']:fail('Prepared alias differs from profile')


def make_plan(params,config,runner):
    directory=Path(params['prepared_directory'])
    review=directory/'review.json'
    review_raw=read_raw(review);reviewed=decode(review_raw);review_hash=digest(review_raw)
    if reviewed.get('has_changes') is not True:fail('Preparation has no changes','no_changes')
    artifact_hash=limits.file_digest(directory/'prepared.json')
    data=artifact(directory,artifact_hash);compatible(data['binding'],config)
    label=params.get('label');comment=params['comment']
    task=re.match(r'^#?([A-Z][A-Z0-9]*-\d+):',comment)
    if task:
        if not comment.startswith('#'):fail('Jira commit comment must start with #KEY:')
        wanted='#'+task.group(1)
        if label is None:label=wanted
        if label!=wanted:fail('Jira label must equal the comment task key with #')
    inspect=dict(prepared_directory=str(directory),prepared_sha256=artifact_hash)
    if label:inspect['label_name']=label
    probe=runner('commit.inspect',inspect)
    if probe['repository_id']!=data['binding']['repository_id']:fail('Repository identity changed')
    matches=probe.get('labels',[])
    conflicts=list(probe['conflicts'])
    key=uuid.uuid4().hex;folder=Path(config['state_directory'])/'plans'/key;folder.mkdir(parents=True)
    operation=Path(config['state_directory'])/'operations'/(data['binding']['repository_id'].replace('-','')+'-'+data['packet_sha256'])
    plan=dict(schema=1,plan_id=key,prepared_directory=str(directory),prepared_sha256=artifact_hash,
              review_file=str(review),review_sha256=review_hash,packet_sha256=data['packet_sha256'],
              target=dict(data['binding'],username=config['username'],user_id=probe['user_id']),
              source_repository_version=data['packet']['repository_version'],comment=comment,
              label=dict(name=label,comment=comment if label else '',status='planned' if label else 'not_requested',existing=matches),
              configuration_version=probe['configuration_version'],capture_ids=[r['id'] for r in data['sources']],
              changes=data['packet']['descriptions'],removed_ids=data['packet']['removed_ids'],
              sources=data['sources'],captures=probe['captures'],ready=probe['ready'],conflicts=conflicts,
              operation_directory=str(operation),automatic_retry=False)
    if 'partial_basis' in data:plan['baseline_effect']=dict(updated=False,refresh_required=True,baseline_id=data['partial_basis']['baseline_id'])
    if data.get('baseline_update',{}).get('kind')=='partial-baseline-update':
        plan['baseline_effect']=dict(updated=False,update_planned=True,receipt_id=data['baseline_update']['receipt_id'])
        policy=data['baseline_update'].get('workspace_policy')
        if policy:plan['baseline_effect'].update(workspace_policy=policy,preserve_local_edits=True)
        else:plan['baseline_effect']['preserve_working_files']=True
        if data['baseline_update'].get('refresh_representations'):plan['baseline_effect']['refresh_representations']=True
    plan_file=folder/'plan.json';sha=seal(plan_file,plan)
    # The native packet and its review must remain the exact prepared input.
    artifact(directory,artifact_hash)
    if limits.file_digest(review)!=review_hash:fail('Review changed during planning')
    return dict(plan=plan,review=reviewed,plan_file=str(plan_file),plan_sha256=sha,executed=False,captured=False,committed=False)


def read_plan(params,config,verify_inputs=True):
    plan=unseal(params['plan_file'],params.get('approved_plan_sha256') or params.get('plan_sha256'))
    if plan['schema']!=1:fail('Unknown commit plan schema')
    compatible(plan['target'],config)
    if plan['target']['username']!=config['username']:fail('Approved commit user differs from profile')
    expected=Path(config['state_directory'])/'operations'/(plan['target']['repository_id'].replace('-','')+'-'+plan['packet_sha256'])
    if Path(plan['operation_directory']).resolve()!=expected.resolve():fail('Commit operation registry differs from plan')
    if verify_inputs:
        data=artifact(plan['prepared_directory'],plan['prepared_sha256'])
        if data['packet_sha256']!=plan['packet_sha256'] or limits.file_digest(plan['review_file'])!=plan['review_sha256']:fail('Approved prepared input changed')
    return plan


def checked_result(result,already_executed=False):
    result=dict(result,already_executed=already_executed)
    if result.get('outcome_unknown'):fail('Commit outcome is unknown; use changes.status, never resend','outcome_unknown')
    if result.get('committed') is not True:fail('Commit was not confirmed; use changes.status for the recorded phase','commit_failed')
    return result


def execute(params,config,runner):
    if params.get('execute') is not True:fail('Explicit execute=true is required','approval_required')
    plan=read_plan(params,config)
    if not plan['ready']:fail('Commit plan has unresolved conflicts')
    operation=Path(plan['operation_directory']);operation.mkdir(parents=True,exist_ok=True)
    with journal.locked(operation):
        attempted=operation/'attempt.json';result_file=operation/'result.json'
        if attempted.exists():
            old=unseal(attempted)
            if old['plan_sha256']!=params['approved_plan_sha256']:fail('This packet already has a commit attempt; inspect its status','operation_already_attempted')
            if result_file.exists():return checked_result(unseal(result_file),already_executed=True)
            fail('Commit attempt already started; inspect status, never resend automatically','outcome_unknown')
        seal(attempted,dict(plan_file=str(Path(params['plan_file']).resolve()),plan_sha256=params['approved_plan_sha256'],
                            repository_id=plan['target']['repository_id'],packet_sha256=plan['packet_sha256']))
        # A crash from this point is an inspect-only operation, including lost
        # capture replies. The journal is written by the existing lifecycle.
        result=runner('commit.execute',dict(plan_file=str(params['plan_file']),plan_sha256=params['approved_plan_sha256']))
        seal(result_file,result)
        return checked_result(result)


def status(params,config,runner):
    plan=read_plan(params,config,verify_inputs=False);operation=Path(plan['operation_directory'])
    out=dict(operation_directory=str(operation),attempted=(operation/'attempt.json').exists(),automatic_retry=False)
    for name,key in (('journal.json','journal'),('result.json','result'),('label.json','label_attempt')):
        if (operation/name).exists():out[key]=unseal(operation/name)
    try:
        read_plan(params,config)
        inspect=dict(prepared_directory=plan['prepared_directory'],prepared_sha256=plan['prepared_sha256'],strict_source=False)
        if plan['label']['name']:inspect['label_name']=plan['label']['name']
        version=out.get('label_attempt',{}).get('version') or out.get('result',{}).get('version')
        if plan['label']['status']=='planned' and type(version) is int and version>0:inspect['label_version']=version
        out['observed']=runner('commit.inspect',inspect)
        if 'label_version' in inspect:
            labels=out['observed'].get('version_labels',[])
            out['label_observed_verified']=len(labels)==1 and all(labels[0][key]==value for key,value in dict(
                version=version,name=plan['label']['name'],comment=plan['label']['comment']).items())
            out['commit_comment_verified']=out['observed'].get('commit_comment')==plan['comment']
    except (ValueError,OSError):
        out['observation_error']='Cannot inspect current objects with the approved inputs; the local journal is still available'
    return out


def journal_action(request):
    directory=Path(request['directory']).resolve();attempt=unseal(directory/'attempt.json')
    owner=journal.process_identity(os.getppid())
    if owner is None:fail('Cannot identify commit process')
    path=directory/'journal.json'
    with journal.locked(directory/'journal-lock'):
        if request['mode']=='journal_create':
            if path.exists() or request['plan_sha256']!=attempt['plan_sha256']:fail('Commit journal already exists or approval changed')
            data=dict(schema=1,revision=0,owner=owner,snapshot=request['snapshot'])
        else:
            data=unseal(path)
            if data['owner']!=owner or data['revision']!=request['revision']:fail('Commit journal changed or has another owner')
            data.update(revision=data['revision']+1,snapshot=request['snapshot'])
        journal.validate(data['snapshot']);seal(path,data)
    return dict(directory=str(directory),revision=data['revision'],snapshot=data['snapshot'])


def label_action(request):
    plan=unseal(request['plan_file'],request['plan_sha256']);directory=Path(plan['operation_directory'])
    attempt=unseal(directory/'attempt.json');state=unseal(directory/'journal.json')
    if (attempt['plan_sha256']!=request['plan_sha256'] or state['owner']!=journal.process_identity(os.getppid())
            or state['snapshot']['state']!='Помещено' or plan['label']['status']!='planned'):fail('Label requires this operation confirmed and approved')
    version=request['version']
    if type(version) is not int or version<1:fail('Label requires a concrete positive version')
    path=directory/'label.json'
    with journal.locked(directory/'journal-lock'):
        data=dict(plan_sha256=request['plan_sha256'],version=version,name=plan['label']['name'],comment=plan['label']['comment'],status='sending')
        if request['mode']=='label_begin':
            if path.exists():fail('Label attempt already exists; inspect status, never resend','outcome_unknown')
        else:
            previous=unseal(path)
            if previous!=data:fail('Label receipt changed')
            label=request['label']
            if any(label[k]!=data[k] for k in ('version','name','comment')):fail('Label readback differs from approval')
            data.update(status='verified',observed=label)
        seal(path,data)
    return dict(recorded=True)


def validate_stream_proof(proof):
    names=set()
    for stream in proof['streams']:
        if not isinstance(stream.get('name'),str) or not stream['name'] or stream['name'] in names:fail('Invalid readback stream name')
        names.add(stream['name'])
        if set(stream)=={'name','sha256'}:checksum(stream['sha256'])
        elif set(stream)=={'name','version'}:
            version=stream['version']
            if not isinstance(version,str) or not re.fullmatch('[0-9a-f]{32}00000000',version):fail('Invalid preserved readback stream version')
        else:fail('Expected one readback stream hash or preserved version')


def child_membership(groups):
    if not isinstance(groups,dict):fail('Invalid readback child proof')
    seen=set();members={}
    for cls,values in groups.items():
        if not isinstance(values,list):fail('Invalid readback child proof')
        try:valid=all(isinstance(value,str) and str(uuid.UUID(value))==value and uuid.UUID(value).int!=0 for value in [cls,*values])
        except (ValueError,TypeError,AttributeError):valid=False
        if not valid or seen&set(values) or len(values)!=len(set(values)):fail('Invalid readback child proof')
        members[cls]=set(values);seen.update(values)
    return members


def validate_metadata_proof(proof):
    if any(key in proof and not isinstance(proof[key],str) for key in ('metadata_name','descriptor')):fail('Invalid readback name/descriptor proof')
    for key in ('parent_id','owner_id'):
        if key not in proof:continue
        try:valid=isinstance(proof[key],str) and str(uuid.UUID(proof[key]))==proof[key]
        except (ValueError,TypeError,AttributeError):valid=False
        if not valid:fail('Invalid readback owner proof')
    if 'metadata_kind' in proof:
        import metadata_structure
        try:
            valid=metadata_structure.profile(proof['metadata_kind'])['xml_name']==proof['metadata_kind']
            valid=valid and str(uuid.UUID(proof['class_id']))==proof['class_id'] and uuid.UUID(proof['class_id']).int!=0
        except (ValueError,TypeError,AttributeError,KeyError):valid=False
        if not valid:fail('Invalid readback metadata class proof')
    if 'position' in proof and (type(proof['position']) is not int or not 0<=proof['position']<=4294967295):fail('Invalid readback position proof')
    if 'children' in proof:
        members=child_membership(proof['children'])
        if 'native_children' in proof and child_membership(proof['native_children'])!=members:
            fail('Native and descriptor child memberships differ')
    elif 'native_children' in proof:fail('Missing readback child descriptor proof')
    if 'features' in proof:
        values=proof['features']
        if not isinstance(values,list) or any(not isinstance(value,str) for value in values):fail('Invalid readback feature proof')
        try:valid=all(str(uuid.UUID(value))==value and uuid.UUID(value).int!=0 for value in values)
        except (ValueError,TypeError,AttributeError):valid=False
        if not valid or len(set(values))!=len(values):fail('Invalid readback feature proof')
    if 'relations' not in proof:return
    rows=proof['relations']
    if not isinstance(rows,dict):fail('Invalid readback relation proof')
    for key,value in rows.items():
        try:valid=str(uuid.UUID(key))==key and uuid.UUID(key).int!=0
        except (ValueError,TypeError,AttributeError):valid=False
        if not valid or type(value) is not int or value not in (0,1):fail('Invalid readback relation proof')


def verified_children(metadata,body,expected,declared_kind=None,*,native_children=None):
    """Snapshots may omit field 12; the native body still contains its children."""
    import metadata_context,metadata_identifiers,native_object_reader,native_streams
    descriptor=metadata_context.child_groups(metadata)
    if len(metadata[12])>1 and descriptor!=expected:return False
    known=metadata_identifiers.class_labels().get(native.val(metadata[2]))
    if known is not None and declared_kind is not None and native_streams.family(known)!=native_streams.family(declared_kind):return False
    kind=declared_kind or known
    if kind is None:return False
    expected_native=expected if native_children is None else native_children
    groups=native_object_reader.stored_collections(native.Parser(body.decode('utf-8-sig')).documents(),native_streams.family(kind),expected_native.keys())
    return {cls:ids for cls,ids in groups.items() if ids}==expected_native


def verify_contents(source,oid,proof):
    """Verify full stream coverage, decoding only streams with content proofs."""
    import serialization_context
    validate_stream_proof(proof)
    validate_metadata_proof(proof)
    hashes={row['name']:row['sha256'] for row in proof['streams'] if 'sha256' in row}
    preserved={row['name']:row['version'] for row in proof['streams'] if 'version' in row}
    for _,docs,body,streams in external_data.iter_native(source,{oid},partial_externals=bool(preserved),
            stream_filter=lambda _,name:name in hashes):
        raw_body=native.inflate(body)
        versions={name:uuid.UUID(value).bytes_le.hex()+'00000000' for name,value in serialization_context.external_versions(docs[0][11]).items()}
        if (set(versions)!=hashes.keys()|preserved.keys() or any(versions[name]!=version for name,version in preserved.items())
                or digest(raw_body)!=proof['body_sha256']
                or 'relations' in proof and native.metadata_relations(docs[0][14])!=proof['relations']
                or 'class_id' in proof and native.val(docs[0][2])!=proof['class_id']
                or 'parent_id' in proof and native.val(docs[0][3])!=proof['parent_id']
                or 'owner_id' in proof and native.val(docs[0][4])!=proof['owner_id']
                or 'metadata_name' in proof and native.val(docs[0][9])!=proof['metadata_name']
                or 'descriptor' in proof and native.val(docs[0][15])!=proof['descriptor']
                or 'children' in proof and not verified_children(docs[0],raw_body,proof['children'],proof.get('metadata_kind'),
                                                                  native_children=proof.get('native_children'))
                or 'position' in proof and int(native.val(docs[0][10]))!=proof['position']
                or 'features' in proof and (len(docs[0][13])!=1+len(proof['features']) or int(native.val(docs[0][13][0]))!=len(proof['features']) or set(native.val(value) for value in docs[0][13][1:])!=set(proof['features']))
                or {name:digest(native.inflate(value)) for name,value in streams.items()}!=hashes):
            fail('Committed native contents differ from the reviewed packet','readback_mismatch')


def verify_snapshot(request):
    plan=unseal(request['plan_file'],request['plan_sha256'])
    data=artifact(plan['prepared_directory'],plan['prepared_sha256']);oid=request['object_id']
    proof=next(row for row in data['packet']['verification'] if row['id']==oid)
    source=FileStorage(request['snapshot_file'])
    verify_contents(source,oid,proof)
    return dict(verified=True,object_id=oid)


def run(request):
    mode=request['mode']
    if mode=='identity':return dict(repository_id=repository_cache.identity(dict(repository_info=request['repository_info'])))
    if mode=='save':return save(request)
    if mode in ('journal_create','journal_save'):
        (Path(request['directory'])/'journal-lock').mkdir(exist_ok=True)
        return journal_action(request)
    if mode=='verify_snapshot':return verify_snapshot(request)
    if mode in ('label_begin','label_verified'):return label_action(request)
    fail('Unknown commit artifact mode')


if __name__=='__main__':
    from serializer_cli import run as cli
    cli(run)
