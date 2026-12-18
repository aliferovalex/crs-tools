"""Reviewed, one-attempt agent commits and read-only observations."""
from collections import defaultdict
import base64
import os
from pathlib import Path
import re
import uuid
from zlib import error as DeflateError

from crs_tools.repository import external_data
from crs_tools.changes import commit_graph_check
from crs_tools.formats import commit_json
from crs_tools.changes import commit_journal
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.changes import packet_builder
from crs_tools.runtime import platform_profiles
from crs_tools.changes import preparation_journal as journal
from crs_tools.changes.preparation_journal import digest, encoded
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits

MAX_JSON=128*1024*1024
STREAM_JSON_BYTES=8*1024*1024


class CommitError(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code


class ReadbackMismatch(CommitError):
    def __init__(self,field,stream=None):
        super().__init__('readback_mismatch',f'Committed native contents differ from the reviewed packet: {field}')
        self.field=field
        self.stream=stream


class PacketContentMismatch(CommitError):
    def __init__(self, object_id, field, stream=None, *, decode_error=None, evidence='prepared packet'):
        location = object_id if stream is None else f'{object_id} {stream}'
        if decode_error is None:
            message = f'Readback {field} proof differs from {evidence}: {location}'
        else:
            message = f'Cannot verify {field} in {evidence}: {location}: {decode_error}'
        super().__init__('commit_conflict', message)
        self.details = dict(status='mismatch', object_id=object_id, field=field)
        if stream is not None:
            self.details['stream'] = stream


def fail(message,code='commit_conflict'):raise CommitError(code,message)


def read_raw(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX_JSON:fail('Missing/oversized commit JSON')
    with path.open('rb') as stream:raw=stream.read(MAX_JSON+1)
    if len(raw)>MAX_JSON:fail('Oversized commit JSON')
    return raw


def load(path):return read_document(path)[0]


def decode(raw):
    return commit_json.decode(raw)


def seal(path,data):
    return commit_json.write_sealed(path,data)


def read_document(path,expected=None):
    """Read trusted local document formats, retaining the exact-byte identity."""
    path=Path(path)
    if path.is_symlink() or not path.is_file():fail('Missing commit JSON')
    with path.open('rb') as source:
        size=os.fstat(source.fileno()).st_size
        framed=size>STREAM_JSON_BYTES and source.peek(len(commit_json.HEADER)).startswith(commit_json.HEADER)
        if size<=MAX_JSON and not framed:
            raw=source.read(size+1)
            if len(raw)!=size:fail('Commit JSON changed while reading')
            fingerprint=digest(raw)
            if expected is not None and fingerprint!=expected:fail('Approved commit file changed')
            return decode(raw),fingerprint
        try:
            data,fingerprint=commit_json.read_large(source,size)
        except ValueError as error:
            fail(str(error))
    if expected is not None and fingerprint!=expected:fail('Approved commit file changed')
    return data,fingerprint


def unseal(path,expected=None):
    envelope,_=read_document(path,expected)
    if (not isinstance(envelope,dict) or envelope.get('schema')!=1 or 'data' not in envelope
            or envelope.get('sha256')!=commit_json.canonical_hash(envelope['data'])):fail('Commit metadata checksum mismatch')
    return envelope['data']


def checksum(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):fail('Expected lowercase SHA256')
    return value


def _packet_digest(directory):
    packet=directory/'packet.bin'
    if packet.is_symlink() or directory not in packet.resolve().parents:fail('Packet path escapes prepared directory')
    if not packet.is_file():fail('Prepared packet changed')
    size=packet.stat().st_size
    budget=limits.get('packet_bytes',file_backed=True)
    if size<=0:fail('Prepared packet changed')
    if budget is not None and size>budget:fail('Prepared packet exceeds packet_bytes')
    return limits.file_digest(packet)


def artifact(directory,expected=None):
    directory=Path(directory).resolve();path=directory/'prepared.json'
    data=unseal(path,expected)
    if _packet_digest(directory)!=data['packet_sha256']:fail('Prepared packet changed')
    validate(data)
    return data


def validate(data):
    if data.get('schema')!=1:fail('Unknown prepared artifact schema')
    binding=data['binding'];uuid.UUID(binding['repository_id']);uuid.UUID(data['packet']['repository_version'])
    dto=data['packet'];sources=data['sources']
    if ('source_metadata_revision' in dto and
            (type(dto['source_metadata_revision']) is not int or dto['source_metadata_revision']!=6)):
        fail('Invalid prepared source metadata revision')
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
    external_by_object=defaultdict(list)
    for stream in dto['externals']:external_by_object[stream['object_id']].append(stream)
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
        validate_stream_proof(row,source_metadata_revision=dto.get('source_metadata_revision'))
        entries=external_by_object[row['id']]
        external={stream['name']:stream for stream in entries}
        if len(external)!=len(entries) or set(external)!=set(names):fail('Readback proof has incomplete stream coverage')
        for stream in row['streams']:
            if 'version' in stream and (external[stream['name']]['action']!=0 or external[stream['name']]['version']!=stream['version']):
                fail('Readback version proof must refer to a preserved stream')
    if 'retained_form_verification' in dto:
        validate_retained_forms(dto, descriptions, sources, external_by_object)
    if 'retained_language_verification' in dto:
        validate_retained_languages(dto, descriptions, external_by_object)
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


def validate_targets(packet):
    """Reject stale target expectations before a plan can acquire captures."""
    descriptions={row['id']:row for row in packet['descriptions']}
    fields={'class_id':'class_id','metadata_name':'name','position':'pos'}
    for proof in packet['verification']:
        target=descriptions[proof['id']]
        for field,key in fields.items():
            if field in proof and proof[field]!=target.get(key):
                fail(f'Readback {field} proof differs from prepared description: {proof["id"]}')
        descriptor=proof.get('descriptor')
        if descriptor and descriptor.rpartition('.')[2]!=target.get('name'):
            fail(f'Readback descriptor proof differs from prepared name: {proof["id"]}')


def form_service_path(owner, proof):
    return f"{owner['class_id']}.{owner['name']}.{proof['class_id']}.{proof['metadata_name']}"


def validate_retained_forms(packet, descriptions, sources, external_by_object):
    from crs_tools.metadata.metadata_identifiers import class_id

    fields = {'id', 'class_id', 'parent_id', 'owner_id', 'metadata_name', 'descriptor', 'position',
              'own_version', 'body_sha256', 'streams'}
    owner_classes = {class_id(form): class_id(owner)
                     for form, owner in (('DocumentForm', 'Document'), ('CatalogForm', 'Catalog'))}
    previous = {row['id']: row for row in sources}
    excluded = descriptions.keys() | previous.keys() | external_by_object.keys()
    excluded.update(row['id'] for row in packet['requested'])
    proofs = packet['retained_form_verification']
    if not isinstance(proofs, list):
        fail('Invalid retained form proof list')
    for proof in proofs:
        if not isinstance(proof, dict) or set(proof) != fields:
            fail('Invalid retained form proof')
        oid = proof['id']
        if str(uuid.UUID(oid)) != oid or oid == native.ZERO or oid in excluded:
            fail('Invalid retained form proof scope')
        excluded.add(oid)
        checksum(proof['body_sha256'])
        validate_metadata_proof(proof)
        validate_stream_proof(proof,source_metadata_revision=packet.get('source_metadata_revision'))
        parent = descriptions.get(proof['parent_id'])
        old = previous.get(proof['parent_id'])
        if (parent is None or old is None or parent['name'] == old['name']
                or parent['class_id'] != owner_classes.get(proof['class_id'])):
            fail('Retained form proof requires its renamed owner')
        if proof['descriptor'] != form_service_path(parent, proof):
            fail('Invalid retained form service path')
        if (any('version' not in row for row in proof['streams'])
                or oid+'.0' not in {row['name'] for row in proof['streams']}):
            fail('Retained form proof requires saved versions of its streams')


def validate_retained_languages(packet, descriptions, external_by_object):
    from crs_tools.metadata.metadata_identifiers import class_id

    language = class_id('Language')
    requested = {row['id']: row for row in packet['requested']}
    written = {proof['id']: proof for proof in packet['verification']}
    seen = set(descriptions) | set(packet['removed_ids']) | set(external_by_object)
    proofs = packet['retained_language_verification']
    if not isinstance(proofs,list) or not proofs or packet.get('source_metadata_revision')!=6:
        fail('Invalid retained language proof list')
    for proof in proofs:
        fields = {'id','original','local','version','own_version','body_sha256','streams'}
        if not isinstance(proof,dict) or set(proof)!=fields:
            fail('Invalid retained language proof')
        oid = proof['id']
        row = requested.get(oid)
        if oid in seen or row is None or row['class_id']!=language:
            fail('Invalid retained language proof scope')
        seen.add(oid)
        root = written.get(row['parent_id'],{})
        groups = root.get('native_children',root.get('children',{}))
        position = row['pos']
        if (root.get('metadata_kind')!='Configuration' or language not in root.get('unordered_children',())
                or type(position) is not int or position<0 or groups.get(language,[])[position:position+1]!=[oid]):
            fail('Retained language request differs from the changed root registration')
        if (any(proof[key]!=row[key] or not re.fullmatch('[0-9a-f]{40}',proof[key]) for key in ('original','local'))
                or type(proof['version']) is not int or proof['version']<1
                or type(proof['own_version']) is not int or proof['own_version']<0):
            fail('Invalid retained language source version')
        checksum(proof['body_sha256'])
        validate_stream_proof(proof,source_metadata_revision=6)
        if any('version' not in stream for stream in proof['streams']):
            fail('Retained language proof requires saved stream versions')


def reviewed_scope(data):
    """Bind the plan to the source snapshot and the exact submitted descriptors."""
    packet = data['packet']
    sources = data['sources']
    validate_targets(packet)
    try:
        commit_graph_check.validate_descriptions(packet, {row['id']: row for row in sources})
        requested = commit_graph_check.request_index(packet)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        fail(str(error) if isinstance(error, ValueError) else 'Invalid commit descriptor')
    scope = dict(source_repository_version=packet['repository_version'], sources=sources,
                 capture_ids=[row['id'] for row in sources], changes=packet['descriptions'],
                 removed_ids=packet['removed_ids'])
    retained = {row['id'] for row in packet.get('retained_language_verification', ())}
    if retained:
        scope['requested_only_languages'] = [row for oid, row in requested.items() if oid in retained]
    update = data.get('baseline_update', {})
    if update.get('kind') == 'partial-baseline-update':
        effect = dict(updated=False, update_planned=True, receipt_id=update['receipt_id'])
        if update.get('workspace_policy'):
            effect.update(workspace_policy=update['workspace_policy'], preserve_local_edits=True)
        else:
            effect['preserve_working_files'] = True
        if update.get('refresh_representations'):
            effect['refresh_representations'] = True
        scope['baseline_effect'] = effect
    elif 'partial_basis' in data:
        scope['baseline_effect'] = dict(updated=False, refresh_required=True,
                                        baseline_id=data['partial_basis']['baseline_id'])
    return scope


def verify_scope(plan, expected):
    for field in sorted(expected.keys() | {'requested_only_languages', 'baseline_effect'}):
        if ((field in plan) != (field in expected)
                or field in expected and commit_json.canonical_hash(plan[field]) != commit_json.canonical_hash(expected[field])):
            fail('Approved scope differs from prepared packet: ' + field)


def save(request):
    directory=Path(request['directory']).resolve()
    actual=_packet_digest(directory)
    if 'packet_sha256' in request and request['packet_sha256']!=actual:fail('Prepared packet changed before publication')
    data=dict(schema=1,binding=request['binding'],sources=request['sources'],packet=request['packet'],packet_sha256=actual)
    if 'partial_basis' in request:data['partial_basis']=request['partial_basis']
    if request.get('baseline_update') is not None:data['baseline_update']=request['baseline_update']
    validate(data)
    reviewed_scope(data)
    path=directory/'prepared.json'
    if path.exists():fail('Prepared artifact already exists')
    value=seal(path,data)
    return dict(prepared_file=str(path),prepared_sha256=value)


def compatible(binding,config):
    if binding['url']!=config['url'] or binding['platform']!=config['platform']:fail('Prepared packet belongs to another repository/profile')
    if config.get('repository') is not None and config['repository']!=binding['repository']:fail('Prepared alias differs from profile')


def review_diff(directory,review,*,approved=False):
    """Resolve the single review diff in its own prepared directory."""
    if 'diff_file' not in review and 'diff_sha256' not in review:return {}
    path=directory/'plan.diff'
    if (not isinstance(review.get('diff_file'),str) or Path(review['diff_file']).resolve()!=path
            or path.is_symlink() or not path.is_file()):fail('Missing or invalid prepared diff file')
    observed=limits.file_digest(path)
    expected=review.get('diff_sha256')
    if expected is None and not approved and isinstance(review.get('plan'),dict):
        expected=review['plan'].get('diff_sha256')
    if (approved or expected is not None) and checksum(expected)!=observed:fail('Prepared diff changed')
    return dict(diff_file=str(path),diff_sha256=observed)


def make_plan(params,config,runner):
    directory=Path(params['prepared_directory']).resolve()
    review=directory/'review.json'
    reviewed,review_hash=read_document(review)
    if reviewed.get('has_changes') is not True:fail('Preparation has no changes','no_changes')
    diff=review_diff(directory,reviewed)
    artifact_hash=limits.file_digest(directory/'prepared.json')
    data=artifact(directory,artifact_hash);compatible(data['binding'],config)
    scope = reviewed_scope(data)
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
              comment=comment,
              label=dict(name=label,comment=comment if label else '',status='planned' if label else 'not_requested',existing=matches),
              configuration_version=probe['configuration_version'],captures=probe['captures'],
              ready=probe['ready'],conflicts=conflicts,operation_directory=str(operation),
              automatic_retry=False,**scope,**diff)
    plan_file=folder/'plan.json';sha=seal(plan_file,plan)
    # The native packet and its review must remain the exact prepared input.
    artifact(directory,artifact_hash)
    if limits.file_digest(review)!=review_hash:fail('Review changed during planning')
    if diff:review_diff(directory,plan,approved=True)
    return dict(plan=plan,review=reviewed,plan_file=str(plan_file),plan_sha256=sha,executed=False,captured=False,committed=False)


def read_plan(params,config,verify_inputs=True):
    plan=unseal(params['plan_file'],params.get('approved_plan_sha256') or params.get('plan_sha256'))
    if plan['schema']!=1:fail('Unknown commit plan schema')
    compatible(plan['target'],config)
    if plan['target']['username']!=config['username']:fail('Approved commit user differs from profile')
    expected=Path(config['state_directory'])/'operations'/(plan['target']['repository_id'].replace('-','')+'-'+plan['packet_sha256'])
    if Path(plan['operation_directory']).resolve()!=expected.resolve():fail('Commit operation registry differs from plan')
    if verify_inputs:verify_plan_inputs(plan)
    return plan


def verify_plan_inputs(plan):
    data=artifact(plan['prepared_directory'],plan['prepared_sha256'])
    if data['packet_sha256']!=plan['packet_sha256'] or limits.file_digest(plan['review_file'])!=plan['review_sha256']:fail('Approved prepared input changed')
    review_diff(Path(plan['prepared_directory']).resolve(),plan,approved=True)
    return data


def checked_result(result,already_executed=False):
    result=dict(result,already_executed=already_executed)
    if result.get('outcome_unknown'):fail('Commit outcome is unknown; use changes.status, never resend','outcome_unknown')
    if result.get('committed') is not True:fail('Commit was not confirmed; use changes.status for the recorded phase','commit_failed')
    return result


def execute(params,config,runner):
    if params.get('execute') is not True:fail('Explicit execute=true is required','approval_required')
    plan=read_plan(params,config,verify_inputs=False)
    data=verify_plan_inputs(plan)
    if not plan['ready']:fail('Commit plan has unresolved conflicts')
    operation=Path(plan['operation_directory']);operation.mkdir(parents=True,exist_ok=True)
    with journal.locked(operation):
        attempted=operation/'attempt.json';result_file=operation/'result.json'
        if attempted.exists():
            old=unseal(attempted)
            if old['plan_sha256']!=params['approved_plan_sha256']:fail('This packet already has a commit attempt; inspect its status','operation_already_attempted')
            if result_file.exists():return checked_result(unseal(result_file),already_executed=True)
            fail('Commit attempt already started; inspect status, never resend automatically','outcome_unknown')
        verify_scope(plan, reviewed_scope(data))
        seal(attempted,dict(plan_file=str(Path(params['plan_file']).resolve()),plan_sha256=params['approved_plan_sha256'],
                            repository_id=plan['target']['repository_id'],packet_sha256=plan['packet_sha256']))
        # A crash from this point is an inspect-only operation, including lost
        # capture replies. The journal is written by the existing lifecycle.
        result=runner('commit.execute',dict(plan_file=str(params['plan_file']),plan_sha256=params['approved_plan_sha256']))
        seal(result_file,result)
        return checked_result(result)


def cleanup_version(operation):
    path=operation/'result.json'
    if not path.exists():return None
    recorded=unseal(path)
    number=recorded.get('version')
    if recorded.get('outcome_unknown') is True and recorded.get('committed') is None and number is None:
        return None
    if (recorded.get('committed') is not True or recorded.get('outcome_unknown') is not False
            or type(number) is not int or number<1):
        fail('Capture cleanup requires a confirmed commit version')
    return number


def cleanup(params,config,runner):
    if params.get('execute') is not True:fail('Explicit execute=true is required','approval_required')
    plan=read_plan(params,config)
    operation=Path(plan['operation_directory'])
    if not (operation/'journal.json').is_file():fail('Capture cleanup requires a confirmed commit version or a recorded send journal')
    approved=params['approved_plan_sha256']
    receipt=operation/'capture-cleanup.json'
    with journal.locked(operation):
        cleanup_version(operation)
        if receipt.exists():
            saved=unseal(receipt)
            if saved['plan_sha256']!=approved:fail('Capture cleanup receipt differs from approval')
            label_done = (plan['label']['status'] != 'planned'
                          or saved.get('label', {}).get('status') == 'verified')
            if not saved['capture_cleanup']['retained'] and label_done:
                return dict(saved,already_executed=True)
        result=runner('commit.cleanup',dict(plan_file=str(params['plan_file']),plan_sha256=approved))
        record=dict(result,plan_sha256=approved)
        seal(receipt,record)
        return record


def status(params,config,runner):
    plan=read_plan(params,config,verify_inputs=False);operation=Path(plan['operation_directory'])
    out=dict(operation_directory=str(operation),attempted=(operation/'attempt.json').exists(),automatic_retry=False)
    if (operation/'journal.json').exists():
        try:
            out['journal']=read_commit_journal(operation,params['plan_sha256'])
        except (ValueError,OSError,KeyError,TypeError):
            out['journal_error']='Cannot verify the local commit journal'
    for name,key in (('result.json','result'),('label.json','label_attempt'),('capture-cleanup.json','cleanup')):
        if (operation/name).exists():out[key]=unseal(operation/name)
    try:
        verify_plan_inputs(plan)
        inspect=dict(prepared_directory=plan['prepared_directory'],prepared_sha256=plan['prepared_sha256'],strict_source=False)
        result=out.get('result')
        if result is None:
            phase=out.get('journal',{}).get('snapshot',{}).get('state')
            pending_readback=phase in ('Отправка','ИсходНеизвестен','Помещено','ПомещеноОсноваНеОбновлена')
        else:
            pending_readback=result.get('readback_verified') is not True and (
                result.get('outcome_unknown') is True or result.get('committed') is True)
        if out['attempted'] and pending_readback:
            try:attempt=unseal(operation/'attempt.json')
            except (ValueError,OSError):attempt=None
            if (isinstance(attempt,dict) and attempt.get('plan_sha256')==params['plan_sha256']
                    and attempt.get('packet_sha256')==plan['packet_sha256']):
                inspect['verify_native']=True
                if result and type(result.get('version')) is int:
                    inspect['readback_version']=result['version']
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


def read_commit_journal(directory,plan_sha256):
    data=unseal(directory/'journal.json')
    if data['schema']==1:
        journal.validate(data['snapshot'])
        return data
    if data['schema']==2:return commit_journal.read_events(directory,data,plan_sha256)
    fail('Unknown commit journal schema')


def journal_action(request, *, owner_pid=None):
    directory=Path(request['directory']).resolve();attempt=unseal(directory/'attempt.json')
    owner=journal.process_identity(os.getppid() if owner_pid is None else owner_pid)
    if owner is None:fail('Cannot identify commit process')
    path=directory/'journal.json'
    with journal.locked(directory/'journal-lock'):
        if request['mode']=='journal_create':
            if path.exists() or (directory/commit_journal.EVENTS).exists() or request['plan_sha256']!=attempt['plan_sha256']:fail('Commit journal already exists or approval changed')
            data=dict(schema=1,revision=0,owner=owner,snapshot=request['snapshot'])
        else:
            data=unseal(path)
            if data['schema']!=1 or data['owner']!=owner or data['revision']!=request['revision']:fail('Commit journal changed or has another owner')
            data.update(revision=data['revision']+1,snapshot=request['snapshot'])
        journal.validate(data['snapshot']);seal(path,data)
    return dict(directory=str(directory),revision=data['revision'],snapshot=data['snapshot'])


def label_action(request, *, owner_pid=None, resumed=False):
    plan=unseal(request['plan_file'],request['plan_sha256']);directory=Path(plan['operation_directory'])
    attempt=unseal(directory/'attempt.json');state=read_commit_journal(directory,request['plan_sha256'])
    owner=journal.process_identity(os.getppid() if owner_pid is None else owner_pid)
    if (attempt['plan_sha256']!=request['plan_sha256'] or (state['owner']!=owner and not resumed)
            or resumed and (owner_pid is None or owner is None)
            or state['snapshot']['state']!='Помещено' or plan['label']['status']!='planned'
            or state.get('incomplete_tail') or state['snapshot'].get('pending')):fail('Label requires this operation confirmed and approved')
    version=request['version']
    if type(version) is not int or version<1:fail('Label requires a concrete positive version')
    path=directory/'label.json'
    with journal.locked(directory/'journal-lock'):
        data=dict(plan_sha256=request['plan_sha256'],version=version,name=plan['label']['name'],comment=plan['label']['comment'],status='sending')
        if request['mode']=='label_begin':
            if path.exists():fail('Label attempt already exists; inspect status, never resend','outcome_unknown')
        else:
            label=request['label']
            if any(label[k]!=data[k] for k in ('version','name','comment')):fail('Label readback differs from approval')
            previous=unseal(path) if path.exists() else None
            if previous is None and owner_pid is None:fail('Label attempt is missing')
            if previous is not None and previous not in (data, dict(data,status='verified',observed=label)):
                fail('Label receipt changed')
            data.update(status='verified',observed=label)
        seal(path,data)
    return dict(recorded=True)


def validate_stream_proof(proof,*,source_metadata_revision=None):
    names=set()
    pattern='[0-9a-f]{40}' if source_metadata_revision==6 else '[0-9a-f]{32}00000000'
    for stream in proof['streams']:
        if not isinstance(stream.get('name'),str) or not stream['name'] or stream['name'] in names:fail('Invalid readback stream name')
        names.add(stream['name'])
        if set(stream)=={'name','sha256'}:checksum(stream['sha256'])
        elif set(stream)=={'name','version'}:
            version=stream['version']
            if not isinstance(version,str) or not re.fullmatch(pattern,version):fail('Invalid preserved readback stream version')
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
        from crs_tools.metadata import metadata_structure
        try:
            valid=metadata_structure.profile(proof['metadata_kind'])['xml_name']==proof['metadata_kind']
            valid=valid and str(uuid.UUID(proof['class_id']))==proof['class_id'] and uuid.UUID(proof['class_id']).int!=0
        except (ValueError,TypeError,AttributeError,KeyError):valid=False
        if not valid:fail('Invalid readback metadata class proof')
    if 'position' in proof and (type(proof['position']) is not int or not 0<=proof['position']<=4294967295):fail('Invalid readback position proof')
    if 'own_version' in proof and (type(proof['own_version']) is not int or proof['own_version']<0):fail('Invalid readback own version proof')
    if 'children' in proof:
        members=child_membership(proof['children'])
        if 'partial_children' in proof:
            if proof['partial_children'] is not True or 'native_children' not in proof:
                fail('Invalid addressed child descriptor proof')
            complete=child_membership(proof['native_children'])
            if members==complete or any(ids-complete.get(cls,set()) for cls,ids in members.items()):
                fail('Invalid addressed child descriptor membership')
        elif 'native_children' in proof and child_membership(proof['native_children'])!=members:
            fail('Native and descriptor child memberships differ')
    elif 'native_children' in proof:fail('Missing readback child descriptor proof')
    elif 'partial_children' in proof:fail('Missing addressed child descriptor proof')
    if 'unordered_children' in proof:
        from crs_tools.metadata.metadata_identifiers import class_id
        language=class_id('Language')
        if (proof['unordered_children']!=[language] or proof.get('metadata_kind')!='Configuration'
                or language not in proof.get('children',{})):
            fail('Invalid unordered child descriptor proof')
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


def child_proof_mismatch(metadata,body,proof,*,descriptor_scope=None):
    """Verify descriptor scope separately from complete native order."""
    from crs_tools.repository import metadata_context
    from crs_tools.metadata import metadata_identifiers
    from crs_tools.metadata import native_object_reader
    from crs_tools.metadata import native_streams

    descriptor=metadata_context.child_groups(metadata)
    expected=proof['children']
    expected_native=proof.get('native_children',expected)
    unordered=proof.get('unordered_children',())

    def descriptor_order(groups):
        return {cls:sorted(ids) if cls in unordered else ids for cls,ids in groups.items()}
    if len(metadata[12])>1:
        if proof.get('partial_children'):
            actual=child_membership(descriptor)
            complete=child_membership(expected_native)
            projected={cls:ids&descriptor_scope for cls,ids in complete.items() if ids&descriptor_scope} if descriptor_scope is not None else {}
            if actual!=complete and (descriptor_scope is None or actual!=projected):
                return 'children'
            for cls,ids in expected.items():
                known=[oid for oid in ids if oid in actual.get(cls,())]
                known_ids=set(known)
                observed=[oid for oid in descriptor.get(cls,()) if oid in known_ids]
                if cls not in unordered and observed!=known:return 'children'
        elif descriptor_order(descriptor)!=descriptor_order(expected):
            if descriptor_scope is None:return 'children'
            selected={}
            for cls,ids in expected.items():
                members=[oid for oid in ids if oid in descriptor_scope]
                if members:selected[cls]=members
            if descriptor_order(descriptor)!=descriptor_order(selected):return 'children'
    known=metadata_identifiers.class_labels().get(native.val(metadata[2]))
    declared_kind=proof.get('metadata_kind')
    if known is not None and declared_kind is not None and native_streams.family(known)!=native_streams.family(declared_kind):
        return 'metadata_kind'
    kind=declared_kind or known
    if kind is None:return 'metadata_kind'
    groups=native_object_reader.stored_collections(native.Parser(body.decode('utf-8-sig')).documents(),native_streams.family(kind),expected_native.keys())
    if {cls:ids for cls,ids in groups.items() if ids}!=expected_native:return 'native_children'
    return None


def verified_children(metadata,body,expected,declared_kind=None,*,native_children=None,descriptor_scope=None,unordered=()):
    proof=dict(children=expected,metadata_kind=declared_kind,unordered_children=unordered)
    if native_children is not None:proof['native_children']=native_children
    return child_proof_mismatch(metadata,body,proof,descriptor_scope=descriptor_scope) is None


def _stable_metadata_mismatch(metadata, proof):
    for field, slot in (('class_id', 2), ('parent_id', 3), ('owner_id', 4), ('metadata_name', 9), ('descriptor', 15)):
        if field in proof and native.val(metadata[slot]) != proof[field]:
            return field
    if 'position' in proof and int(native.val(metadata[10])) != proof['position']:
        return 'position'
    if 'relations' in proof and native.metadata_relations(metadata[14]) != proof['relations']:
        return 'relations'
    if 'features' in proof:
        count, *features = metadata[13]
        expected = set(proof['features'])
        if int(native.val(count)) != len(expected) or len(features) != len(expected) or {native.val(val) for val in features} != expected:
            return 'features'
    return None


def _body_proof_mismatch(metadata, body, proof, *, descriptor_scope=None):
    body_matches = digest(body) == proof['body_sha256']
    if 'children' in proof:
        try:
            field = child_proof_mismatch(metadata, body, proof, descriptor_scope=descriptor_scope)
        except ValueError:
            if not body_matches:
                return 'body_sha256'
            raise
        if field:
            return field
    return None if body_matches else 'body_sha256'


def _decode_packet_record(packed, oid, field, stream=None, *, evidence='prepared packet'):
    try:
        return native.inflate(packed)
    except (ValueError, DeflateError) as error:
        raise PacketContentMismatch(oid, field, stream, decode_error=error, evidence=evidence) from error


def verify_stream_hash(packed, oid, name, expected, *, evidence='prepared packet'):
    raw = _decode_packet_record(packed, oid, 'stream_sha256', name, evidence=evidence)
    if digest(raw) != expected:
        raise PacketContentMismatch(oid, 'stream_sha256', name, evidence=evidence)


def validate_packet_metadata(directory,packet,work_directory,*,consume=None):
    """Bind reviewed object metadata and content to the binary packet."""
    proofs={proof['id']:proof for proof in packet['verification']}
    external=defaultdict(dict)
    for row in packet.get('externals',()):
        external[row['object_id']][row['name']]=row
    if not external.keys()<=proofs.keys():
        fail('Prepared packet has externals outside the reviewed object scope')
    if not proofs:
        return {}
    descriptions={row['id']:row for row in packet['descriptions']}
    from tempfile import TemporaryDirectory
    from crs_tools.changes.configuration_version import _extract_packet_storage

    unresolved={}
    with TemporaryDirectory(prefix='crs-metadata-proof-',dir=work_directory) as work:
        storage=Path(work)/'storage.bin'
        with (Path(directory)/'packet.bin').open('rb') as source:
            graph=_extract_packet_storage(source,storage,include_graph=True)
        index=external_data.VersionIndex(FileStorage(storage))
        if index.entries.keys()!=proofs.keys():
            different = min(proofs.keys()-index.entries.keys() or index.entries.keys()-proofs.keys())
            raise PacketContentMismatch(different, 'object_payload')
        graph_headers={}
        for oid,meta_hash,body_hash,packed_hashes in index.select(None):
            proof=proofs[oid]
            metadata=repository_metadata.documents(index.payloads[meta_hash],oid)[0]
            # The verified storage index already hashes each exact compressed record.
            versions=repository_metadata.stream_versions(metadata)
            expected={name:row['version'] for name,row in external[oid].items()}
            active={name for name,row in external[oid].items() if row['action']==1}
            if active!=packed_hashes.keys():
                raise PacketContentMismatch(oid, 'streams', min(active ^ packed_hashes.keys()))
            if versions.keys()!=expected.keys():
                raise PacketContentMismatch(oid, 'streams', min(versions.keys() ^ expected.keys()))
            for name,version in expected.items():
                if versions[name]!=version:
                    raise PacketContentMismatch(oid, 'stream_version', name)
            for name,packed_hash in packed_hashes.items():
                if versions[name]==packed_hash:
                    continue
                if packet.get('source_metadata_revision')==6 or not versions[name].endswith('00000000'):
                    raise PacketContentMismatch(oid, 'stream_packed_sha1', name)
                unresolved.setdefault(oid,name)
            if field:=_stable_metadata_mismatch(metadata,proof):
                fail(f'Readback {field} proof differs from prepared packet: {oid}')
            binary_description=packet_builder.describe_header(metadata)
            for field,value in binary_description.items():
                if descriptions[oid][field]!=value:
                    fail(f'Target {field} differs from prepared packet: {oid}')
            # The packet header can be address-scoped while the body holds the full collection.
            scope={child for ids in proof.get('children',{}).values() for child in ids}
            field=_body_proof_mismatch(metadata,_decode_packet_record(index.payloads[body_hash],oid,'body_sha256'),
                                       proof,descriptor_scope=scope)
            if field:
                raise PacketContentMismatch(oid, field)
            hashes={row['name']:row['sha256'] for row in proof['streams'] if 'sha256' in row}
            for name,packed_hash in packed_hashes.items():
                verify_stream_hash(index.payloads[packed_hash], oid, name, hashes.get(name))
            graph_headers[oid]=commit_graph_check.record_bindings(oid,metadata)
        try:
            commit_graph_check.verify(graph,packet,graph_headers)
        except ValueError as error:
            fail(str(error))
        if consume is not None:
            consume(index)
    return unresolved


def written_stream_versions(packet):
    """Versions bound to the approved packed bytes, grouped by object."""
    versions = defaultdict(dict)
    for row in packet.get('externals', ()):
        if row['action'] == 1:
            versions[row['object_id']][row['name']] = row['version']
    return versions


def verify_contents(source,oid,proof,*,descriptor_scope=None,source_metadata_revision=None,written_versions=None):
    """Verify full stream coverage, decoding only streams with content proofs."""
    validate_stream_proof(proof,source_metadata_revision=source_metadata_revision)
    validate_metadata_proof(proof)
    hashes={row['name']:row['sha256'] for row in proof['streams'] if 'sha256' in row}
    preserved={row['name']:row['version'] for row in proof['streams'] if 'version' in row}
    index=external_data.version_index(source)
    for _,docs,body,streams in external_data.iter_native(index,{oid},partial_externals=bool(preserved),
            stream_filter=lambda _,name:name in hashes):
        metadata=docs[0]
        if source_metadata_revision==6 and repository_metadata.revision(metadata)!='6':
            raise ReadbackMismatch('source_metadata_revision')
        if field:=_stable_metadata_mismatch(metadata,proof):
            raise ReadbackMismatch(field)
        if 'own_version' in proof and int(native.val(metadata[6]))!=proof['own_version']:
            raise ReadbackMismatch('own_version')

        if field:=_body_proof_mismatch(metadata,native.inflate(body),proof,descriptor_scope=descriptor_scope):
            raise ReadbackMismatch(field)

        versions=repository_metadata.stream_versions(metadata)
        unexpected=(versions.keys()^(hashes.keys()|preserved.keys()))|(streams.keys()^hashes.keys())
        if unexpected:raise ReadbackMismatch('streams',min(unexpected))
        for name,version in preserved.items():
            if versions[name]!=version:raise ReadbackMismatch('stream_version',name)
        if repository_metadata.revision(metadata)=='6':
            (_,_,_,packed_hashes),=index.select({oid})
            for name in hashes:
                if versions[name]!=packed_hashes[name]:
                    raise ReadbackMismatch('stream_packed_sha1',name)
                if written_versions is not None and name in written_versions and versions[name]!=written_versions[name]:
                    raise ReadbackMismatch('stream_version',name)
        for name,expected in hashes.items():
            if digest(native.inflate(streams[name]))!=expected:raise ReadbackMismatch('stream_sha256',name)


def verify_snapshot(request):
    plan=unseal(request['plan_file'],request['plan_sha256'])
    data=artifact(plan['prepared_directory'],plan['prepared_sha256']);oid=request['object_id']
    packet=data['packet']
    proof=next(row for row in packet['verification'] if row['id']==oid)
    source=FileStorage(request['snapshot_file'])
    verify_contents(source,oid,proof,source_metadata_revision=packet.get('source_metadata_revision'),
                    written_versions=written_stream_versions(packet).get(oid))
    return dict(verified=True,object_id=oid)


def check_packet_envelope(request):
    size = request['bytes']
    budget = limits.get('packet_bytes', file_backed=True)
    if (type(size) is not int or size <= len(native.SERIALIZER)
            or budget is not None and size > budget
            or request['header'] != base64.b64encode(native.SERIALIZER).decode('ascii')):
        return dict(error_code='invalid_packet')
    try:
        uuid.UUID(request['repository_version'])
    except (ValueError, AttributeError):
        return dict(error_code='invalid_version')
    if 'platform' in request:
        try:
            profile = platform_profiles.profile(request['platform'])
        except ValueError:
            return dict(error_code='unsupported_platform')
        if request['legacy_only'] and profile != 'legacy':
            return dict(error_code='unsupported_platform')
    return dict(error_code='')


def run(request):
    mode=request['mode']
    if mode=='packet_envelope':return check_packet_envelope(request)
    if mode=='identity':return dict(repository_id=repository_metadata.identity(dict(repository_info=request['repository_info'])))
    if mode=='save':return save(request)
    if mode in ('journal_create','journal_save'):
        (Path(request['directory'])/'journal-lock').mkdir(exist_ok=True)
        return journal_action(request)
    if mode=='verify_snapshot':return verify_snapshot(request)
    if mode in ('label_begin','label_verified'):return label_action(request)
    fail('Unknown commit artifact mode')
