"""JSON boundary for agents; transport and compilation belong to CRS Tools."""
import argparse
from contextlib import ExitStack
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import uuid

from crs_tools.agent import config as agent_config
from crs_tools.agent.contract import ACTIONS
from crs_tools.agent.actions import (
    MODULE_PREPARE_ACTIONS, MODULE_RESTORE, OBJECT_RESTORE, OBJECTS_RESTORE,
    OBJECTS_RECREATE, PREPARATION_ACTIONS, RESTORE_ACTIONS,
)
from crs_tools.agent.config import CLIError, fail, keys, load_json, string
from crs_tools.agent.users import ROLES, USER_ACTIONS, UserOperationError
from crs_tools.agent.users_copy import COPY_ACTIONS
from crs_tools.agent import queries as agent_queries
from crs_tools.agent import labels as agent_labels

ROOT = Path(__file__).resolve().parents[3]
MAX_RESULT_BYTES = 32 * 1024 * 1024
STORAGE_ACTIONS = ('workspace.storage', 'workspace.cleanup', 'workspace.compact')
TASK_ACTIONS = ('workspace.create', 'workspace.edit', 'workspace.close', 'workspace.update', 'workspace.diff', 'workspace.prepare', 'workspace.transfer', 'workspace.export_cf')
RECOVERY_ACTIONS = {
    'workspace.conflicts': {'prepared_directory','refresh'},
    'workspace.resolve': {'prepared_directory','conflict_sha256','resolutions'},
}


def guid(value, label):
    try: result = str(uuid.UUID(string(value, label)))
    except (ValueError, AttributeError): fail(label + ' must be a UUID')
    if result == str(uuid.UUID(int=0)): fail(label + ' must not be zero')
    return result


def validate(request, *, recovery=False, workspace_extension=False):
    actions = RECOVERY_ACTIONS if recovery else ACTIONS
    keys(request, {'schema', 'action', 'profile', 'params'}, 'request')
    if type(request.get('schema')) is not int or request['schema'] != 1: fail('schema must be 1')
    action = string(request.get('action'), 'action')
    if action not in actions: fail('Unknown action')
    string(request.get('profile'), 'profile')
    params = request.setdefault('params', {})
    keys(params, actions[action], 'params')
    if action == 'auth.set_password' and params.get('execute') is not True:
        fail('auth.set_password requires execute=true and local confirmation')
    if action in ('workspace.init', 'workspace.sync') and 'commit_mode' in params:
        from crs_tools.workspace.revision_history import MODES
        if params['commit_mode'] not in MODES:
            fail('Expected commit_mode per_revision or combined')
    if action == 'workspace.instructions' and params.setdefault('interface', 'both') not in ('cli','mcp','both'):
        fail('Expected interface cli, mcp or both')
    if action == 'workspace.storage' and params.setdefault('scope','project') not in ('project','environment'):
        fail('Expected project or environment scope')
    if action in ('workspace.cleanup', 'workspace.compact'):
        if type(params.setdefault('dry_run', True)) is not bool:
            fail('dry_run must be boolean')
        if not params['dry_run'] or 'plan_sha256' in params:
            if not re.fullmatch('[0-9a-f]{64}', string(params.get('plan_sha256'), 'plan_sha256')):
                fail('Expected plan_sha256 from preview')
        if action == 'workspace.compact' and params.setdefault('database','workspace') not in ('workspace','native'):
            fail('Expected workspace or native database')
    if action == 'workspace.diagnostics':
        view = params.get('view', 'changes')
        if type(params.get('exclude_vendor_locked', False)) is not bool:
            fail('exclude_vendor_locked must be boolean')
        if view not in ('changes', 'reports', 'groups', 'scope'):
            fail('Invalid diagnostics view')
        if view != 'changes' and ('component' not in params or params.keys() & {'from_commit','from_version','to_version'}):
            fail('Scope and saved reports require one component and a single commit')
        if view == 'groups':
            if type(params.get('only_grouped', False)) is not bool:
                fail('only_grouped must be boolean')
            reports = params.get('reports')
            if (not isinstance(reports, list) or not 2 <= len(reports) <= 8
                    or not all(isinstance(k, str) and re.fullmatch('[0-9a-f]{64}', k) for k in reports)
                    or len(set(reports)) != len(reports)):
                fail('Select distinct diagnostic report IDs')
        elif params.keys() & {'reports','only_grouped'}:
            fail('Report IDs and only_grouped require the groups view')
        if 'component' in params:
            string(params['component'], 'component')
        for field in params.keys() & {'commit','from_commit'}:
            if not re.fullmatch('[0-9a-f]{40}',string(params[field],field)):
                fail('Expected full Git commit ID')
        if params.keys() & {'from_version','to_version'}:
            if ('component' not in params or params.keys() & {'commit','from_commit'}
                    or any(type(params.get(k)) is not int for k in ('from_version','to_version'))
                    or not 0 < params['from_version'] < params['to_version'] <= 2**31 - 1):
                fail('Select one component and two increasing revision numbers')
        for key, low, high in [('limit',1,1000),('offset',0,10000000)]:
            if key in params and (type(params[key]) is not int or not low <= params[key] <= high):
                fail('Invalid ' + key)
    if action == 'workspace.status':
        for key in ('check_remote', 'preview_cleanup', 'last_sync_only'):
            if type(params.get(key, False)) is not bool:
                fail(key + ' must be boolean')
        if params.get('last_sync_only') and ('task' in params or params.get('check_remote') or params.get('preview_cleanup')):
            fail('last_sync_only cannot be combined with other inspections')
        params.setdefault('check_remote', False)
    if action in TASK_ACTIONS or (action == 'workspace.status' and 'task' in params):
        from crs_tools.workspace.tasks import worktree as agent_worktree
        try:
            if action in ('workspace.create', 'workspace.edit'):
                agent_worktree.validate(params)
            else:
                agent_worktree.task_name(params.get('task'))
                if action == 'workspace.transfer':
                    from crs_tools.workspace.tasks import transfer as agent_transfer
                    agent_transfer.validate(params)
                if action in ('workspace.update', 'workspace.diff') and type(params.setdefault('sync', True)) is not bool:
                    fail('sync must be boolean')
        except ValueError as exc:
            fail(str(exc))
    if action in ('workspace.sync', *TASK_ACTIONS):
        if action in ('workspace.prepare', 'workspace.export_cf'):
            if not re.fullmatch('[0-9a-f]{64}', string(params.get('expected_diff_sha256'), 'expected_diff_sha256')):
                fail('Expected diff_sha256 from workspace.diff')
            if 'component' in params:
                string(params['component'], 'component')
            for field in params.keys() & {'base_cfe', 'main_cf'}:
                string(params[field], field)
            out = Path(string(params.get('output_directory'), 'output_directory')).resolve()
            if out.exists(): fail('output_directory must not exist')
            params['output_directory'] = str(out)
        if action in ('workspace.sync', 'workspace.update', 'workspace.close', 'workspace.transfer') and type(params.setdefault('dry_run', True)) is not bool:
            fail('dry_run must be boolean')
        for key in ('expected_commit', 'expected_task_commit'):
            if key in params and not re.fullmatch('[0-9a-f]{40}', string(params[key], key)):
                fail(key + ' must be a Git commit ID')
    if action in agent_queries.QUERY_ACTIONS:
        agent_queries.validate(action, params, allowed=actions[action], fail=fail, string=string, guid=guid)
    if action in agent_labels.ACTIONS:
        agent_labels.validate(action, params, fail=fail, string=string)
    if action == 'objects.search':
        params.setdefault('query', ''); string(params['query'], 'query', True)
        for name, default, low, high in [('offset', 0, 0, 10000000), ('limit', 100, 1, 1000)]:
            value = params.setdefault(name, default)
            if type(value) is not int or not low <= value <= high: fail(name + ' is out of range')
        if 'kind' in params:
            from crs_tools.metadata import metadata_identifiers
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
    if action in RECOVERY_ACTIONS:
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
            from crs_tools.storage.frozen_inputs import relative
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
    if action == 'changes.prepare':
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
    if action == 'changes.prepare':
        extension = workspace_extension or 'base_cfe' in params
        if extension and params.keys() & {'object_id','expected_version','baseline_directory','form_cf'}:
            fail('base_cfe cannot be combined with object or CF baseline options')
        if 'main_cf' in params and (not extension or 'resource_cf' in params):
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
        if not extension and not params.keys() & {'object_id', 'baseline_directory'}:
            fail('Full XML preparation requires an original baseline_directory with ConfigDumpInfo.xml')
        if 'baseline_directory' in params:
            original, edited = Path(params['baseline_directory']), Path(params['directory'])
            if original == edited or original in edited.parents or edited in original.parents:
                fail('Original and edited XML directories must be separate')
            if not (original/'ConfigDumpInfo.xml').is_file():
                fail('Original XML export needs ConfigDumpInfo.xml')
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
        changes = set(params) & {'name', 'role', 'password_env', 'password_prompt'}
        if operation in ('delete', 'restore') and changes: fail('delete/restore only accept user_id and expected')
        if operation == 'create':
            params.setdefault('role', 'read_only')
            if 'password_env' not in params:
                params.setdefault('password_prompt', True)
        if 'role' in params and string(params['role'],'role') not in ROLES: fail('Unknown user role')
        if 'password_env' in params: string(params['password_env'], 'password_env')
        if 'password_prompt' in params and (params['password_prompt'] is not True or 'password_env' in params):
            fail('Use password_prompt=true or password_env for a new password')
        if operation == 'update' and not changes: fail('Empty user update')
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


def require_git():
    if not shutil.which('git'):
        fail('Git is required for development workspaces', 'configuration_error')


def configuration(path, profile, action, params, *, document=None):
    local_only = action in RECOVERY_ACTIONS
    if action in ('workspace.init', 'workspace.sync', 'workspace.diagnostics', 'workspace.status', 'workspace.instructions', *STORAGE_ACTIONS, *TASK_ACTIONS):
        require_git()
    path = Path(path).resolve()
    config = agent_config.document(path, document)
    if action in ('workspace.sync', 'workspace.diagnostics', 'workspace.status', 'workspace.instructions', *STORAGE_ACTIONS, *TASK_ACTIONS):
        from crs_tools.workspace import environment as agent_environment
        try:
            settings = agent_environment.settings(config, path, profile)
            return settings
        except ValueError as exc:
            fail(str(exc), 'configuration_error')
    with_alias = python_repository_action(action) or action in ('changes.plan','changes.status','changes.commit','changes.cleanup')
    if action == 'auth.set_password':
        from crs_tools.agent import auth
        return auth.password_target(config, path, profile)
    result = agent_config.repository(config, path, profile, with_alias=with_alias, require_password=not local_only)
    if action == 'workspace.init':
        agent_config.bind_workspace(config, path, profile, result)
    if action in COPY_ACTIONS:
        source = configuration(path, params['source_profile'], 'users.list', {})
        if source['url'].rstrip('/').casefold() == result['url'].rstrip('/').casefold():
            fail('Source and destination must be different repositories', 'configuration_error')
        result['copy_source'] = source
    needs_compiler = (action in PREPARATION_ACTIONS or
                      action in ('objects.read', agent_queries.OBJECT_COMPARISON) and params['format'] == 'xml' or
                      action == agent_queries.VERSION_COMPARISON and params.get('content') == 'xml')
    if needs_compiler:
        from crs_tools.compiler import ibcmd_runtime

        try:
            ibcmd_runtime.require(result.get('ibcmd', ''))
        except ValueError as error:
            fail(str(error), 'configuration_error')
    if ((action == 'workspace.init' or local_only
         or (action == 'workspace.refresh' and 'base_cfe' not in params))
            and 'cache_directory' not in result): fail('cache_directory is required', 'configuration_error')
    return result


def load_module_source(request, config):
    if request['action'] != 'modules.prepare':return
    from crs_tools.runtime import resource_limits
    source=Path(request['params']['source_file'])
    budget=config.get('limits',{}).get('module_bytes',resource_limits.DEFAULTS['module_bytes'])
    if source.stat().st_size > budget:fail('source_file exceeds module_bytes')
    with source.open('rb') as stream:raw=stream.read(budget+1)
    if len(raw)>budget:fail('source_file exceeds module_bytes')
    try: value=raw.decode('utf-8-sig')
    except UnicodeError:fail('source_file must be UTF-8 BSL')
    if '\0' in value:fail('source_file contains NUL')
    request['params']['module_text']=value


def python_repository_backend(request, config, *, source_scope=None):
    from http.client import HTTPException
    from socket import timeout as SocketTimeout
    from xml.etree.ElementTree import ParseError
    from crs_tools.repository.repository_connection import AuthenticationError, RepositorySession
    from crs_tools.changes.native_history import HistoryStateError
    from crs_tools.repository.repository_objects import RepositoryObjects, SnapshotBatchTooLarge

    action, params = request['action'], request['params']
    from crs_tools.agent.auth import open_session as authenticate

    def open_session(settings):
        return authenticate(settings, RepositorySession)

    try:
        if action == 'commit.inspect':
            from crs_tools.changes import commit_inspection
            from crs_tools.changes.commit_artifacts import CommitError

            with tempfile.TemporaryDirectory(prefix='crs-read-') as folder:
                try:
                    return commit_inspection.inspect(
                        lambda: RepositoryObjects(open_session(config), folder), params, config, folder)
                except CommitError as error:
                    fail(str(error), error.code)
        session = open_session(config)
        if action in USER_ACTIONS:
            from crs_tools.agent import users as agent_users
            return agent_users.run(session, action, params)
        if action in COPY_ACTIONS:
            from crs_tools.agent import users_copy as agent_users_copy
            return agent_users_copy.run(action, request['profile'], params, config, session, open_session)
        if action == 'connect':
            return dict(connected=True, repository_version=session.version(), platform=config['platform'])
        with tempfile.TemporaryDirectory(prefix='crs-read-') as folder:
            if action == 'transfer.read':
                from crs_tools.workspace.tasks import transfer as agent_transfer
                return agent_transfer.collect(session, folder, params['selection'], params['target'], config)
            if action == 'workspace.sync':
                if 'target' in params:
                    from crs_tools.workspace import environment_export, repository_baseline
                    try:
                        return environment_export.export_component(RepositoryObjects(session, folder),
                            params['target'], config, params['folder'])
                    except repository_baseline.WorkspaceCompilerError as exc:
                        fail(str(exc), 'configuration_error')
                    except (ValueError, OSError) as exc:
                        fail(str(exc), 'workspace_export_failed')
                from crs_tools.workspace import sync as agent_sync
                return agent_sync.read_head(session, folder, params.get('prior'),
                                            include_revisions=params.get('include_revisions', False),
                                            include_authors=params.get('include_authors', True))
            if action in agent_labels.ACTIONS:
                return agent_labels.run(session, folder, action, request['profile'], params, fail=fail)
            if action in agent_queries.QUERY_ACTIONS:
                return agent_queries.run(session, folder, action, params, profile=request['profile'],
                                         executable=config.get('ibcmd'), cache_directory=config.get('cache_directory'))
            objects = RepositoryObjects(session, folder)
            if action=='changes.prepare' and 'object_id' in params:
                from crs_tools.agent import indexed as agent_indexed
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
                if source_scope is not None:
                    return source_scope(objects, params)
                return objects.sources(params)
            if action == 'commit.execute':
                from crs_tools.agent import commit_execution
                return commit_execution.execute(objects, params, config)
            if action == 'commit.cleanup':
                from crs_tools.agent import commit_execution
                return commit_execution.cleanup(objects, params, config)
            if action in ('objects.read', 'objects.sources'):
                if params['format'] == 'native':
                    from crs_tools.changes.object_changes import read_object
                    return read_object(objects, params['object_id'])
                from crs_tools.build.repository_xml_view import RepositoryXMLView
                view = RepositoryXMLView(objects, params, sources_only=action == 'objects.sources')
                return view.sources() if action == 'objects.sources' else view.read(config['ibcmd'])
            if action == 'workspace.init':
                from crs_tools.workspace import repository_baseline

                try:
                    return repository_baseline.initialize_workspace(objects, params, config)
                except repository_baseline.WorkspaceBindingError as error:
                    fail(str(error), 'workspace_conflict')
                except repository_baseline.WorkspaceCompilerError as error:
                    fail(str(error), 'configuration_error')
            if action == 'workspace.refresh':
                if 'shared_native_directory' in config and 'base_cfe' not in params:
                    from crs_tools.cache import shared_native
                    if 'source_cache' in params:
                        fail('source_cache cannot be combined with shared native refresh')
                    return shared_native.refresh(objects, config['cache_directory'], config['shared_native_directory'],
                                                 plan_only=params.get('plan_only', False),
                                                 materialize=params.get('materialize_cf', False))
                if 'materialize_cf' in params:
                    fail('materialize_cf requires shared_native_directory')
                if 'base_cfe' not in params and 'source_cache' not in params:
                    from crs_tools.cache import repository_cache

                    return repository_cache.refresh_delta(
                        objects, config['cache_directory'], plan_only=params.get('plan_only', False))
                if 'source_cache' in params:
                    from crs_tools.cache import repository_cache

                    return repository_cache.refresh_from_cache(
                        objects, config['cache_directory'], params['source_cache'],
                        plan_only=params.get('plan_only', False))
                from crs_tools.build import extension_refresh

                return extension_refresh.refresh(objects, params['base_cfe'], params['output_file'],
                                                 source_archive=params.get('source_archive'))
            from crs_tools.agent import preparation as agent_preparation
            from crs_tools.agent.history_entries import HistoricalRestoreError
            if action == 'modules.read':
                return agent_preparation.read_module(objects, params)
            if action == MODULE_RESTORE:
                return agent_preparation.restore_module(objects, params, config)
            if action in (OBJECT_RESTORE, OBJECTS_RESTORE, OBJECTS_RECREATE):
                try:
                    if action == OBJECTS_RECREATE:
                        from crs_tools.agent import history_recreate as agent_history_recreate
                        return agent_history_recreate.prepare(objects, params, config)
                    return agent_preparation.restore_object(objects, params, config)
                except HistoricalRestoreError as error:
                    fail(str(error), 'restore_conflict')
            if action == 'modules.prepare':
                return agent_preparation.prepare_module(objects, params, config)
            if action == 'changes.prepare' and ('base_cfe' in params or 'workspace_extension' in config):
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
            from crs_tools.compiler.platform_export import PlatformExportError
            if isinstance(error, PlatformExportError):
                fail(str(error), 'platform_export_failed')
            from crs_tools.workspace.partial_delta import UnsupportedDelta
            from crs_tools.changes.partial_refresh import WorkspaceConflict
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
    from crs_tools.runtime.operation_lock import Busy
    from crs_tools.workspace import sync as agent_sync, sync_report

    def resolve(profile, action):
        return configuration(config['config_path'], profile, action, {}, document=config['document'])

    from crs_tools.compiler import platform_export

    def dispatch(request, settings):
        with platform_export.component_scope(settings):
            return python_repository_backend(request, settings)

    try:
        return sync_report.track(agent_sync.run, config, params, resolve, dispatch, CLIError, **kwargs)
    except Busy as exc:
        error = CLIError('workspace_conflict', 'Workspace is busy')
        error.diagnostic = exc.diagnostic
        raise error from exc


def _task_backend(request, config):
    from crs_tools.workspace.tasks import worktree as agent_worktree
    if request['action'] == 'workspace.status':
        from crs_tools.workspace import workspace_status as agent_workspace_status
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
    if request['action'] == 'workspace.transfer':
        from crs_tools.workspace.tasks import transfer as agent_transfer
        from crs_tools.runtime import resource_limits
        from crs_tools.compiler import platform_export
        def fetch(profile, target):
            settings = configuration(config['config_path'], profile, 'history.versions', {}, document=config['document'])
            with resource_limits.scope(settings['limits']), platform_export.component_scope(settings):
                return python_repository_backend(dict(action='transfer.read', profile=profile,
                    params=dict(selection=request['params'], target=target)), settings)
        return agent_transfer.run(config, request['params'], sync, fetch)
    if request['action'] == 'workspace.update':
        return agent_worktree.update(config, request['params'], sync)
    from crs_tools.workspace.tasks import task_changes as agent_task_changes
    if request['action'] == 'workspace.diff':
        return agent_task_changes.compare(config, request['params'], sync)

    def prepare(profile, action, params, *, workspace_extension=None, workspace_removals=None, workspace_modules=None, workspace_export=None):
        child = validate(dict(schema=1, profile=profile, action=action, params=params),
                         workspace_extension=workspace_extension is not None)
        settings = configuration(config['config_path'], profile, action, child['params'],
                                 document=config['document'])
        if workspace_extension is not None:
            from crs_tools.cache.shared_extension import settings as extension_settings
            extension_settings(config, profile, settings)
            settings['workspace_extension'] = workspace_extension
            if workspace_export is not None:
                settings['workspace_export'] = workspace_export
        if workspace_removals or workspace_modules:
            settings['workspace_removals'] = True
        if workspace_modules:
            settings['workspace_modules'] = workspace_modules
        return run_configured(child, settings)
    if request['action'] == 'workspace.export_cf':
        from crs_tools.workspace import workspace_export as agent_workspace_export
        return agent_workspace_export.run(config, request['params'], sync, prepare)
    return agent_task_changes.prepare(config, request['params'], sync, prepare)


def backend(request, config):
    """Dispatch checked operations to their Python implementation."""
    if request['action'] == 'workspace.diagnostics':
        from crs_tools.workspace import diagnostic_history
        return diagnostic_history.run(config, request['params'])
    if request['action'] in STORAGE_ACTIONS:
        from crs_tools.workspace.maintenance import storage as agent_storage
        try:
            return agent_storage.run(config, request['action'], request['params'])
        except agent_storage.StorageError as exc:
            fail(str(exc), 'workspace_conflict')
        except agent_storage.LOCAL_ERRORS as exc:
            raise CLIError('workspace_conflict', 'Cannot inspect local workspace storage safely') from exc
    if request['action'] in (*TASK_ACTIONS, 'workspace.status'):
        from crs_tools.workspace.tasks import worktree as agent_worktree
        import subprocess
        try:
            with agent_worktree.guard(config, request['action'], request['params']):
                return _task_backend(request, config)
        except CLIError:
            raise
        except agent_worktree.WorktreeError as exc:
            fail(str(exc), 'workspace_conflict')
        except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
            raise CLIError('workspace_conflict', 'Cannot verify the local snapshot or access the task worktree') from exc
    if request['action'] == 'workspace.sync':
        return update_environment(config, request['params'])
    if request['action'] in RECOVERY_ACTIONS:
        from crs_tools.agent import workspace as agent_workspace
        try:return agent_workspace.run(request['action'],request['params'],config)
        except ValueError as error:fail(str(error),'workspace_conflict')
    if request['action']=='changes.prepare' and 'object_id' in request['params']:
        from crs_tools.agent import indexed as agent_indexed
        try:
            # Sparse indexed edits cannot change membership in a stored collection.
            if not config.get('workspace_removals') and agent_indexed.available(request['params'], config):
                prepared = python_repository_backend(request, config)
                if prepared is not None:
                    return prepared
        except ValueError as error:
            fail(str(error), 'preparation_conflict')
        from crs_tools.agent import objects as agent_object
        from crs_tools.changes import object_bootstrap

        describe = revision = None

        def read_dependencies(objects, params):
            nonlocal describe, revision
            expected = params['expected_repository_version']
            if describe is None:
                folder = reads.enter_context(tempfile.TemporaryDirectory(prefix='crs-descriptions-'))
                repository = type(objects)(objects.session, folder)
                describe = reads.enter_context(repository.pinned_descriptions(expected))
                revision = expected
            if revision != expected:
                raise ValueError('Addressed dependency revision changed')
            return objects.sources(params, describe=describe)

        def read_addressed(params):
            action='partial.sources' if 'snapshot_ids' in params else 'objects.sources'
            selection=dict(schema=1,action=action,profile=request['profile'],params=params)
            try:
                if action=='partial.sources' and params.get('expected_repository_version') and not params.get('include_context',True):
                    return python_repository_backend(selection,config,source_scope=read_dependencies)
                return backend(selection,config)
            except CLIError as error:
                if len(params.get('snapshot_ids',()))>1 and (
                        error.code=='snapshot_batch_too_large' or error.code=='timeout' and not params.get('streams')):
                    raise object_bootstrap.SnapshotBatchLimit(str(error)) from error
                raise

        def check_addressed(oid):
            # Verify every dependency before the final anchor check and publication.
            nonlocal describe
            reads.close()
            describe = None
            return backend(dict(schema=1,action='objects.check',profile=request['profile'],params=dict(object_id=oid)),config)

        try:
            with ExitStack() as reads:
                if config.get('shared_native_directory') and config.get('cache_directory'):
                    from crs_tools.cache import shared_native
                    cache = shared_native.SharedCache(config['cache_directory'], config['shared_native_directory'])
                    if (cache.directory/'current.json').is_file():
                        config = dict(config, identity_cache=cache)
                return agent_object.prepare(request['params'],config,read_addressed,check_addressed)
        except ValueError as error:fail(str(error),'preparation_conflict')
    if python_repository_action(request['action']):
        return python_repository_backend(request, config)
    fail('Unsupported backend action')


def agent_commit(request,config):
    from crs_tools.changes import commit_artifacts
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
            from crs_tools.runtime import resource_limits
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
        from crs_tools.agent import reports as agent_reports
        directory=Path(request['params']['output_directory'])
        diff=agent_reports.text_diff(directory,result['plan']['diff'])
        result['plan']=dict(result['plan'],diff=diff['diff'],diff_truncated=diff['diff_truncated'])
        result.update(diff)
        agent_reports.publish_review(directory,result)
        return result
    if request['action'] == 'objects.search':
        from crs_tools.metadata import metadata_identifiers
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
        from crs_tools.exports import configuration_export as export
        from crs_tools.agent import reports as agent_reports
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
    from crs_tools.compiler import platform_export
    tool = platform_export.conversion_tool(config)
    if tool and platform_export.fallback_tool() == tool:
        return _configured_operation(request, config)
    with platform_export.fallback_scope(tool) as events:
        result = _configured_operation(request, config)
    if events and isinstance(result, dict):
        result = dict(result, platform_conversions=events)
    return result


def _configured_operation(request, config):
    if request['action'] == 'auth.set_password':
        from crs_tools.agent import auth
        return auth.set_password(config)
    if request['action'] == 'workspace.instructions':
        return workspace_instructions(config, request['params']['interface'])
    if request['action'] in ('workspace.init', 'workspace.sync'):
        from crs_tools.cache import repository_cache
        with repository_cache.verified_generations():
            return _run_configured(request, config)
    return _run_configured(request, config)


def _run_configured(request, config):
    from crs_tools.runtime import resource_limits
    action = request['action']
    with resource_limits.scope(config['limits']):
        if action == 'workspace.init':
            environment = config.get('environment_sync')
            if not environment or 'directory' in request['params']:
                fail('workspace.init requires a configured Git environment (sync_environment) without directory', 'configuration_error')
            from crs_tools.workspace import timing
            options = dict(dry_run=False)
            if 'commit_mode' in request['params']:
                options['commit_mode'] = request['params']['commit_mode']
            return timing.profile(update_environment, environment, options,
                                            main=config, init_request=request)
        load_module_source(request, config)
        if action in PREPARATION_ACTIONS:
            Path(request['params']['output_directory']).mkdir(parents=True, exist_ok=False)
        if action in ('changes.plan','changes.commit','changes.cleanup','changes.status'):
            return agent_commit(request, config)
        return enrich(request, backend(request, config), config)


def main(argv=None, *, recovery=False):
    action = None
    try:
        parser = Parser(add_help=False)
        parser.add_argument('--config'); parser.add_argument('--request', default='-'); parser.add_argument('--help', action='store_true')
        args = parser.parse_args(argv)
        if args.help:
            result = dict(actions=list(RECOVERY_ACTIONS if recovery else ACTIONS), usage='python tools/' + ('recover_workspace.py' if recovery else 'crs.py') + ' --config CONFIG --request REQUEST.json (or - for stdin)', schema=1)
        else:
            if not args.config: fail('--config is required')
            raw = sys.stdin.buffer.read(8*1024*1024+1) if args.request=='-' else Path(args.request).read_bytes()
            request = validate(load_json(raw), recovery=recovery); action = request['action']
            config = configuration(args.config, request['profile'], action, request['params'])
            from crs_tools.agent import auth as agent_auth
            with agent_auth.command():
                result = run_configured(request, config)
            from crs_tools.agent import reports as agent_reports
            result = agent_reports.compact_result(action, result, request['params'], config)
        response = dict(schema=1, ok=True, action=action or 'help', result=result)
        encoded = (json.dumps(response,ensure_ascii=False,allow_nan=False)+'\n').encode('utf-8')
        if len(encoded)>MAX_RESULT_BYTES:fail('Result exceeds 32 MiB; use a workspace','output_too_large')
        sys.stdout.buffer.write(encoded);return 0
    except CLIError as error:
        detail = dict(code=error.code, message=str(error))
        diagnostic = getattr(error, 'diagnostic', None)
    except Exception as error:
        detail = dict(code='local_error', message='Local operation failed; check paths, input and runtime')
        diagnostic = getattr(error, 'diagnostic', None)
    if diagnostic:
        detail['diagnostic'] = diagnostic
        if detail['code'] in ('backend_error', 'local_error'):
            detail['message'] = diagnostic['stage'] + ': ' + diagnostic['reason']
    response = dict(schema=1, ok=False, action=action, error=detail)
    sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False)+'\n').encode('utf-8')); return 1
