"""Add read-only CRS MCP registrations without replacing existing client settings."""
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as ProbeTimeout
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from crs_tools.agent import cli
from crs_tools.agent import config
from crs_tools.workspace import environment as agent_environment
from crs_tools.agent import mcp as agent_mcp
from crs_tools.formats.native_storage_file import publish_new


class SetupError(ValueError):
    pass


def read_current(path):
    if path.is_symlink() or path.resolve()!=path:
        raise SetupError('redirected_path')
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise SetupError('shared_file')
    return path.read_bytes()


def publish(path, before, raw):
    if before == raw:
        return False
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.crs-setup-',dir=path.parent) as tmp:
        staged = Path(tmp)/'new'
        staged.write_bytes(raw)
        staged.chmod(0o600)
        if read_current(path)!=before:
            raise SetupError('concurrent_edit')
        if before is None:
            publish_new(staged,path)
        else:
            os.replace(staged,path)
    return True


def encode(data):
    return (json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode()


def add_missing(existing, additions):
    if not isinstance(existing,dict) or not isinstance(additions,dict):
        raise SetupError('invalid_section')
    for key,value in additions.items():
        if key in existing and existing[key]!=value:
            raise SetupError('settings_conflict')
        existing[key]=value


def profiles(path, before, source, profile):
    if before is None and not source:
        raise SetupError('source_required')
    doc = config.document(path,config.load_json(before)) if before is not None else dict(schema=1,repositories={})
    if source:
        additions=config.document(source)
        for key in ('repositories','environments','runtime'):
            if key in additions:
                add_missing(doc.setdefault(key,{}),additions[key])
    config.runtime_paths(doc,path)
    if not isinstance(doc.get('environments',{}),dict):
        raise SetupError('invalid_environment')
    for name in doc.get('environments',{}):
        env=agent_environment.settings(doc,path,name)
        if any(p not in doc['repositories'] for p in env['components'].values()):
            raise SetupError('invalid_environment')
    index_directory = None
    for name in doc['repositories']:
        settings=config.repository(doc,path,name,require_password=False)
        config.bind_workspace(doc,path,name,settings)
        if name == profile and 'rlm' in settings:
            index_directory = settings['rlm']['index_directory']
    raw = before if before is not None and config.load_json(before)==doc else encode(doc)
    return doc, raw, index_directory


def registration(client, before, servers):
    if client=='json':
        doc = config.load_json(before) if before is not None else {}
        if not isinstance(doc,dict):
            raise SetupError('invalid_client')
        table=doc.setdefault('mcpServers',{})
    else:
        try:
            import tomllib
        except ImportError:
            raise SetupError('toml_requires_python_311') from None
        text = (before or b'').decode('utf-8-sig')
        table = tomllib.loads(text).get('mcp_servers',{})
    if not isinstance(table,dict):
        raise SetupError('invalid_client')
    if client == 'codex' and isinstance(table.get('crs-tools'), dict):
        current = table['crs-tools']
        expected = servers['crs-tools']
        if dict(current, tool_timeout_sec=expected['tool_timeout_sec']) == expected:
            seconds = current.get('tool_timeout_sec', 0)
            if type(seconds) not in (float, int) or not seconds >= expected['tool_timeout_sec']:
                raise SetupError('client_timeout_too_short')
            # Keep the original table, including a longer user-defined timeout.
            servers = {**servers, 'crs-tools': current}
    missing = servers.keys()-table.keys()
    add_missing(table,servers)
    if not missing:
        return before
    if client=='json':
        return encode(doc)
    # Append only new sections. Preserve comments, ordering and other client tables.
    raw = before or b''
    for name in sorted(missing):
        lines = ['','[mcp_servers.'+name+']']
        for key, value in servers[name].items():
            if key != 'env':
                lines.append(key+' = '+json.dumps(value,ensure_ascii=False))
        if 'env' in servers[name]:
            lines.append('[mcp_servers.'+name+'.env]')
            lines.extend(key+' = '+json.dumps(value,ensure_ascii=False)
                         for key,value in servers[name]['env'].items())
        raw += ('\n'.join(lines)+'\n').encode()
    if tomllib.loads(raw.decode('utf-8-sig'))['mcp_servers'] != table:
        raise SetupError('invalid_client')
    return raw


def stdio_probe(server, profile, offline):
    """Talk to our own entry point with the exact arguments we just registered."""
    def exchange(process):
        def send(method, params, number=None):
            message=dict(jsonrpc='2.0',method=method,params=params)
            if number is not None:
                message['id']=number
            process.stdin.write(json.dumps(message).encode()+b'\n')
            process.stdin.flush()
            if number is None:
                return
            response=config.load_json(process.stdout.readline(cli.MAX_RESULT_BYTES+1),limit=cli.MAX_RESULT_BYTES)
            if response.get('id')!=number or 'result' not in response:
                raise SetupError('mcp_protocol')
            return response['result']

        send('initialize',dict(protocolVersion=agent_mcp.PROTOCOL,capabilities={},
                               clientInfo=dict(name='crs-setup',version='1')),1)
        send('notifications/initialized',{})
        tools={t['name'] for t in send('tools/list',{},2)['tools']}
        if tools!=agent_mcp.tool_definitions().keys():
            raise SetupError('mcp_catalog')
        probe=dict(tool_count=len(tools),connection='skipped')
        if not offline:
            result=send('tools/call',dict(name='crs_connect',arguments=dict(profile=profile)),3)
            response=result.get('structuredContent',{})
            ok=not result.get('isError') and response.get('ok') and response.get('result',{}).get('connected')
            probe['connection']='ok' if ok else 'unverified'
        return probe

    with subprocess.Popen([server['command'],*server['args']],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as process:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                return pool.submit(exchange,process).result(timeout=60)
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


def setup(path, client_path, client, profile, *, source=None, workspace=None, rlm_command=None, offline=False):
    path, client_path = Path(path).absolute(), Path(client_path).absolute()
    if path==client_path or (source and Path(source).resolve()==client_path):
        raise SetupError('path_conflict')
    workspace=Path(workspace or path.parent).resolve()
    if not workspace.is_dir() and workspace!=path.parent:
        raise SetupError('missing_workspace')
    old,previous=read_current(path),read_current(client_path)
    doc,raw,index_directory=profiles(path,old,Path(source) if source else None,profile)
    if profile not in doc['repositories']:
        raise SetupError('unknown_profile')
    server=dict(command=sys.executable,args=[str(cli.ROOT/'tools/crs_mcp.py'),'--config',str(path),
                                            '--workspace',str(workspace)])
    longest = max((config.rlm_timeout(p['rlm']) for p in doc['repositories'].values() if 'rlm' in p), default=0)
    recommended = agent_mcp.DEFAULT_TIMEOUT + longest + 60
    if client=='codex':
        server.update(env_vars=sorted({p['password_env'] for p in doc['repositories'].values() if 'password_env' in p}),
                      startup_timeout_sec=30,tool_timeout_sec=recommended)
    servers={'crs-tools':server}
    if rlm_command:
        rlm=Path(rlm_command).resolve()
        if not rlm.is_file():
            raise SetupError('missing_rlm')
        servers['rlm-tools-bsl']=dict(command=str(rlm),args=['--transport','stdio'])
        if index_directory:
            servers['rlm-tools-bsl']['env'] = dict(RLM_INDEX_DIR=index_directory)
    result=dict(schema=1,action='setup',ok=False,recommended_tool_timeout_sec=recommended)
    try:
        updated=registration(client,previous,servers)
    except SetupError as exc:
        return dict(result,error=str(exc))
    config_changed=publish(path,old,raw)
    client_changed=publish(client_path,previous,updated)
    result.update(config_changed=config_changed,client_changed=client_changed,
                  registered=sorted(servers),client_check='pending')
    try:
        result.update(stdio_probe(server,profile,offline))
        result['ok']=result['connection']=='ok' or offline
    except (ValueError,OSError,KeyError,ProbeTimeout):
        result.update(connection='unverified',error='mcp_check_failed')
    return result


def main(args):
    parser=argparse.ArgumentParser(prog='crs setup',description='Настройка локальных профилей и MCP для чтения.')
    parser.add_argument('--config',default='crs.config.json')
    parser.add_argument('--source',help='Доверенное описание профилей без значений паролей.')
    parser.add_argument('--client',required=True,choices=('json','codex'))
    parser.add_argument('--client-config',required=True)
    parser.add_argument('--profile',required=True)
    parser.add_argument('--workspace')
    parser.add_argument('--rlm-command')
    parser.add_argument('--offline',action='store_true')
    options=parser.parse_args(args)
    try:
        result=setup(options.config,options.client_config,options.client,options.profile,source=options.source,
                     workspace=options.workspace,rlm_command=options.rlm_command,offline=options.offline)
    except (ValueError,TypeError,KeyError,OSError) as exc:
        result=dict(schema=1,action='setup',ok=False,error=str(exc) if isinstance(exc,SetupError) else 'invalid_settings')
    print(json.dumps(result,ensure_ascii=True))
    return 0 if result['ok'] else 1
