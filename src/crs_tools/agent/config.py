"""Shared JSON, profile and environment validation for the CLI and first-run tools."""
import json
import os
from pathlib import Path
import re
import sys

from crs_tools.workspace.settings import rlm_settings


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


def document(path, data=None):
    try: config = load_json(path.read_bytes()) if data is None else data
    except OSError: fail('Cannot read config file', 'configuration_error')
    keys(config, {'schema', 'repositories', 'runtime', 'environments'}, 'config')
    if type(config.get('schema')) is not int or config['schema'] != 1 or not isinstance(config.get('repositories'), dict): fail('Invalid config', 'configuration_error')
    return config


def resolve(path, value):
    return str((path.parent / value).resolve())


def _platform_tool(value):
    if value not in ('designer', 'ibcmd'):
        fail('platform_tool must be designer or ibcmd', 'configuration_error')
    return value


def runtime_paths(config, path):
    runtime = config.get('runtime', {})
    keys(runtime, {'oscript', 'ibcmd', 'module_path','state_directory', 'designer', 'cf_exporter', 'ibcmd_fallback', 'platform_tool'}, 'runtime')
    result = dict(state_directory=resolve(path,string(runtime.get('state_directory','.crs-operations'),'state_directory')))
    for name in ('ibcmd','designer','cf_exporter','ibcmd_fallback'):
        if runtime.get(name):
            result[name] = resolve(path,string(runtime[name],name))
    if 'platform_tool' in runtime:
        result['platform_tool'] = _platform_tool(runtime['platform_tool'])
    return result


def platform_settings(config, path, profile):
    """Resolve the platform independently of the ibcmd-rs executable."""
    runtime = runtime_paths(config, path)
    selected = config['repositories'][profile]
    if 'platform_tool' in selected:
        runtime['platform_tool'] = _platform_tool(selected['platform_tool'])
    choice = runtime.get('platform_tool')
    if choice:
        key, name = ('designer', '1cv8') if choice == 'designer' else ('ibcmd_fallback', 'ibcmd')
        tool = runtime.get(key) or runtime.get('cf_exporter')
        if not tool or Path(tool).name.lower() not in (name, name+'.exe'):
            fail(f'platform_tool={choice} requires runtime.{key} pointing to {name}', 'configuration_error')
        runtime.update(platform_executable=tool, cf_exporter=tool)
    return runtime


def repository(config, path, profile, *, with_alias=True, require_password=True):
    selected = config['repositories'].get(profile)
    keys(selected, {'url', 'platform', 'platform_tool', 'username', 'password_env', 'authentication', 'repository', 'cache_directory', 'shared_native_directory', 'limits', 'operation_timeout_seconds', 'compiler_timeout_seconds', 'rlm', 'sync_environment', 'auto_remove_previous_cf', 'xml_compact_interval'}, 'repository')
    interval = selected.get('xml_compact_interval', 0)
    if type(interval) is not int or interval < 0:
        fail('xml_compact_interval must be a non-negative integer', 'configuration_error')
    if type(selected.get('auto_remove_previous_cf', False)) is not bool:
        fail('auto_remove_previous_cf must be boolean', 'configuration_error')
    for name,default in [('operation_timeout_seconds',600),('compiler_timeout_seconds',240)]:
        timeout=selected.get(name,default)
        if type(timeout) is not int or not 1<=timeout<=86400:fail(name+' must be an integer from 1 to 86400','configuration_error')
    from crs_tools.runtime import resource_limits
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
    result = dict(selected, python=sys.executable, limits=policy)
    if selected.get('authentication') in ('interactive', 'credential_manager'):
        if 'password_env' in selected:
            fail('Use either authentication or password_env', 'configuration_error')
        if selected['authentication'] == 'interactive':
            from crs_tools.runtime.session_ipc import scope, MCP_SCOPE
            result['auth_scope'] = scope(path, os.environ.get(MCP_SCOPE, ''))
    else:
        if 'authentication' in selected:
            fail('Unknown authentication mode', 'configuration_error')
        env_name = string(selected.get('password_env'), 'password_env')
        if require_password and env_name not in os.environ: fail('Repository password environment variable is not set', 'configuration_error')
    result.update(platform_settings(config,path,profile))
    if 'repository' in result: string(result['repository'], 'repository')
    if with_alias:
        from crs_tools.repository.repository_connection import repository_alias
        try:
            result['repository'] = repository_alias(url, result.get('repository'))
        except ValueError as error:
            fail(str(error), 'configuration_error')
    if 'cache_directory' in result: result['cache_directory'] = resolve(path,string(result['cache_directory'], 'cache_directory'))
    if 'shared_native_directory' in result:
        result['shared_native_directory'] = resolve(path,string(result['shared_native_directory'], 'shared_native_directory'))
    return result


def rlm_timeout(settings):
    seconds = settings.get('timeout_seconds', 7200)
    if type(seconds) is not int or not 1 <= seconds <= 86400:
        fail('Invalid RLM timeout or compact option', 'configuration_error')
    return seconds


def bind_workspace(config, path, profile, result):
    selected = config['repositories'][profile]
    if 'rlm' in selected:
        settings = rlm_settings(config, selected)
        keys(settings, {'directory', 'executable', 'index_directory', 'timeout_seconds', 'compact'}, 'rlm')
        timeout = rlm_timeout(settings)
        compact = settings.get('compact', False)
        if type(compact) is not bool:
            fail('Invalid RLM timeout or compact option', 'configuration_error')
        paths = {}
        for key in ('directory', 'executable', 'index_directory'):
            value = Path(string(settings.get(key), 'rlm.' + key))
            paths[key] = str(Path(os.path.abspath(path.parent / value)))
        result['rlm'] = dict(paths, timeout_seconds=timeout, compact=compact)
    if 'sync_environment' in selected:
        from crs_tools.workspace import environment as agent_environment
        from crs_tools.workspace import environment_sources
        try:
            environment = agent_environment.settings(config, path, string(selected['sync_environment'], 'sync_environment'))
            primary = config['repositories'][environment['components']['src/cf']]
            if (any(primary.get(k) != selected.get(k) for k in ('url', 'platform', 'cache_directory', 'shared_native_directory', 'rlm'))
                    or platform_settings(config,path,environment['components']['src/cf']).get('platform_tool') != result.get('platform_tool')
                    or primary.get('auto_remove_previous_cf', False) != selected.get('auto_remove_previous_cf', False)
                    or primary.get('xml_compact_interval', 0) != selected.get('xml_compact_interval',0)):
                raise ValueError('Environment must share the same primary source, cache and RLM')
            if environment.get('source_directory'):
                environment_sources.validate(environment, result)
            result['environment_sync'] = environment
        except (ValueError, KeyError) as exc:
            fail(str(exc), 'configuration_error')
