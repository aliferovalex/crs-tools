"""JSON boundary for agents; transport and compilation belong to CRS Tools."""
import argparse
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid
ROOT = Path(__file__).resolve().parents[1]
SERIALIZATION = ROOT / 'src' / 'Сериализация'
if str(SERIALIZATION) not in sys.path:
    sys.path.insert(0, str(SERIALIZATION))

from agent_users import ROLES, USER_ACTIONS, UserOperationError
from agent_users_copy import COPY_ACTIONS
import agent_queries
import agent_labels

MAX_RESULT_BYTES = 32 * 1024 * 1024
MODULE_RESTORE = 'history.restore_module'
OBJECT_RESTORE = 'history.restore_object'
OBJECTS_RESTORE = 'history.restore_objects'
OBJECTS_RECREATE = 'history.recreate_objects'
MODULE_PREPARE_ACTIONS = ('modules.prepare', MODULE_RESTORE)
RESTORE_ACTIONS = (MODULE_RESTORE, OBJECT_RESTORE, OBJECTS_RESTORE, OBJECTS_RECREATE)
PREPARATION_ACTIONS = ('changes.prepare', 'modules.prepare', *RESTORE_ACTIONS)
TASK_ACTIONS = ('workspace.create', 'workspace.edit', 'workspace.close', 'workspace.update', 'workspace.diff', 'workspace.prepare')
ACTIONS = {
    **agent_queries.QUERY_ACTIONS,
    **agent_labels.ACTIONS,
    'connect': set(),
    'objects.search': {'query', 'kind', 'class_id', 'offset', 'limit'},
    'objects.describe': {'object_id'},
    'objects.read': {'object_id', 'format','scoped','declaration_only'},
    'modules.read': {'object_id', 'module_path', 'output_file'},
    'workspace.init': {'directory', 'allow_partial'},
    'workspace.sync': {'dry_run', 'expected_commit'},
    'workspace.status': {'task', 'check_remote'},
    'workspace.instructions': {'interface'},
    'workspace.diff': {'task', 'sync', 'expected_commit', 'expected_task_commit'},
    'workspace.prepare': {'task', 'component', 'expected_diff_sha256', 'output_directory', 'base_cfe', 'main_cf'},
    'workspace.create': {'task', 'paths', 'expected_commit'},
    'workspace.edit': {'task', 'paths', 'expected_commit', 'expected_task_commit'},
    'workspace.close': {'task', 'dry_run', 'expected_commit', 'expected_task_commit'},
    'workspace.update': {'task', 'dry_run', 'sync', 'expected_commit', 'expected_task_commit'},
    'workspace.refresh': {'base_cfe', 'source_archive', 'output_file', 'source_cache', 'plan_only', 'materialize_cf'},
    'workspace.materialize': {'baseline_id', 'object_ids', 'root_collection_plan'},
    'workspace.conflicts': {'prepared_directory','refresh'},
    'workspace.resolve': {'prepared_directory','conflict_sha256','resolutions'},
    'changes.prepare': {'directory', 'baseline_directory', 'output_directory','object_id','expected_version','form_cf','resource_cf','base_cfe','main_cf'},
    'modules.prepare': {'object_id', 'module_path', 'source_file', 'expected_source_sha256', 'output_directory'},
    MODULE_RESTORE: {'object_id', 'module_path', 'version', 'output_directory'},
    OBJECT_RESTORE: {'object_id', 'version', 'output_directory', 'restore_names', 'restore_children'},
    OBJECTS_RESTORE: {'object_ids', 'version', 'output_directory', 'restore_names', 'restore_children'},
    OBJECTS_RECREATE: {'object_ids', 'version', 'output_directory'},
    'changes.plan': {'prepared_directory','comment','label'},
    'changes.commit': {'plan_file','approved_plan_sha256','execute'},
    'changes.cleanup': {'plan_file','approved_plan_sha256','execute'},
    'changes.status': {'plan_file','plan_sha256'},
    'users.list': set(),
    'users.plan': {'operation', 'user_id', 'name', 'role', 'password_env'},
    'users.apply': {'operation', 'user_id', 'name', 'role', 'password_env', 'execute', 'expected'},
    'users.copy.plan': {'source_profile'},
    'users.copy.apply': {'source_profile', 'approved_plan_sha256', 'execute'},
}


class CLIError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def fail(message, code='invalid_request'):
    raise CLIError(code, message)


def load_json(raw, limit=8 * 1024 * 1024):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: fail('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    if len(raw) > limit: fail('JSON exceeds size limit')
    try:
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique,
                          parse_constant=lambda value: fail('Non-finite JSON value'))
    except (UnicodeError, json.JSONDecodeError):
        fail('Expected UTF-8 JSON')


def keys(value, allowed, label):
    if not isinstance(value, dict): fail(label + ' must be an object')
    if set(value) - set(allowed): fail('Unknown ' + label + ' fields: ' + ', '.join(sorted(set(value)-set(allowed))))


def string(value, label, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or '\0' in value:
        fail(label + ' must be a string' + ('' if empty else ' and not empty'))
    return value


def guid(value, label):
    try: result = str(uuid.UUID(string(value, label)))
    except (ValueError, AttributeError): fail(label + ' must be a UUID')
    if result == str(uuid.UUID(int=0)): fail(label + ' must not be zero')
    return result


def validate(request):
    keys(request, {'schema', 'action', 'profile', 'params'}, 'request')
    if type(request.get('schema')) is not int or request['schema'] != 1: fail('schema must be 1')
    action = string(request.get('action'), 'action')
    if action not in ACTIONS: fail('Unknown action')
    string(request.get('profile'), 'profile')
    params = request.setdefault('params', {})
    keys(params, ACTIONS[action], 'params')
    if action == 'workspace.instructions' and params.setdefault('interface', 'both') not in ('cli','mcp','both'):
        fail('Expected interface cli, mcp or both')
    if action == 'workspace.status' and type(params.setdefault('check_remote', False)) is not bool:
        fail('check_remote must be boolean')
    if action in TASK_ACTIONS or (action == 'workspace.status' and 'task' in params):
        import agent_worktree
        try:
            if action in ('workspace.create', 'workspace.edit'):
                agent_worktree.validate(params)
            else:
                agent_worktree.task_name(params.get('task'))
                if action in ('workspace.update', 'workspace.diff') and type(params.setdefault('sync', True)) is not bool:
                    fail('sync must be boolean')
        except ValueError as exc:
            fail(str(exc))
    if action in ('workspace.sync', *TASK_ACTIONS):
        if action == 'workspace.prepare':
            if not re.fullmatch('[0-9a-f]{64}', string(params.get('expected_diff_sha256'), 'expected_diff_sha256')):
                fail('Expected diff_sha256 from workspace.diff')
            if 'component' in params:
                string(params['component'], 'component')
            if 'main_cf' in params and 'base_cfe' not in params:
                fail('main_cf requires base_cfe')
            for field in params.keys() & {'base_cfe', 'main_cf'}:
                string(params[field], field)
            out = Path(string(params.get('output_directory'), 'output_directory')).resolve()
            if out.exists(): fail('output_directory must not exist')
            params['output_directory'] = str(out)
        if action in ('workspace.sync', 'workspace.update', 'workspace.close') and type(params.setdefault('dry_run', True)) is not bool:
            fail('dry_run must be boolean')
        for key in ('expected_commit', 'expected_task_commit'):
            if key in params and not re.fullmatch('[0-9a-f]{40}', string(params[key], key)):
                fail(key + ' must be a Git commit ID')
    if action in agent_queries.QUERY_ACTIONS:
        agent_queries.validate(action, params, fail=fail, string=string, guid=guid)
    if action in agent_labels.ACTIONS:
        agent_labels.validate(action, params, fail=fail, string=string)
    if action == 'objects.search':
        params.setdefault('query', ''); string(params['query'], 'query', True)
        for name, default, low, high in [('offset', 0, 0, 10000000), ('limit', 100, 1, 1000)]:
            value = params.setdefault(name, default)
            if type(value) is not int or not low <= value <= high: fail(name + ' is out of range')
        if 'kind' in params:
            sys.path.insert(0, str(SERIALIZATION))
            import metadata_identifiers
            kind = params.pop('kind')
            if not isinstance(kind, str): fail('Unknown metadata kind')
            try: resolved = metadata_identifiers.class_id(kind)
            except ValueError: fail('Unknown metadata kind')
            if 'class_id' in params and guid(params['class_id'], 'class_id') != resolved: fail('kind and class_id disagree')
            params['class_id'] = resolved
        if 'class_id' in params: params['class_id'] = guid(params['class_id'], 'class_id')
    if action == 'objects.describe':
        params['object_id'] = guid(params.get('object_id'), 'object_id')
    if action == 'objects.read':
        for flag in ('scoped','declaration_only'):
            if flag in params and type(params[flag]) is not bool:fail(flag+' must be boolean')
        params['object_id'] = guid(params.get('object_id'), 'object_id')
        if params.setdefault('format', 'xml') not in ('native', 'xml'): fail('format must be native or xml')
        if params.get('declaration_only'):
            if params['format']!='xml':fail('declaration_only requires XML format')
            params['scoped']=True
    if action == 'modules.read':
        params['object_id'] = guid(params.get('object_id'), 'object_id')
        string(params.get('module_path'), 'module_path')
        if 'output_file' in params:
            string(params['output_file'], 'output_file')
    if action in ('modules.prepare', *RESTORE_ACTIONS):
        if action in (OBJECT_RESTORE, OBJECTS_RESTORE):
            for flag in ('restore_names','restore_children'):
                if flag in params and type(params[flag]) is not bool:
                    fail(flag+' must be a boolean')
        if action in (OBJECTS_RESTORE, OBJECTS_RECREATE):
            ids = params.get('object_ids')
            minimum = 1 if action == OBJECTS_RECREATE else 2
            if not isinstance(ids, list) or len(ids) < minimum:
                fail(f'object_ids must be an array of at least {minimum} UUID(s)')
            ids = [guid(oid, 'object_id') for oid in ids]
            if len(set(ids)) != len(ids):
                fail('object_ids must be distinct UUIDs')
            params['object_ids'] = sorted(ids)
        else:
            params['object_id'] = guid(params.get('object_id'), 'object_id')
        if action in MODULE_PREPARE_ACTIONS:
            string(params.get('module_path'), 'module_path')
        out = Path(string(params.get('output_directory'), 'output_directory')).resolve()
        if out.exists(): fail('output_directory must be a new separate directory')
        if action in RESTORE_ACTIONS:
            version = params.get('version')
            if type(version) is not int or not 1 <= version <= 2**31 - 1:
                fail('version must be a positive version number')
        else:
            checksum = string(params.get('expected_source_sha256'), 'expected_source_sha256')
            if not re.fullmatch('[0-9a-f]{64}', checksum): fail('expected_source_sha256 must be a lowercase SHA256')
            source = Path(string(params.get('source_file'), 'source_file')).resolve()
            if not source.is_file(): fail('source_file must exist')
            if out == source or out in source.parents: fail('output_directory must be a new separate directory')
            params['source_file'] = str(source)
        params['output_directory'] = str(out)
    if action=='changes.plan':
        path=Path(string(params.get('prepared_directory'),'prepared_directory')).resolve()
        if not path.is_dir():fail('prepared_directory must exist')
        params['prepared_directory']=str(path)
        if len(string(params.get('comment'),'comment'))>65536:fail('Comment is oversized')
        if 'label' in params and len(string(params['label'],'label'))>256:fail('Label is oversized')
    if action in ('workspace.conflicts','workspace.resolve'):
        path=Path(string(params.get('prepared_directory'),'prepared_directory')).resolve()
        if not path.is_dir():fail('prepared_directory must exist')
        params['prepared_directory']=str(path)
        if action=='workspace.conflicts':
            if type(params.get('refresh',False)) is not bool:fail('refresh must be boolean')
        else:
            def checksum(value,label,nullable=False):
                if nullable and value is None:return
                if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):fail(label+' must be lowercase SHA256')
            checksum(params.get('conflict_sha256'),'conflict_sha256')
            rows=params.get('resolutions')
            if not isinstance(rows,list) or len(rows)>10000:fail('resolutions must be an array of at most 10000 files')
            from frozen_inputs import relative
            found=set()
            for row in rows:
                keys(row,{'path','choice','expected_local_sha256','source_file','source_sha256'},'resolution')
                try:name=relative(row.get('path'))
                except ValueError:fail('Invalid conflict path')
                if name in found:fail('Duplicate conflict path')
                found.add(name)
                if row.get('choice') not in ('local','incoming','file'):fail('Unknown resolution choice')
                if 'expected_local_sha256' not in row:fail('expected_local_sha256 is required, or null for an absent file')
                checksum(row['expected_local_sha256'],'expected_local_sha256',True)
                if row['choice']=='file':
                    row['source_file']=str(Path(string(row.get('source_file'),'source_file')).absolute().resolve())
                    checksum(row.get('source_sha256'),'source_sha256')
                elif 'source_file' in row or 'source_sha256' in row:fail('Only file resolution accepts a source file')
    if action in ('changes.commit','changes.cleanup','changes.status'):
        params['plan_file']=str(Path(string(params.get('plan_file'),'plan_file')).resolve())
        name='plan_sha256' if action=='changes.status' else 'approved_plan_sha256'
        if not isinstance(params.get(name),str) or not re.fullmatch('[0-9a-f]{64}',params[name]):fail(name+' must be lowercase SHA256')
        if action!='changes.status' and params.get('execute') is not True:fail(action+' requires execute=true after explicit approval')
    if action == 'changes.prepare' or (action == 'workspace.init' and 'directory' in params):
        params['directory'] = str(Path(string(params.get('directory'), 'directory')).resolve())
    if action == 'workspace.init' and 'allow_partial' in params:
        if type(params['allow_partial']) is not bool: fail('allow_partial must be boolean')
    if action == 'workspace.refresh' and 'materialize_cf' in params:
        if type(params['materialize_cf']) is not bool or params.keys() & {'source_cache','base_cfe','source_archive','output_file'}:
            fail('materialize_cf must be boolean and requires shared native refresh')
        if params['materialize_cf'] and params.get('plan_only'):
            fail('Cannot materialize a preview')
    if action == 'workspace.refresh' and 'source_cache' in params:
        if params.keys() & {'base_cfe', 'source_archive', 'output_file'}:
            fail('source_cache cannot be combined with CFE refresh parameters')
        source = Path(string(params['source_cache'], 'source_cache')).resolve()
        if not (source / 'current.json').is_file(): fail('source_cache must be an initialized CF cache')
        params['source_cache'] = str(source)
        if 'plan_only' in params and type(params['plan_only']) is not bool: fail('plan_only must be boolean')
    elif action == 'workspace.refresh' and params.keys() & {'base_cfe', 'source_archive', 'output_file'}:
        if 'plan_only' in params: fail('plan_only is only available for CF refresh')
        source=Path(string(params.get('base_cfe'),'base_cfe')).resolve()
        if source.suffix.lower()!='.cfe' or not source.is_file(): fail('base_cfe must be an existing CFE file')
        supplied=Path(string(params.get('output_file'),'output_file'))
        output=supplied.parent.resolve()/supplied.name
        if output.suffix.lower()!='.cfe' or os.path.lexists(output) or not output.parent.is_dir():
            fail('output_file must be a new CFE file in an existing directory')
        params.update(base_cfe=str(source),output_file=str(output))
        if 'source_archive' in params:
            archive=Path(string(params['source_archive'],'source_archive')).resolve()
            if not archive.is_file(): fail('source_archive must be an existing native version archive')
            params['source_archive']=str(archive)
    elif action == 'workspace.refresh':
        if 'plan_only' in params and type(params['plan_only']) is not bool: fail('plan_only must be boolean')
    if action == 'workspace.materialize':
        if not isinstance(params.get('baseline_id'),str) or not re.fullmatch('[0-9a-f]{32}',params['baseline_id']): fail('baseline_id must be 32 lowercase hex characters')
        ids=params.get('object_ids')
        if not isinstance(ids,list) or not 1<=len(ids)<=1000: fail('object_ids must contain 1..1000 UUIDs')
        params['object_ids']=[guid(value,'object_ids') for value in ids]
        if len(set(params['object_ids']))!=len(ids): fail('Duplicate object_ids')
        if 'root_collection_plan' in params and type(params['root_collection_plan']) is not bool: fail('root_collection_plan must be boolean')
    if action == 'changes.prepare':
        if 'base_cfe' in params and params.keys() & {'object_id','expected_version','baseline_directory','form_cf'}:
            fail('base_cfe cannot be combined with object or CF baseline options')
        if 'main_cf' in params and ('base_cfe' not in params or 'resource_cf' in params):
            fail('main_cf requires base_cfe and cannot be combined with resource_cf')
        if 'object_id' in params:
            params['object_id']=guid(params['object_id'],'object_id')
            if type(params.get('expected_version')) is not int or params['expected_version']<1:fail('expected_version must be a positive integer for addressed preparation')
            if 'baseline_directory' in params:fail('Addressed preparation uses a current object snapshot, without baseline_directory')
        elif 'expected_version' in params:fail('expected_version requires object_id')
        for field in params.keys() & {'form_cf','resource_cf','base_cfe','main_cf'}:
            compiled=Path(string(params[field],field)).resolve()
            if not compiled.is_file():fail(field+' must exist')
            if Path(params['directory']) in compiled.parents:
                fail(field+' must be outside the XML working directory')
            params[field]=str(compiled)
        params['output_directory'] = str(Path(string(params.get('output_directory'), 'output_directory')).resolve())
        if 'baseline_directory' in params: params['baseline_directory'] = str(Path(string(params['baseline_directory'], 'baseline_directory')).resolve())
        for name in ('directory', 'baseline_directory'):
            if name in params and not Path(params[name]).is_dir(): fail(name + ' must exist')
        out = Path(params['output_directory'])
        for name in ('directory', 'baseline_directory'):
            if name in params:
                source = Path(params[name])
                if out == source or out in source.parents or source in out.parents: fail('output_directory must be separate from XML sources')
        if out.exists(): fail('output_directory must not exist')
    if action in COPY_ACTIONS:
        source = string(params.get('source_profile'), 'source_profile')
        if source == request['profile']:
            fail('Source and destination profiles must differ')
        if action == 'users.copy.apply':
            if params.get('execute') is not True:
                fail('users.copy.apply requires execute=true after approval')
            digest = string(params.get('approved_plan_sha256'), 'approved_plan_sha256')
            if not re.fullmatch('[0-9a-f]{64}', digest):
                fail('approved_plan_sha256 must be a lowercase SHA256')
    if action in ('users.plan', 'users.apply'):
        operation = params.get('operation')
        if operation not in ('create', 'update', 'delete', 'restore'): fail('Unknown user operation')
        if operation == 'create':
            string(params.get('name'), 'name')
            if 'user_id' in params: fail('create does not accept user_id')
        else: params['user_id'] = guid(params.get('user_id'), 'user_id')
        if 'name' in params: string(params['name'], 'name')
        if operation in ('delete', 'restore') and set(params) & {'name', 'role', 'password_env'}: fail('delete/restore only accept user_id and expected')
        if operation == 'create': params.setdefault('role', 'read_only')
        if 'role' in params and string(params['role'],'role') not in ROLES: fail('Unknown user role')
        if operation == 'create' or 'password_env' in params: string(params.get('password_env'), 'password_env')
        if operation == 'update' and not set(params) & {'name', 'role', 'password_env'}: fail('Empty user update')
        if action == 'users.apply':
            if params.get('execute') is not True: fail('users.apply requires execute=true after approval')
            if operation != 'create':
                expected = params.get('expected')
                keys(expected, {'id', 'name', 'role', 'rights', 'deleted'}, 'expected')
                if set(expected) != {'id', 'name', 'role', 'rights', 'deleted'}: fail('expected must contain id, name, role, rights, deleted')
                if guid(expected['id'], 'expected.id') != params['user_id']: fail('expected.id disagrees with user_id')
                string(expected['name'], 'expected.name', True)
                if string(expected['role'],'expected.role') not in (*ROLES,'unknown') or type(expected['deleted']) is not bool: fail('Invalid expected user state')
                rights=string(expected['rights'],'expected.rights')
                if not rights.isascii() or not rights.isdecimal() or int(rights)>2**32-1: fail('Invalid expected rights')
            if 'password_env' in params and params['password_env'] not in os.environ: fail('New password environment variable is not set', 'configuration_error')
    return request


def python_repository_action(action):
    return action in (*USER_ACTIONS, *COPY_ACTIONS, *agent_queries.QUERY_ACTIONS, *agent_labels.ACTIONS, 'connect', 'objects.search', 'objects.describe', 'objects.check', 'objects.read',
                      'objects.sources', 'modules.read', 'partial.sources', 'workspace.init', 'workspace.refresh', *PREPARATION_ACTIONS,
                      'commit.inspect', 'commit.execute', 'commit.cleanup')


def configuration(path, profile, action, params, *, document=None):
    local_only=action in ('workspace.materialize','workspace.conflicts','workspace.resolve')
    path = Path(path).resolve()
    try: config = load_json(path.read_bytes()) if document is None else document
    except OSError: fail('Cannot read config file', 'configuration_error')
    keys(config, {'schema', 'repositories', 'runtime', 'environments'}, 'config')
    if type(config.get('schema')) is not int or config['schema'] != 1 or not isinstance(config.get('repositories'), dict): fail('Invalid config', 'configuration_error')
    if action in ('workspace.sync', 'workspace.status', 'workspace.instructions', *TASK_ACTIONS):
        import agent_environment
        try:
            return agent_environment.settings(config, path, profile)
        except ValueError as exc:
            fail(str(exc), 'configuration_error')
    selected = config['repositories'].get(profile)
    keys(selected, {'url', 'platform', 'username', 'password_env', 'repository', 'cache_directory', 'shared_native_directory', 'limits', 'operation_timeout_seconds', 'compiler_timeout_seconds', 'rlm', 'sync_environment', 'auto_remove_previous_cf', 'xml_compact_interval'}, 'repository')
    interval = selected.get('xml_compact_interval', 0)
    if type(interval) is not int or interval < 0:
        fail('xml_compact_interval must be a non-negative integer', 'configuration_error')
    if type(selected.get('auto_remove_previous_cf', False)) is not bool:
        fail('auto_remove_previous_cf must be boolean', 'configuration_error')
    for name,default in [('operation_timeout_seconds',600),('compiler_timeout_seconds',240)]:
        timeout=selected.get(name,default)
        if type(timeout) is not int or not 1<=timeout<=86400:fail(name+' must be an integer from 1 to 86400','configuration_error')
    sys.path.insert(0,str(SERIALIZATION))
    import resource_limits
    try: policy = {**resource_limits.overrides(), **resource_limits.validate(selected.get('limits', {}))}
    except (ValueError, OSError): fail('Invalid resource limits', 'configuration_error')
    from urllib.parse import urlsplit
    url = string(selected.get('url'), 'url')
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ('http', 'https', 'tcp') and parts.hostname and not parts.username and not parts.password and not parts.query and not parts.fragment
        parts.port
    except ValueError: valid = False
    if not valid: fail('Repository URL must be HTTP(S)/TCP without credentials, query or fragment', 'configuration_error')
    platform = string(selected.get('platform'), 'platform')
    if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', platform): fail('platform must contain four numeric components')
    string(selected.get('username'), 'username')
    env_name = string(selected.get('password_env'), 'password_env')
    if not local_only and env_name not in os.environ: fail('Repository password environment variable is not set', 'configuration_error')
    runtime = config.get('runtime', {})
    keys(runtime, {'oscript', 'ibcmd', 'module_path','state_directory', 'designer'}, 'runtime')
    def resolve(value):
        p = Path(value)
        return str((path.parent / p).resolve()) if not p.is_absolute() else str(p.resolve())
    result = dict(selected, python=sys.executable, limits=policy)
    result['state_directory']=resolve(runtime.get('state_directory',str(path.parent/'.crs-operations')))
    if 'repository' in result: string(result['repository'], 'repository')
    if python_repository_action(action) or action in ('changes.plan', 'changes.status', 'changes.commit', 'changes.cleanup'):
        from repository_connection import repository_alias
        try:
            result['repository'] = repository_alias(url, result.get('repository'))
        except ValueError as error:
            fail(str(error), 'configuration_error')
    if 'cache_directory' in result: result['cache_directory'] = resolve(string(result['cache_directory'], 'cache_directory'))
    if 'shared_native_directory' in result:
        result['shared_native_directory'] = resolve(string(result['shared_native_directory'], 'shared_native_directory'))
    if 'rlm' in selected and action == 'workspace.init':
        settings = selected['rlm']
        keys(settings, {'directory', 'executable', 'index_directory', 'timeout_seconds', 'compact'}, 'rlm')
        timeout = settings.get('timeout_seconds', 7200)
        compact = settings.get('compact', False)
        if type(timeout) is not int or not 1 <= timeout <= 86400 or type(compact) is not bool:
            fail('Invalid RLM timeout or compact option', 'configuration_error')
        paths = {}
        for key in ('directory', 'executable', 'index_directory'):
            value = Path(string(settings.get(key), 'rlm.' + key))
            paths[key] = str(Path(os.path.abspath(path.parent / value)))
        result['rlm'] = dict(paths, timeout_seconds=timeout, compact=compact)
    if action == 'workspace.init' and 'sync_environment' in selected:
        import agent_environment
        import environment_sources
        try:
            environment = agent_environment.settings(config, path, string(selected['sync_environment'], 'sync_environment'))
            primary = config['repositories'][environment['components']['src/cf']]
            if (any(primary.get(k) != selected.get(k) for k in ('url', 'platform', 'cache_directory', 'shared_native_directory', 'rlm'))
                    or primary.get('auto_remove_previous_cf', False) != selected.get('auto_remove_previous_cf', False)
                    or primary.get('xml_compact_interval', 0) != interval):
                raise ValueError('Environment must share the same primary source, cache and RLM')
            if environment.get('source_directory'):
                environment_sources.validate(environment, result)
            result['environment_sync'] = environment
        except (ValueError, KeyError) as exc:
            fail(str(exc), 'configuration_error')
    if runtime.get('ibcmd'): result['ibcmd'] = resolve(string(runtime['ibcmd'], 'ibcmd'))
    if runtime.get('designer'): result['designer'] = resolve(string(runtime['designer'], 'designer'))
    if action in COPY_ACTIONS:
        source = configuration(path, params['source_profile'], 'users.list', {})
        if source['url'].rstrip('/').casefold() == url.rstrip('/').casefold():
            fail('Source and destination must be different repositories', 'configuration_error')
        result['copy_source'] = source
    needs_compiler = (action in PREPARATION_ACTIONS or
                      action in ('objects.read', agent_queries.OBJECT_COMPARISON) and params['format'] == 'xml' or
                      action == agent_queries.VERSION_COMPARISON and params.get('content') == 'xml')
    if needs_compiler:
        import ibcmd_runtime

        try:
            ibcmd_runtime.require(result.get('ibcmd', ''))
        except ValueError as error:
            fail(str(error), 'configuration_error')
    if ((action in ('workspace.init', 'workspace.materialize','workspace.conflicts','workspace.resolve', 'changes.prepare')
         or (action == 'workspace.refresh' and 'base_cfe' not in params))
            and not (action=='changes.prepare' and params.keys() & {'object_id','base_cfe'})
            and 'cache_directory' not in result): fail('cache_directory is required', 'configuration_error')
    return result


def load_module_source(request, config):
    if request['action'] != 'modules.prepare':return
    sys.path.insert(0,str(SERIALIZATION))
    import resource_limits
    source=Path(request['params']['source_file'])
    budget=config.get('limits',{}).get('module_bytes',resource_limits.DEFAULTS['module_bytes'])
    if source.stat().st_size > budget:fail('source_file exceeds module_bytes')
    with source.open('rb') as stream:raw=stream.read(budget+1)
    if len(raw)>budget:fail('source_file exceeds module_bytes')
    try: value=raw.decode('utf-8-sig')
    except UnicodeError:fail('source_file must be UTF-8 BSL')
    if '\0' in value:fail('source_file contains NUL')
    request['params']['module_text']=value


def python_repository_backend(request, config):
    from http.client import HTTPException
    from socket import timeout as SocketTimeout
    from xml.etree.ElementTree import ParseError
    from repository_connection import AuthenticationError, RepositorySession
    from repository_history import HistoryStateError
    from repository_objects import RepositoryObjects, SnapshotBatchTooLarge

    action, params = request['action'], request['params']
    def open_session(settings):
        session = RepositorySession(settings['url'], settings.get('repository'), settings['platform'], settings['username'],
                                    os.environ[settings['password_env']], settings.get('operation_timeout_seconds', 600))
        session.authenticate()
        return session

    try:
        if action == 'commit.inspect':
            import commit_inspection
            from commit_artifacts import CommitError

            with tempfile.TemporaryDirectory(prefix='crs-read-') as folder:
                try:
                    return commit_inspection.inspect(
                        lambda: RepositoryObjects(open_session(config), folder), params, config, folder)
                except CommitError as error:
                    fail(str(error), error.code)
        session = open_session(config)
        if action in USER_ACTIONS:
            import agent_users
            return agent_users.run(session, action, params)
        if action in COPY_ACTIONS:
            import agent_users_copy
            return agent_users_copy.run(action, request['profile'], params, config, session, open_session)
        if action == 'connect':
            return dict(connected=True, repository_version=session.version(), platform=config['platform'])
        with tempfile.TemporaryDirectory(prefix='crs-read-') as folder:
            if action == 'workspace.sync':
                if 'target' in params:
                    import environment_export
                    try:
                        return environment_export.export_component(RepositoryObjects(session, folder),
                            params['target'], config, params['folder'])
                    except (ValueError, OSError) as exc:
                        fail(str(exc), 'workspace_export_failed')
                import agent_sync
                return agent_sync.read_head(session, folder, params.get('prior'))
            if action in agent_labels.ACTIONS:
                return agent_labels.run(session, folder, action, request['profile'], params, fail=fail)
            if action in agent_queries.QUERY_ACTIONS:
                return agent_queries.run(session, folder, action, params, profile=request['profile'],
                                         executable=config.get('ibcmd'), cache_directory=config.get('cache_directory'))
            objects = RepositoryObjects(session, folder)
            if action=='changes.prepare' and 'base_cfe' not in params:
                import agent_indexed
                try:
                    return agent_indexed.prepare(objects,params,config)
                except agent_indexed.NotApplicable:
                    return None
                except ValueError as error:
                    fail(str(error),'preparation_conflict')
            if action == 'objects.search':
                return objects.search()
            if action in ('objects.describe', 'objects.check'):
                return objects.describe(params['object_id'], include_repository_id=action == 'objects.check')
            if action == 'partial.sources':
                return objects.sources(params)
            if action == 'commit.execute':
                import commit_execution
                return commit_execution.execute(objects, params, config)
            if action == 'commit.cleanup':
                import commit_execution
                return commit_execution.cleanup(objects, params, config)
            if action in ('objects.read', 'objects.sources'):
                if params['format'] == 'native':
                    return objects.read(params['object_id'])
                from repository_xml_view import RepositoryXMLView
                view = RepositoryXMLView(objects, params, sources_only=action == 'objects.sources')
                return view.sources() if action == 'objects.sources' else view.read(config['ibcmd'])
            if action == 'workspace.init':
                import repository_baseline

                try:
                    return repository_baseline.initialize_workspace(objects, params, config)
                except repository_baseline.WorkspaceBindingError as error:
                    fail(str(error), 'workspace_conflict')
                except repository_baseline.WorkspaceCompilerError as error:
                    fail(str(error), 'configuration_error')
            if action == 'workspace.refresh':
                if 'shared_native_directory' in config and 'base_cfe' not in params:
                    import shared_native
                    if 'source_cache' in params:
                        fail('source_cache cannot be combined with shared native refresh')
                    return shared_native.refresh(objects, config['cache_directory'], config['shared_native_directory'],
                                                 plan_only=params.get('plan_only', False),
                                                 materialize=params.get('materialize_cf', False))
                if 'materialize_cf' in params:
                    fail('materialize_cf requires shared_native_directory')
                if 'base_cfe' not in params and 'source_cache' not in params:
                    import repository_cache

                    return repository_cache.refresh_delta(
                        objects, config['cache_directory'], plan_only=params.get('plan_only', False))
                if 'source_cache' in params:
                    import repository_cache

                    return repository_cache.refresh_from_cache(
                        objects, config['cache_directory'], params['source_cache'],
                        plan_only=params.get('plan_only', False))
                import extension_refresh

                return extension_refresh.refresh(objects, params['base_cfe'], params['output_file'],
                                                 source_archive=params.get('source_archive'))
            import agent_preparation
            if action == 'modules.read':
                return agent_preparation.read_module(objects, params)
            if action == MODULE_RESTORE:
                return agent_preparation.restore_module(objects, params, config)
            if action in (OBJECT_RESTORE, OBJECTS_RESTORE, OBJECTS_RECREATE):
                try:
                    if action == OBJECTS_RECREATE:
                        import agent_history_recreate
                        return agent_history_recreate.prepare(objects, params, config)
                    return agent_preparation.restore_object(objects, params, config)
                except agent_preparation.HistoricalRestoreError as error:
                    fail(str(error), 'restore_conflict')
            if action == 'modules.prepare':
                return agent_preparation.prepare_module(objects, params, config)
            if action == 'changes.prepare' and 'base_cfe' in params:
                try:
                    return agent_preparation.prepare_extension(objects,params,config)
                except ValueError as error:
                    fail(str(error),'preparation_conflict')
            return agent_preparation.prepare_complete(objects, params, config)
    except CLIError:
        raise
    except AuthenticationError:
        fail('Repository authentication failed', 'authentication_failed')
    except UserOperationError as error:
        fail(str(error), error.code)
    except SnapshotBatchTooLarge as error:
        fail(str(error), 'snapshot_batch_too_large')
    except (agent_queries.PreviewError, HistoryStateError) as error:
        fail(str(error), error.code)
    except (TimeoutError, SocketTimeout):
        fail('Repository operation timed out', 'timeout')
    except (ValueError, OSError, HTTPException, ParseError) as error:
        if action == 'connect':
            fail('Repository connection failed. Check the address and server version.', 'backend_error')
        if (isinstance(error, OSError) and error.errno == errno.ENOSPC
                or 'Insufficient disk space for ' in str(error)):
            fail('Insufficient disk space for the repository operation', 'insufficient_disk_space')
        if action == MODULE_RESTORE:
            fail('Historical module preparation failed. Check that the selected object and module exist in both versions.',
                 'backend_error')
        if action == 'modules.read':
            fail('Module read failed. Check the object, module path, current version and destination file.', 'backend_error')
        if action == 'workspace.refresh':
            if isinstance(error, ValueError):
                fail(str(error), 'workspace_conflict')
            fail('Native baseline refresh failed. Check the repository and local files.', 'backend_error')
        if action == 'workspace.init':
            from partial_delta import UnsupportedDelta
            from partial_refresh import WorkspaceConflict
            if isinstance(error, WorkspaceConflict):
                fail(str(error), 'workspace_conflict')
            if isinstance(error, UnsupportedDelta):
                fail(str(error) + '. Initialize a separate workspace for a fresh export.', 'workspace_delta_unsupported')
        if action in ('workspace.init', *PREPARATION_ACTIONS):
            fail('Local preparation failed. Check the baseline, source version and compiler coverage.', 'backend_error')
        if action in (*USER_ACTIONS, *COPY_ACTIONS):
            fail('Repository user operation failed. Check the connection and permissions.', 'backend_error')
        if action in ('locks.list', agent_queries.RELEASE_PREVIEW):
            fail('Repository lock read failed. Check the connection and permissions.', 'backend_error')
        if action == 'sessions.list':
            fail('Repository session read failed. Check the connection and permissions.', 'backend_error')
        if action == 'history.export_cf':
            fail('Historical CF export failed. Check the version, platform and destination file.', 'backend_error')
        if action in agent_queries.QUERY_ACTIONS or action in agent_labels.ACTIONS:
            fail('Repository history read failed. Check the versions, connection and permissions.', 'backend_error')
        fail('Repository object read failed. Check the object ID and refresh the repository state.', 'backend_error')


def update_environment(config, params, **kwargs):
    import agent_sync

    def resolve(profile, action):
        return configuration(config['config_path'], profile, action, {}, document=config['document'])

    return agent_sync.run(config, params, resolve, python_repository_backend, CLIError, **kwargs)


def backend(request, config):
    """Dispatch checked operations to their Python implementation."""
    if request['action'] in (*TASK_ACTIONS, 'workspace.status'):
        import agent_worktree
        import subprocess
        try:
            if request['action'] == 'workspace.status':
                import agent_workspace_status
                return agent_workspace_status.status(config, request['params'],
                    lambda: update_environment(config, dict(dry_run=True)))
            if request['action'] == 'workspace.create':
                return agent_worktree.create(config, request['params'])
            if request['action'] == 'workspace.edit':
                return agent_worktree.edit(config, request['params'])
            if request['action'] == 'workspace.close':
                return agent_worktree.close(config, request['params'])
            def sync(**params):
                return backend(dict(request, action='workspace.sync', params=params), config)
            if request['action'] == 'workspace.update':
                return agent_worktree.update(config, request['params'], sync)
            import agent_task_changes
            if request['action'] == 'workspace.diff':
                return agent_task_changes.compare(config, request['params'], sync)

            def prepare(profile, action, params):
                child = validate(dict(schema=1, profile=profile, action=action, params=params))
                settings = configuration(config['config_path'], profile, action, child['params'],
                                         document=config['document'])
                return run_configured(child, settings)
            return agent_task_changes.prepare(config, request['params'], sync, prepare)
        except CLIError:
            raise
        except agent_worktree.WorktreeError as exc:
            fail(str(exc), 'workspace_conflict')
        except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
            raise CLIError('workspace_conflict', 'Cannot verify the local snapshot or access the task worktree') from exc
    if request['action'] == 'workspace.sync':
        return update_environment(config, request['params'])
    if request['action'] in ('workspace.conflicts','workspace.resolve'):
        sys.path.insert(0,str(SERIALIZATION));import agent_workspace
        try:return agent_workspace.run(request['action'],request['params'],config)
        except ValueError as error:fail(str(error),'workspace_conflict')
    if request['action']=='changes.prepare' and 'base_cfe' not in request['params']:
        sys.path.insert(0,str(SERIALIZATION))
        import agent_indexed
        try:
            if agent_indexed.available(request['params'], config):
                prepared = python_repository_backend(request, config)
                if prepared is not None:
                    return prepared
        except ValueError as error:
            fail(str(error), 'preparation_conflict')
        if request['params'].get('object_id'):
            import agent_object
            import object_bootstrap

            def read_addressed(params):
                action='partial.sources' if 'snapshot_ids' in params else 'objects.sources'
                try:
                    return backend(dict(schema=1,action=action,profile=request['profile'],params=params),config)
                except CLIError as error:
                    if (len(params.get('snapshot_ids',()))>1 and not params.get('streams')
                            and error.code in ('snapshot_batch_too_large','timeout')):
                        raise object_bootstrap.SnapshotBatchLimit(str(error)) from error
                    raise

            try:return agent_object.prepare(request['params'],config,read_addressed,
                lambda oid:backend(dict(schema=1,action='objects.check',profile=request['profile'],params=dict(object_id=oid)),config))
            except ValueError as error:fail(str(error),'preparation_conflict')
        import agent_partial
        try:
            basis=agent_partial.baseline(config)
            if basis is not None:
                return agent_partial.prepare(request['params'],config,basis,
                    lambda params:backend(dict(schema=1,action='partial.sources',profile=request['profile'],params=params),config))
        except ValueError as exc:fail(str(exc),'workspace_conflict')
    if python_repository_action(request['action']):
        if str(SERIALIZATION) not in sys.path:sys.path.insert(0,str(SERIALIZATION))
        return python_repository_backend(request, config)
    if request['action']=='workspace.materialize':
        sys.path.insert(0,str(SERIALIZATION))
        import partial_baseline
        try:return partial_baseline.materialize(dict(request['params'],cache_directory=config['cache_directory']))
        except ValueError as exc:fail(str(exc),'workspace_conflict')
    fail('Unsupported backend action')


def agent_commit(request,config):
    sys.path.insert(0,str(SERIALIZATION))
    import commit_artifacts
    def runner(action,params):return backend(dict(schema=1,action=action,profile=request['profile'],params=params),config)
    try:
        if request['action']=='changes.plan':return commit_artifacts.make_plan(request['params'],config,runner)
        if request['action']=='changes.commit':return commit_artifacts.execute(request['params'],config,runner)
        if request['action']=='changes.cleanup':return commit_artifacts.cleanup(request['params'],config,runner)
        return commit_artifacts.status(request['params'],config,runner)
    except commit_artifacts.CommitError as exc:fail(str(exc),exc.code)


def enrich(request, result, config):
    if request['action'] in PREPARATION_ACTIONS and result.get('has_changes'):
        prepared=Path(request['params']['output_directory'])/'prepared.json'
        if prepared.is_file():
            import resource_limits
            result.update(prepared_directory=str(prepared.parent),prepared_file=str(prepared),prepared_sha256=resource_limits.file_digest(prepared))
    if request['action'] == 'modules.prepare':
        params = request['params']
        expected_size=len(params['module_text'].encode('utf-8'))+3
        with Path(params['source_file']).open('rb') as source:raw=source.read(expected_size+1)
        if len(raw)>expected_size:fail('Module source file changed during preparation','conflict')
        try:actual=raw.decode('utf-8-sig')
        except UnicodeError:fail('Module source file changed during preparation','conflict')
        if actual != params['module_text'] or hashlib.sha256(actual.encode('utf-8')).hexdigest() != result['plan']['after_sha256']:
            fail('Module source file changed during preparation', 'conflict')
    if request['action'] in MODULE_PREPARE_ACTIONS:
        import agent_reports
        directory=Path(request['params']['output_directory'])
        diff=agent_reports.text_diff(directory,result['plan']['diff'])
        result['plan']=dict(result['plan'],diff=diff['diff'],diff_truncated=diff['diff_truncated'])
        result.update(diff)
        agent_reports.publish_review(directory,result)
        return result
    if request['action'] == 'objects.search':
        sys.path.insert(0, str(SERIALIZATION))
        import metadata_identifiers
        labels = metadata_identifiers.class_labels()
        objects = {row['id']:row for row in result['objects']}
        def name(oid, seen=None):
            seen = set() if seen is None else seen
            if oid in seen or len(seen) >= 256 or oid not in objects: fail('Incomplete or cyclic object index', 'backend_error')
            seen.add(oid); row=objects[oid]; kind=labels.get(row['class_id'], row['class_id'])
            if row['parent_id'] == str(uuid.UUID(int=0)): return kind+'.'+row['name']
            parent=objects.get(row['parent_id'])
            if parent is None: fail('Missing object parent', 'backend_error')
            if parent['parent_id'] == str(uuid.UUID(int=0)): return kind+'.'+row['name']
            if kind.endswith('Form'): kind='Form'
            elif kind.endswith('Template'): kind='Template'
            return name(row['parent_id'], seen)+'.'+kind+'.'+row['name']
        params=request['params']; rows=[]
        for oid,row in objects.items():
            if row['deleted']: continue
            row=dict(row, kind=labels.get(row['class_id'], row['class_id']), full_name=name(oid))
            if params['query'].casefold() not in row['full_name'].casefold() and params['query'].casefold() not in row['id']: continue
            if params.get('class_id') and params['class_id']!=row['class_id']: continue
            rows.append(row)
        rows.sort(key=lambda row:(row['full_name'].casefold(),row['id']))
        offset,limit=params['offset'],params['limit']
        return dict(repository_version=result['repository_version'], total=len(rows), offset=offset,
                    objects=rows[offset:offset+limit], next_offset=offset+limit if offset+limit<len(rows) else None)
    if request['action'] == 'changes.prepare':
        if result.get('addressed'):return result
        if result.get('baseline_kind') in ('partial','extension'):return result
        sys.path.insert(0, str(SERIALIZATION))
        import configuration_export as export
        import agent_reports
        before=export.index_files(result['baseline_directory'])
        after=export.index_files(request['params']['directory'])
        if export.fingerprint(before)!=result['plan']['baseline_fingerprint'] or export.fingerprint(after)!=result['plan']['target_fingerprint']:
            fail('XML sources changed after preparation; review is invalid', 'conflict')
        directory=Path(request['params']['output_directory'])
        result.update(agent_reports.complete_diff(directory,before,after,result.get('native_file_changes',{}),
                                                  moves=result['plan'].get('renamed_paths'),
                                                  replacements=result['plan'].get('replaced_paths',())),
                      captured=False,committed=False)
        if export.fingerprint(export.index_files(before.base))!=result['plan']['baseline_fingerprint'] or \
                export.fingerprint(export.index_files(after.base))!=result['plan']['target_fingerprint']:
            fail('XML sources changed while generating the review','conflict')
        agent_reports.publish_review(directory,result)
    return result


class Parser(argparse.ArgumentParser):
    def error(self, message): fail('Invalid CLI arguments')


def workspace_instructions(config, interface):
    """Render the same workflow for CLI and MCP without disclosing profile settings."""
    from string import Template
    template = Template((ROOT/'skills/1c-repository/workspace.template.md').read_text(encoding='utf-8'))
    tools = {}
    for action in ('workspace.status', *TASK_ACTIONS):
        names = dict(cli=action, mcp='crs_' + action.replace('.', '_'))
        selected = names.values() if interface == 'both' else [names[interface]]
        tools[action.split('.')[1]] = ' / '.join('`' + name + '`' for name in selected)
    text = template.substitute(environment=config['environment'], prefix=config['task_branch_prefix'], **tools)
    return dict(interface=interface, instructions=text)


def run_configured(request, config):
    if request['action'] == 'workspace.instructions':
        return workspace_instructions(config, request['params']['interface'])
    if request['action'] in ('workspace.init', 'workspace.sync'):
        import repository_cache
        with repository_cache.verified_generations():
            return _run_configured(request, config)
    return _run_configured(request, config)


def _run_configured(request, config):
    import resource_limits
    action = request['action']
    with resource_limits.scope(config['limits']):
        if action == 'workspace.init' and 'directory' in request['params']:
            source = config.get('environment_sync', {}).get('source_directory')
            working = Path(request['params']['directory']).resolve()
            if source and (source == working or source in working.parents or working in source.parents):
                fail('Working directory must be separate from read-only environment sources')
        if action == 'workspace.init':
            environment = config.get('environment_sync')
            if environment:
                return update_environment(environment, dict(dry_run=False), main=config, init_request=request)
            if 'directory' not in request['params']:
                fail('directory is required without a configured Git environment')
        load_module_source(request, config)
        if action in PREPARATION_ACTIONS:
            Path(request['params']['output_directory']).mkdir(parents=True, exist_ok=False)
        if action in ('changes.plan','changes.commit','changes.cleanup','changes.status'):
            return agent_commit(request, config)
        result = enrich(request, backend(request, config), config)
        if action == 'workspace.init':
            import agent_sync
            return agent_sync.finish_initialization(config, result)
        return result


def main(argv=None):
    action = None
    try:
        parser = Parser(add_help=False)
        parser.add_argument('--config'); parser.add_argument('--request', default='-'); parser.add_argument('--help', action='store_true')
        args = parser.parse_args(argv)
        if args.help:
            result = dict(actions=list(ACTIONS), usage='python tools/crs.py --config CONFIG --request REQUEST.json (or - for stdin)', schema=1)
        else:
            if not args.config: fail('--config is required')
            raw = sys.stdin.buffer.read(8*1024*1024+1) if args.request=='-' else Path(args.request).read_bytes()
            request = validate(load_json(raw)); action = request['action']
            config = configuration(args.config, request['profile'], action, request['params'])
            result = run_configured(request, config)
            import agent_reports
            result = agent_reports.compact_result(action, result, request['params'], config)
        response = dict(schema=1, ok=True, action=action or 'help', result=result)
        encoded = (json.dumps(response,ensure_ascii=False,allow_nan=False)+'\n').encode('utf-8')
        if len(encoded)>MAX_RESULT_BYTES:fail('Result exceeds 32 MiB; use a workspace','output_too_large')
        sys.stdout.buffer.write(encoded);return 0
    except CLIError as error:
        response = dict(schema=1, ok=False, action=action, error=dict(code=error.code, message=str(error)))
    except Exception:
        response = dict(schema=1, ok=False, action=action, error=dict(code='local_error', message='Local operation failed; check paths, input and runtime'))
    sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False)+'\n').encode('utf-8')); return 1
