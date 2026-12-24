"""MCP 2025-11-25 stdio adapter. Repository operations stay in the JSON CLI.

Only one CLI process runs at a time; the reader remains available for ping and
cancellation. Cancelling a running call does not roll back its side effects.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from crs_tools.agent.config import rlm_timeout
from crs_tools.agent.cli import CLIError, MAX_RESULT_BYTES, ROOT, load_json
from crs_tools.agent.contract import ACTIONS, WRITE_ACTIONS, obj, operations, text_schema

PROTOCOL = '2025-11-25'
DEFAULT_TIMEOUT = 900
MAX_MESSAGE = 8 * 1024 * 1024
MAX_RESULT = MAX_RESULT_BYTES
TOOL_ACTIONS = {'crs_' + action.replace('.', '_'): action for action in ACTIONS}


def tool_definitions(allow_user_writes=False, allow_configuration_writes=False):
    rows = operations(allow_user_writes, allow_configuration_writes)
    result = {}
    for action, description, properties, required, read_only in rows:
        name = 'crs_' + action.replace('.', '_')
        result[name] = dict(name=name, description=description,
                            inputSchema=obj(dict(profile=text_schema(), **properties), ('profile',) + required),
                            annotations=dict(readOnlyHint=read_only,
                                             destructiveHint=action in WRITE_ACTIONS or action in ('auth.set_password','workspace.close','workspace.cleanup','workspace.compact'),
                                             idempotentHint=read_only, openWorldHint=True))
    return result


def tool_result(response):
    return dict(content=[dict(type='text', text=json.dumps(response, ensure_ascii=False))],
                structuredContent=response, isError=not response.get('ok', False))


def failure(action, code, message):
    return dict(schema=1, ok=False, action=action, error=dict(code=code, message=message))


class CLIRunner:
    def __init__(self, config, workspace, timeout=DEFAULT_TIMEOUT):
        self.config = str(Path(config).resolve())
        self.workspace = str(Path(workspace).resolve())
        self.timeout = timeout
        self.auth_instance = None

    def _time_budget(self, request):
        action = request['action']
        params = request.get('params', {})
        if action not in ('workspace.init', 'workspace.diagnostics') and not (
                action in ('workspace.sync', 'workspace.update') and params.get('dry_run') is False
                and (action != 'workspace.update' or params.get('sync', True) is True)):
            return self.timeout
        # Only applied synchronization can index sources. Its profile is the
        # environment name, whereas init already receives the repository name.
        try:
            config = load_json(Path(self.config).read_bytes())
            profile = request['profile']
            env_name = config['repositories'][profile].get('sync_environment') if action == 'workspace.init' else profile
            environment = config.get('environments', {}).get(env_name,{})
            checks = environment.get('diagnostics',{})
            extra = checks.get('timeout_seconds',900) if checks.get('bslls') or checks.get('v8std') else 0
            if action == 'workspace.diagnostics':
                return self.timeout + extra
            if action != 'workspace.init':
                if not environment.get('source_directory'):
                    return self.timeout + extra
                profile = environment['configuration']
            rlm = config['repositories'][profile].get('rlm')
            return self.timeout + extra + (rlm_timeout(rlm) if rlm is not None else 0)
        except (OSError, CLIError, ValueError, KeyError, TypeError, AttributeError):
            pass  # The CLI owns validation and its public error messages.
        return self.timeout

    def __call__(self, request):
        action = request['action']
        try:
            # No shell, no secrets on argv; stdout belongs to the child until parsed.
            env = dict(os.environ)
            if self.auth_instance:
                from crs_tools.runtime.session_ipc import MCP_SCOPE
                env[MCP_SCOPE] = self.auth_instance
            done = subprocess.run([sys.executable, str(ROOT / 'tools/crs.py'), '--config', self.config],
                                  input=json.dumps(request, ensure_ascii=False).encode('utf-8'),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  cwd=self.workspace, timeout=self._time_budget(request), env=env)
            response = load_json(done.stdout, limit=MAX_RESULT)
            if (not isinstance(response, dict) or response.get('schema') != 1
                    or type(response.get('ok')) is not bool
                    or response.get('action') not in (action, None)
                    or (response['ok'] and response.get('action') != action)
                    or done.returncode != (0 if response['ok'] else 1)
                    or ('result' if response['ok'] else 'error') not in response):
                raise ValueError('Invalid CLI response')
            # CLI validation can fail before assigning action (then action=null).
            # Retain that error instead of replacing it with a transport failure.
            response['action'] = action
            return response
        except (OSError, ValueError, subprocess.TimeoutExpired):
            # For writes, a lost response is not proof that the operation failed.
            if action in WRITE_ACTIONS:
                return failure(action, 'outcome_unknown', 'CLI outcome unknown; inspect operation status before any retry.')
            return failure(action, 'cli_failed', 'CLI failed or timed out; no subprocess output is disclosed.')


class Server:
    def __init__(self, runner, output, allow_user_writes=False,allow_configuration_writes=False):
        self.runner = runner
        self.output = output
        self.tools = tool_definitions(allow_user_writes,allow_configuration_writes)
        self.initialized = False
        self.ready = False
        self.lock = threading.RLock()
        self.pending = {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='crs-cli')

    def send(self, message):
        raw = (json.dumps(dict(jsonrpc='2.0', **message), ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
        with self.lock:
            self.output.write(raw)
            self.output.flush()

    def error(self, request_id, code, message):
        self.send(dict(id=request_id, error=dict(code=code, message=message)))

    def call(self, request_id, action, arguments):
        try:
            # Validation lives in the CLI. In particular, paths resolve in the fixed
            # workspace of that process rather than the MCP host's working directory.
            request = dict(schema=1, action=action, profile=arguments.get('profile'),
                           params={k: v for k, v in arguments.items() if k != 'profile'})
            response = self.runner(request)
            self.send(dict(id=request_id, result=tool_result(response)))
        except Exception:
            code = 'outcome_unknown' if action in WRITE_ACTIONS else 'cli_failed'
            self.send(dict(id=request_id, result=tool_result(failure(action, code, 'Tool execution failed; inspect state before retrying a write.'))))
        finally:
            with self.lock:
                self.pending.pop(request_id, None)

    def receive(self, message):
        if (not isinstance(message, dict) or message.get('jsonrpc') != '2.0'
                or not isinstance(message.get('method'), str)
                or ('id' in message and type(message['id']) not in (str, int))):
            self.error(None, -32600, 'Invalid JSON-RPC request')
            return
        method = message['method']
        request_id = message.get('id')
        params = message.get('params', {})
        if 'id' not in message:
            if method == 'notifications/initialized' and self.initialized:
                self.ready = True
            elif method == 'notifications/cancelled' and isinstance(params, dict):
                cancelled = params.get('requestId')
                if type(cancelled) in (str, int):
                    with self.lock:
                        future = self.pending.get(cancelled)
                        # Running calls finish: killing a CLI cannot roll back writes
                        # or reliably terminate all compiler children.
                        if future and future.cancel():
                            self.pending.pop(cancelled, None)
            return
        if not isinstance(params, dict):
            self.error(request_id, -32602, 'params must be an object')
            return
        with self.lock:
            if request_id in self.pending:
                self.error(request_id, -32600, 'Request ID is already in use')
                return
        if method == 'ping':
            self.send(dict(id=request_id, result={}))
        elif method == 'initialize':
            if (self.initialized or not isinstance(params.get('protocolVersion'), str)
                    or not isinstance(params.get('capabilities'), dict)
                    or not isinstance(params.get('clientInfo'), dict)):
                self.error(request_id, -32602, 'Invalid initialization')
                return
            self.initialized = True
            self.send(dict(id=request_id, result=dict(protocolVersion=PROTOCOL, capabilities=dict(tools={}),
                      serverInfo=dict(name='crs-tools', version='0.1.0'),
                      instructions='Use named profiles. Require explicit human approval of the exact plan hash before changes.commit, changes.cleanup or users.copy.apply. Review user plans before users.apply. Never retry uncertain writes; use changes.status for commits or users.list for user operations.')))
        elif not self.ready:
            self.error(request_id, -32600, 'Initialize the MCP session first')
        elif method == 'tools/list':
            if params.get('cursor') is not None:
                self.error(request_id, -32602, 'Pagination cursor is not supported')
            else:
                self.send(dict(id=request_id, result=dict(tools=list(self.tools.values()))))
        elif method == 'tools/call':
            name = params.get('name')
            if not isinstance(name, str) or name not in self.tools:
                self.error(request_id, -32602, 'Unknown or disabled tool')
                return
            arguments = params.get('arguments', {})
            if not isinstance(arguments, dict):
                self.error(request_id, -32602, 'arguments must be an object')
                return
            action = TOOL_ACTIONS[name]
            with self.lock:
                if len(self.pending) >= 8:
                    self.error(request_id, -32000, 'Tool queue is full')
                else:
                    # Hold lock until registered: an immediate result must not leave
                    # a completed future in pending or reuse an active request ID.
                    self.pending[request_id] = self.pool.submit(self.call, request_id, action, arguments)
        else:
            self.error(request_id, -32601, 'Method not found')

    def serve(self, source):
        try:
            while True:
                line = source.readline(MAX_MESSAGE + 1)
                if not line:
                    break
                if len(line) > MAX_MESSAGE:
                    self.error(None, -32600, 'Message exceeds size limit')
                    break
                try:
                    message = load_json(line)
                except CLIError:
                    self.error(None, -32700, 'Invalid UTF-8 JSON')
                    continue
                self.receive(message)
        finally:
            # Do not start queued operations after the host disconnected.
            self.pool.shutdown(wait=True, cancel_futures=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='CRS Tools MCP stdio server (protocol ' + PROTOCOL + ').')
    parser.add_argument('--config', required=True, help='Fixed CLI profiles/runtime JSON file')
    parser.add_argument('--workspace', default='.', help='Base directory for relative tool paths')
    parser.add_argument('--allow-user-writes', action='store_true', help='Expose users.apply and users.copy.apply; explicit approval is still required')
    parser.add_argument('--allow-configuration-writes',action='store_true',help='Expose configuration write tools; approval of each exact plan is still required')
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT, help='Base CLI timeout in seconds (default %(default)s), plus configured RLM indexing time')
    args = parser.parse_args(argv)
    if not Path(args.config).is_file() or not Path(args.workspace).is_dir() or args.timeout < 1:
        parser.error('Config/workspace must exist and timeout must be positive')
    try:
        from crs_tools.agent import auth as agent_auth
        runner = CLIRunner(args.config, args.workspace, args.timeout)
        with agent_auth.shared(args.config, mcp=True) as runner.auth_instance:
            Server(runner, sys.stdout.buffer, args.allow_user_writes,
                   args.allow_configuration_writes).serve(sys.stdin.buffer)
    except (OSError, ValueError):
        print('Cannot start MCP. Check profiles and local sign-in.', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 1
    return 0
