"""MCP framing, CLI delegation and write boundaries, without a shared repository."""
import copy
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import uuid
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from crs_tools.agent import cli as agent_cli
from crs_tools.agent import mcp


CRS_NS = 'http://v8.1c.ru/8.2/crs'
VERSION = 'f9778c59-da1f-4302-83d6-b945f4141bfe'
AUTH = 'DevDepot_depotInfo'
LATEST = 'DevDepot_latestVerID'


def crs_reply(content):
    return f'<crs:call_return xmlns:crs="{CRS_NS}">{content}</crs:call_return>'.encode()


@contextmanager
def repository_socket(scheme, replies):
    seen = []
    end = bytes.fromhex('6653b2a6')

    class Handler(socketserver.StreamRequestHandler):
        timeout = 5

        def handle(self):
            if scheme == 'tcp':
                self.wfile.write(bytes.fromhex('53f5c61a7b'))
            path = self.rfile.readline().split()[1].decode()
            headers = {}
            for line in iter(self.rfile.readline, b'\r\n'):
                if not line:
                    return
                key, value = line.split(b':', 1)
                headers[key.lower()] = value.strip()
            call = ET.fromstring(self.rfile.read(int(headers[b'content-length'])))
            marker = self.rfile.read(len(end)) if scheme == 'tcp' else None
            seen.append((path, call, marker))
            response = replies[call.attrib['name']]
            code, reply = response(call) if callable(response) else response
            self.wfile.write(f'HTTP/1.1 {code} Reply\r\nContent-Length: {len(reply)}\r\n\r\n'.encode() + reply)
            if scheme == 'tcp':
                self.wfile.write(end)

    with socketserver.TCPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs=dict(poll_interval=0.01), daemon=True)
        worker.start()
        try:
            path = 'Nested/Lab' if scheme == 'tcp' else 'repo/repo.1ccr/Lab'
            yield f'{scheme}://127.0.0.1:{server.server_address[1]}/{path}', seen
        finally:
            server.shutdown()
            worker.join()


def connection_config(directory, url, **profile):
    config = directory / 'config.json'
    repository = dict(url=url, platform='8.5.1.1529', username='Сергей & "Тест"',
                      password_env='CRS_MCP_EMPTY_PASSWORD', **profile)
    config.write_text(json.dumps(dict(schema=1, repositories=dict(lab=repository),
                                      runtime=dict(oscript=str(directory / 'missing.exe')))), encoding='utf-8')
    return config


def request(method, request_id=1, **params):
    return dict(jsonrpc='2.0', id=request_id, method=method, params=params)


def start(server):
    server.receive(request('initialize', protocolVersion=mcp.PROTOCOL, capabilities={}, clientInfo=dict(name='test', version='1')))
    server.receive(dict(jsonrpc='2.0', method='notifications/initialized'))


class MCPTests(unittest.TestCase):
    def test_cli_and_mcp_share_operations_and_reject_unknown_parameters(self):
        user_writes = {'users.apply', 'users.copy.apply'}
        config_writes = {'changes.commit', 'changes.cleanup', 'history.label.apply'}
        self.assertEqual(mcp.WRITE_ACTIONS, user_writes | config_writes)
        for users in (False, True):
            for config in (False, True):
                tools = mcp.tool_definitions(users, config)
                expected = set(agent_cli.ACTIONS)
                if not users:
                    expected -= user_writes
                if not config:
                    expected -= config_writes
                self.assertEqual({mcp.TOOL_ACTIONS[name] for name in tools}, expected)
                for name, tool in tools.items():
                    action = mcp.TOOL_ACTIONS[name]
                    schema = tool['inputSchema']
                    self.assertFalse(schema['additionalProperties'])
                    self.assertEqual(set(schema['properties']), agent_cli.ACTIONS[action] | {'profile'})
                    self.assertIn('profile', schema['required'])
        for action in agent_cli.ACTIONS:
            with self.subTest(action=action), self.assertRaisesRegex(agent_cli.CLIError, 'Unknown params fields'):
                agent_cli.validate(dict(schema=1, profile='lab', action=action, params={'unexpected': 1}))
        tools['crs_connect']['inputSchema']['properties']['extra'] = {}
        self.assertNotIn('extra', agent_cli.ACTIONS['connect'])
        self.assertNotIn('extra', mcp.tool_definitions()['crs_connect']['inputSchema']['properties'])

    def server(self, runner=None, writes=False, configuration_writes=False):
        output = io.BytesIO()
        server = mcp.Server(runner or (lambda r: dict(schema=1, ok=True, action=r['action'], result=r['params'])), output, writes,configuration_writes)
        self.addCleanup(server.pool.shutdown, wait=True)
        return server, output

    def messages(self, output):
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_catalog_matches_cli_and_disables_writes_by_default(self):
        status = mcp.tool_definitions()['crs_workspace_status']
        self.assertTrue(status['annotations']['readOnlyHint'])
        self.assertEqual(status['inputSchema']['properties']['preview_cleanup'], dict(type='boolean', default=False))
        self.assertEqual(status['inputSchema']['properties']['check_remote'], dict(type='boolean', default=False))
        self.assertEqual(set(status['inputSchema']['required']), {'profile'})
        self.assertEqual(set(status['inputSchema']['properties']), agent_cli.ACTIONS['workspace.status'] | {'profile'})
        init = mcp.tool_definitions()['crs_workspace_init']
        self.assertEqual(set(init['inputSchema']['required']), {'profile'})
        request = agent_cli.validate(dict(schema=1, action='workspace.init', profile='demo', params={}))
        self.assertNotIn('directory', request['params'])
        with self.assertRaisesRegex(agent_cli.CLIError, 'sync_environment'):
            agent_cli.run_configured(request, dict(limits={}))
        self.assertEqual(set(mcp.tool_definitions(True,True)),
                         {'crs_' + action.replace('.', '_') for action in agent_cli.ACTIONS})
        self.assertNotIn('crs_users_apply', mcp.tool_definitions())
        for name in ('diff', 'prepare'):
            tool = mcp.tool_definitions()['crs_workspace_'+name]
            self.assertEqual(tool['annotations']['readOnlyHint'], name == 'diff')
            self.assertEqual(set(tool['inputSchema']['properties']), agent_cli.ACTIONS['workspace.'+name] | {'profile'})
        update = mcp.tool_definitions()['crs_workspace_update']
        self.assertFalse(update['annotations']['readOnlyHint'])
        self.assertEqual(set(update['inputSchema']['properties']), agent_cli.ACTIONS['workspace.update'] | {'profile'})
        self.assertEqual(set(update['inputSchema']['required']), {'profile','task'})
        create = mcp.tool_definitions()['crs_workspace_create']
        for action in ('edit', 'close'):
            tool = mcp.tool_definitions()['crs_workspace_' + action]
            self.assertEqual(set(tool['inputSchema']['properties']), agent_cli.ACTIONS['workspace.' + action] | {'profile'})
            self.assertFalse(tool['annotations']['readOnlyHint'])
            self.assertEqual(tool['annotations']['destructiveHint'], action == 'close')
        self.assertFalse(create['annotations']['readOnlyHint'])
        self.assertEqual(set(create['inputSchema']['properties']), agent_cli.ACTIONS['workspace.create'] | {'profile'})
        self.assertEqual(set(create['inputSchema']['required']), {'profile','task','paths'})
        self.assertFalse(mcp.tool_definitions()['crs_workspace_refresh']['annotations']['readOnlyHint'])
        self.assertEqual(set(mcp.tool_definitions()['crs_workspace_refresh']['inputSchema']['properties']),
                         agent_cli.ACTIONS['workspace.refresh'] | {'profile'})
        self.assertNotIn('crs_changes_commit', mcp.tool_definitions())
        self.assertNotIn('crs_history_label_apply', mcp.tool_definitions())
        self.assertNotIn('crs_history_label_apply', mcp.tool_definitions(True))
        self.assertTrue(mcp.tool_definitions()['crs_history_label_plan']['annotations']['readOnlyHint'])
        self.assertTrue(mcp.tool_definitions(False,True)['crs_history_label_apply']['annotations']['destructiveHint'])
        self.assertIn('crs_changes_commit', mcp.tool_definitions(False,True))
        self.assertNotIn('crs_users_apply', mcp.tool_definitions(False,True))
        self.assertNotIn('crs_users_copy_apply', mcp.tool_definitions(False,True))
        self.assertTrue(mcp.tool_definitions()['crs_users_copy_plan']['annotations']['readOnlyHint'])
        self.assertTrue(mcp.tool_definitions(True)['crs_users_copy_apply']['annotations']['destructiveHint'])
        self.assertTrue(mcp.tool_definitions()['crs_users_plan']['annotations']['readOnlyHint'])
        self.assertFalse(mcp.tool_definitions()['crs_changes_prepare']['annotations']['readOnlyHint'])
        self.assertTrue(mcp.tool_definitions(True,True)['crs_users_apply']['annotations']['destructiveHint'])
        for name in ('crs_users_plan', 'crs_users_apply'):
            properties = mcp.tool_definitions(True)[name]['inputSchema']['properties']
            self.assertIs(properties['password_prompt']['const'], True)
            self.assertIn('password_env', properties)
        for tool in mcp.tool_definitions(True,True).values():
            self.assertFalse(tool['inputSchema']['additionalProperties'])
            self.assertIn('profile', tool['inputSchema']['required'])
            self.assertNotIn('password', tool['inputSchema']['properties'])

    def test_workspace_instructions_and_task_parity(self):
        tools = mcp.tool_definitions()
        actions = ('workspace.status', *agent_cli.TASK_ACTIONS)
        for action in ('workspace.instructions', *actions):
            tool = tools['crs_' + action.replace('.', '_')]
            self.assertEqual(set(tool['inputSchema']['properties']), agent_cli.ACTIONS[action] | {'profile'})
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)/'config.json'
            cfg.write_text(json.dumps(dict(schema=1, environments=dict(demo=dict(configuration='main',
                git_directory='mirror.git', task_branch_prefix='team/', extensions={})),
                repositories=dict(main=dict(password_env='DO_NOT_EXPOSE')))), encoding='utf-8')
            runner = mcp.CLIRunner(cfg, tmp)
            for mode in ('mcp','cli','both'):
                reply = runner(dict(schema=1,profile='demo',action='workspace.instructions',params=dict(interface=mode)))
                self.assertTrue(reply['ok'], reply)
                text = reply['result']['instructions']
                self.assertIn('team/', text)
                self.assertNotIn('DO_NOT_EXPOSE', text)
                for action in actions:
                    self.assertEqual('`' + action + '`' in text, mode != 'mcp')
                    self.assertEqual('`crs_' + action.replace('.', '_') + '`' in text, mode != 'cli')
            self.assertEqual(list(Path(tmp).iterdir()), [cfg])

    def test_local_task_tools_via_cli(self):
        from test_environment_snapshot import EnvironmentTests
        case = EnvironmentTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.task_checkout(['src/cf/Configuration.xml'], tasks_directory=str(case.work/'selected'),
                           task_branch_prefix='review/')
        cfg = case.work/'registry.json'
        cfg.write_text(json.dumps(case.config['document']), encoding='utf-8')
        with mock.patch.dict(os.environ, USERPROFILE=str(case.work/'elsewhere'), HOME=str(case.work/'elsewhere')):
            server, output = self.server(mcp.CLIRunner(cfg, case.work))
            start(server)
            for i, (action, params) in enumerate((
                    ('edit', dict(paths=[case.path])), ('status', {}), ('close', {}),
                    ('close', dict(dry_run=False, expected_task_commit=case.head))), 2):
                server.receive(request('tools/call', i, name='crs_workspace_' + action,
                                       arguments=dict(profile='test', task='Update-1', **params)))
            server.pool.shutdown(wait=True)
        results = [m['result']['structuredContent'] for m in self.messages(output) if m.get('id', 0) >= 2]
        self.assertTrue(all(row['ok'] for row in results), results)
        edit, status, preview, close = [row['result'] for row in results]
        self.assertIn(case.path, edit['added_files'])
        self.assertEqual(edit['branch'], 'review/Update-1')
        self.assertEqual(Path(edit['entry']), case.work/'selected/Update-1')
        self.assertEqual(status['tasks']['Update-1']['start_commit'], case.head)
        self.assertFalse(preview['closed'])
        self.assertTrue(close['closed'])

    def test_restore_selection_requires_distinct_object_uuids(self):
        first, second = sorted(str(uuid.uuid4()) for _ in range(2))
        tool = mcp.tool_definitions()['crs_history_restore_objects']
        self.assertFalse(tool['annotations']['destructiveHint'])
        self.assertTrue(tool['inputSchema']['properties']['object_ids']['uniqueItems'])
        for name in ('crs_history_restore_object','crs_history_restore_objects'):
            schema=mcp.tool_definitions()[name]['inputSchema']
            for flag in ('restore_names','restore_children'):
                self.assertEqual(schema['properties'][flag],dict(type='boolean',default=False))
                self.assertNotIn(flag,schema['required'])
        with tempfile.TemporaryDirectory() as work:
            args = dict(version=29, output_directory=str(Path(work) / 'restore'))
            for ids in ([first], [first, first.upper()], [first, 'bad-uuid']):
                with self.subTest(ids=ids), self.assertRaises(agent_cli.CLIError):
                    agent_cli.validate(dict(schema=1, action='history.restore_objects', profile='lab',
                                            params=dict(args, object_ids=ids)))
            with self.assertRaisesRegex(agent_cli.CLIError,'restore_names must be a boolean'):
                agent_cli.validate(dict(schema=1,action='history.restore_objects',profile='lab',
                    params=dict(args,object_ids=[first,second],restore_names='true')))
            server, output = self.server()
            start(server)
            server.receive(request('tools/call', 2, name=tool['name'],
                                   arguments=dict(args, profile='lab', object_ids=[second, first],restore_names=True,restore_children=True)))
            server.pool.shutdown(wait=True)
            result = self.messages(output)[-1]['result']['structuredContent']
            self.assertEqual(result['action'], 'history.restore_objects')
            self.assertEqual(result['result']['object_ids'], [second, first])
            validated = agent_cli.validate(dict(schema=1, action=result['action'], profile='lab',
                                                params=result['result']))
            self.assertEqual(validated['params']['object_ids'], [first, second])
            self.assertTrue(validated['params']['restore_names'])
            self.assertTrue(validated['params']['restore_children'])
            with self.assertRaisesRegex(agent_cli.CLIError,'restore_children must be a boolean'):
                agent_cli.validate(dict(schema=1,action=result['action'],profile='lab',
                    params=dict(validated['params'],restore_children='yes')))

    def test_lifecycle_unknown_methods_notifications_and_negotiation(self):
        server, output = self.server()
        server.receive(request('tools/list'))
        server.receive(request('initialize', 2, protocolVersion='future', capabilities={}, clientInfo={}))
        server.receive(request('tools/list', 3))
        server.receive(dict(jsonrpc='2.0', method='notifications/initialized'))
        server.receive(dict(jsonrpc='2.0', method='unknown-notification'))
        server.receive(request('tools/list', 4))
        server.receive(request('arbitrary/method', 5))
        results = self.messages(output)
        self.assertEqual(len(results), 5)
        self.assertEqual(results[0]['error']['code'], -32600)
        self.assertEqual(results[1]['result']['protocolVersion'], mcp.PROTOCOL)
        self.assertEqual(results[2]['error']['code'], -32600)
        self.assertEqual(len(results[3]['result']['tools']), len(mcp.tool_definitions()))
        self.assertEqual(results[4]['error']['code'], -32601)

    def test_user_copy_uses_the_same_actions_in_cli_and_mcp(self):
        requests = []
        def run(req):
            requests.append(req)
            return dict(schema=1, ok=True, action=req['action'], result={})

        server, _ = self.server(run, writes=True)
        start(server)
        server.receive(request('tools/call', 20, name='crs_users_copy_plan',
                               arguments=dict(profile='target', source_profile='source')))
        server.receive(request('tools/call', 21, name='crs_users_copy_apply',
                               arguments=dict(profile='target', source_profile='source',
                                              execute=True, approved_plan_sha256='a'*64)))
        server.pool.shutdown(wait=True)
        self.assertEqual([req['action'] for req in requests], ['users.copy.plan', 'users.copy.apply'])
        self.assertEqual(requests[1]['params']['source_profile'], 'source')

    def test_addressed_prepare_and_scoped_read_delegate_without_workspace(self):
        definitions=mcp.tool_definitions()
        properties=definitions['crs_changes_prepare']['inputSchema']['properties']
        self.assertIn('object_id',properties);self.assertEqual(properties['expected_version']['minimum'],1)
        read_properties=definitions['crs_objects_read']['inputSchema']['properties']
        self.assertIn('scoped',read_properties);self.assertIn('declaration_only',read_properties)
        calls=[]
        def run(r):
            agent_cli.validate(r);calls.append(copy.deepcopy(r))
            return dict(schema=1,ok=True,action=r['action'],result=dict(addressed=True))
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'xml';target.mkdir()
            arguments=dict(profile='lab',object_id='11111111-1111-4111-8111-111111111111',expected_version=3,
                directory=str(target),output_directory=str(Path(directory)/'prepared'))
            server,output=self.server(run);start(server)
            server.receive(request('tools/call',2,name='crs_changes_prepare',arguments=arguments))
            server.receive(request('tools/call',3,name='crs_objects_read',arguments=dict(profile='lab',object_id=arguments['object_id'],declaration_only=True)))
            server.pool.shutdown(wait=True)
        by_action={row['action']:row['params'] for row in calls}
        self.assertEqual(by_action['changes.prepare'],{key:value for key,value in arguments.items() if key!='profile'})
        self.assertTrue(by_action['objects.read']['scoped'])
        self.assertTrue(by_action['objects.read']['declaration_only'])
        results={row['id']:row for row in self.messages(output)}
        self.assertFalse(results[2]['result']['isError']);self.assertFalse(results[3]['result']['isError'])

    def test_tools_delegate_json_envelopes_and_preserve_structured_errors(self):
        calls = []
        def run(r):
            calls.append(copy.deepcopy(r))
            try:
                agent_cli.validate(r)
                return dict(schema=1, ok=True, action=r['action'], result=dict(query=r['params']['query']))
            except agent_cli.CLIError as e:
                return mcp.failure(r['action'], e.code, str(e))
        server, output = self.server(run)
        start(server)
        server.receive(request('tools/call', 2, name='crs_objects_search', arguments=dict(profile='lab', query='Обмен')))
        server.receive(request('tools/call', 3, name='crs_objects_read', arguments=dict(profile='lab', object_id='bad')))
        server.pool.shutdown(wait=True)
        results = {v['id']: v for v in self.messages(output)}
        self.assertEqual(calls[0], dict(schema=1, action='objects.search', profile='lab', params=dict(query='Обмен')))
        value = results[2]['result']
        self.assertEqual(value['structuredContent'], json.loads(value['content'][0]['text']))
        self.assertFalse(value['isError'])
        self.assertTrue(results[3]['result']['isError'])
        self.assertEqual(results[3]['result']['structuredContent']['error']['code'], 'invalid_request')

    def test_disabled_write_cannot_be_invoked_by_name(self):
        run = mock.Mock()
        server, output = self.server(run)
        start(server)
        server.receive(request('tools/call', 2, name='crs_users_apply', arguments=dict(profile='lab', execute=True)))
        server.receive(request('tools/call', 3, name='crs_changes_commit', arguments=dict(profile='lab', execute=True)))
        server.receive(request('tools/call', 4, name='crs_changes_cleanup', arguments=dict(profile='lab', execute=True)))
        self.assertEqual(self.messages(output)[-1]['error']['code'], -32602)
        run.assert_not_called()

    def test_configuration_commit_delegates_exact_approval_hash(self):
        calls=[]
        def run(r):calls.append(r);return dict(schema=1,ok=True,action=r['action'],result=dict(committed=True,version=2))
        server,output=self.server(run,configuration_writes=True);start(server)
        server.receive(request('tools/call',2,name='crs_changes_commit',arguments=dict(profile='lab',plan_file='plan.json',approved_plan_sha256='a'*64,execute=True)))
        server.pool.shutdown(wait=True)
        self.assertEqual(calls,[dict(schema=1,action='changes.commit',profile='lab',params=dict(plan_file='plan.json',approved_plan_sha256='a'*64,execute=True))])
        self.assertEqual(self.messages(output)[-1]['result']['structuredContent']['result']['version'],2)

    def test_enabled_writes_still_pass_cli_validation(self):
        def run(r):
            try:
                agent_cli.validate(r)
            except agent_cli.CLIError as e:
                return mcp.failure(r['action'], e.code, str(e))
            self.fail('Missing execute/expected must not pass validation')
        server, output = self.server(run, writes=True)
        start(server)
        server.receive(request('tools/call', 2, name='crs_users_apply', arguments=dict(profile='lab', operation='delete', user_id='11111111-1111-1111-1111-111111111111')))
        server.pool.shutdown(wait=True)
        self.assertTrue(self.messages(output)[-1]['result']['isError'])

    def test_ping_is_responsive_and_queued_call_can_be_cancelled(self):
        begun, release = threading.Event(), threading.Event()
        calls = []
        def run(r):
            calls.append(r)
            begun.set()
            release.wait(5)
            return dict(schema=1, ok=True, action=r['action'], result={})
        server, output = self.server(run)
        self.addCleanup(release.set)
        start(server)
        server.receive(request('tools/call', 2, name='crs_connect', arguments=dict(profile='lab')))
        self.assertTrue(begun.wait(2))
        server.receive(request('tools/call', 3, name='crs_connect', arguments=dict(profile='lab')))
        server.receive(request('tools/call', 2, name='crs_connect', arguments=dict(profile='lab')))
        server.receive(request('ping', 4))
        server.receive(dict(jsonrpc='2.0', method='notifications/cancelled', params=dict(requestId=3)))
        interim = self.messages(output)
        self.assertTrue(any(m.get('id') == 4 and m.get('result') == {} for m in interim))
        self.assertTrue(any(m.get('id') == 2 and 'error' in m for m in interim))
        release.set()
        server.pool.shutdown(wait=True)
        self.assertEqual(len(calls), 1)
        self.assertNotIn(3, [m.get('id') for m in self.messages(output)])

    def test_stdio_recovers_after_parse_error_and_rejects_batches_and_bad_ids(self):
        server, output = self.server()
        lines = [b'{bad}\n', b'[]\n', b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n',
                 json.dumps(request('ping', 9)).encode() + b'\n']
        server.serve(io.BytesIO(b''.join(lines)))
        messages = self.messages(output)
        self.assertEqual([m['error']['code'] for m in messages[:3]], [-32700, -32600, -32600])
        self.assertEqual(messages[-1], dict(jsonrpc='2.0', id=9, result={}))

    def test_cli_subprocess_has_fixed_config_workspace_and_no_shell(self):
        runner = mcp.CLIRunner('profile.json', '.', 12)
        response = dict(schema=1, ok=True, action='connect', result=dict(connected=True))
        with mock.patch.object(mcp.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(response).encode(), b'private diagnostics')) as run:
            self.assertEqual(runner(dict(schema=1, action='connect', profile='lab', params={})), response)
        args, kwargs = run.call_args
        self.assertEqual(args[0][-2:], ['--config', runner.config])
        self.assertEqual(kwargs['cwd'], runner.workspace)
        self.assertNotIn('shell', kwargs)
        self.assertEqual(json.loads(kwargs['input'])['profile'], 'lab')

    def test_timeout_or_malformed_write_result_is_uncertain_and_sanitized(self):
        runner = mcp.CLIRunner('profile.json', '.')
        for outcome in (subprocess.TimeoutExpired(['secret'], 1), subprocess.CompletedProcess([], 0, b'secret', b'secret')):
            with mock.patch.object(mcp.subprocess, 'run', **({'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome})):
                for action in ('users.apply','users.copy.apply','changes.commit'):
                    result = runner(dict(action=action))
                    self.assertEqual(result['error']['code'], 'outcome_unknown')
                    self.assertNotIn('secret', json.dumps(result))

    def test_actual_entrypoint_stdout_is_only_jsonrpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            config.write_text('{"schema":1,"repositories":{}}', encoding='utf-8')
            messages = [request('initialize', protocolVersion=mcp.PROTOCOL, capabilities={}, clientInfo={}),
                        dict(jsonrpc='2.0', method='notifications/initialized'), request('tools/list', 2)]
            done = subprocess.run([sys.executable, str(ROOT / 'tools/crs_mcp.py'), '--config', str(config), '--workspace', tmp],
                                  input=b''.join(json.dumps(m).encode() + b'\n' for m in messages),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            self.assertEqual(done.returncode, 0, done.stderr)
            results = [json.loads(line) for line in done.stdout.splitlines()]
            self.assertEqual(len(results), 2)
            self.assertEqual(results[0]['result']['serverInfo'], dict(name='crs-tools', version='0.1.0'))
            self.assertEqual(len(results[-1]['result']['tools']), len(mcp.tool_definitions()))
            self.assertEqual(done.stderr, b'')

    def test_real_cli_validation_errors_survive_the_adapter(self):
        # No config/server is necessary: validation fails before opening them.
        response = mcp.CLIRunner('missing.json', ROOT)(dict(schema=1, action='users.apply', profile='lab',
                                                         params=dict(operation='create', name='bot', password_env='UNSET')))
        self.assertEqual(response['action'], 'users.apply')
        self.assertEqual(response['error']['code'], 'invalid_request')
        self.assertIn('execute', response['error']['message'])

    def test_workspace_sync_is_read_only_over_tcp(self):
        from test_label_write import history_response
        from crs_tools.workspace.git_repository import Git
        depot = str(uuid.uuid4())
        root = history_response([42], {})
        next(root.iter('{'+CRS_NS+'}versionID')).set('value', VERSION)
        replies = {AUTH: (200, crs_reply(f'<crs:info><crs:info><crs:depotID value="{depot}"/>'
                                        '</crs:info></crs:info>')),
                   LATEST: (200, crs_reply(f'<crs:verID value="{VERSION}"/>')),
                   'DevDepot_devDepotVersions': (200, ET.tostring(root, encoding='utf-8'))}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            settings = json.loads(cfg.read_bytes())
            settings['environments'] = dict(review=dict(configuration='lab', extensions={}, git_directory='xml.git'))
            cfg.write_text(json.dumps(settings), encoding='utf-8')
            git = Git(Path(tmp) / 'xml.git', 'storage/review')
            git.initialize()
            tool = mcp.tool_definitions()['crs_workspace_sync']
            self.assertFalse(tool['annotations']['readOnlyHint'])
            self.assertEqual(tool['inputSchema']['properties']['dry_run'], dict(type='boolean', default=True))
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            server.receive(request('tools/call', 2, name='crs_workspace_sync',
                                   arguments=dict(profile='review', dry_run=True)))
            server.pool.shutdown(wait=True)
            reply = self.messages(output)[-1]['result']['structuredContent']
            self.assertTrue(reply['ok'], reply)
            self.assertEqual(reply['result']['counts'], dict(initialize=1))
            self.assertEqual(reply['result']['commit_mode'], 'per_revision')
            for name in ('crs_workspace_init', 'crs_workspace_sync'):
                schema = mcp.tool_definitions()[name]['inputSchema']['properties']
                self.assertEqual(schema['commit_mode']['enum'], ['per_revision', 'combined'])
            self.assertEqual(reply['result']['components'][0]['number'], 42)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            server.receive(request('tools/call', 3, name='crs_workspace_status',
                                   arguments=dict(profile='review', check_remote=True)))
            server.pool.shutdown(wait=True)
            status = self.messages(output)[-1]['result']['structuredContent']
            self.assertTrue(status['ok'], status)
            self.assertEqual(status['result']['server']['status'], 'needs_sync')
            self.assertEqual(status['result']['server']['components'][0]['number'], 42)
            self.assertIsNotNone(status['result']['server']['checked_at'])
            self.assertIsNone(git.head())
            self.assertEqual({call.get('name') for _, call, _ in seen}, {AUTH, LATEST, 'DevDepot_devDepotVersions'})

    def test_mcp_connect_uses_python_over_http_and_tcp_with_empty_password(self):
        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   LATEST: (200, crs_reply(f'<crs:verID value="{VERSION.upper()}"/>'))}
        for scheme in ('http', 'tcp'):
            with self.subTest(scheme=scheme), tempfile.TemporaryDirectory() as tmp, \
                    repository_socket(scheme, replies) as (url, seen), \
                    mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
                cfg = connection_config(Path(tmp), url)
                server, output = self.server(mcp.CLIRunner(cfg, tmp))
                start(server)
                server.receive(request('tools/call', 2, name='crs_connect', arguments=dict(profile='lab')))
                server.pool.shutdown(wait=True)
                result = self.messages(output)[-1]['result']
                self.assertFalse(result['isError'], result)
                self.assertEqual(result['structuredContent'], dict(schema=1, ok=True, action='connect',
                    result=dict(connected=True, repository_version=VERSION, platform='8.5.1.1529')))
                self.assertEqual([call.get('name') for _, call, _ in seen], [AUTH, LATEST])
                for path, call, marker in seen:
                    self.assertEqual(path, '/' if scheme == 'tcp' else '/repo/repo.1ccr/Lab')
                    self.assertEqual(marker, bytes.fromhex('6653b2a6') if scheme == 'tcp' else None)
                    self.assertEqual(call.get('alias'), 'Nested/Lab' if scheme == 'tcp' else 'maincr')
                    self.assertEqual(call.get('version'), '8.5.1.1529')
                    self.assertEqual(call.find(f'{{{CRS_NS}}}auth').attrib,
                                     dict(user='Сергей & "Тест"', password='d41d8cd98f00b204e9800998ecf8427e'))
                self.assertIsNone(seen[0][1].find(f'{{{CRS_NS}}}bind'))
                uuid.UUID(seen[1][1].find(f'{{{CRS_NS}}}bind').get('bindID'))

    def test_history_uses_the_python_cli_over_http_and_tcp(self):
        from test_label_write import USER, history_response
        from test_object_changes_api import objects

        renamed, removed, added, transient = (str(uuid.UUID(int=i)) for i in range(1, 5))
        rows = {40: [(renamed, 'Old', 40, False), (removed, 'Removed', 40, False)],
                41: [(transient, 'Temporary', 41, False)],
                42: [(renamed, 'New', 42, False), (removed, 'Removed', 42, True),
                     (added, 'Added', 42, False), (transient, 'Temporary', 42, True)]}
        q = '{' + CRS_NS + '}'

        def versions(call):
            filters = call.find(q+'params/'+q+'filter')
            root = history_response([42, 40, 41], {40: ('#Release', 'old'), 42: ('#release', 'new')},
                                    filters.find(q+'onlyLabels').get('value') == 'true')
            for entry in root.find(q+'versions'):
                info = entry.find(q+'second/'+q+'info')
                day = int(info.find(q+'verNum').get('value')) - 37
                info.find(q+'date').set('value', f'2026-11-0{day}T23:59:59')
                info.find(q+'code').set('value', 'Release-1' if day != 4 else '')
                ET.SubElement(info, q+'file').text = 'Do not expose native payload'
            return 200, ET.tostring(root, encoding='utf-8')

        users = crs_reply(f'<crs:users><crs:value><crs:first value="{USER}"/><crs:second>'
                          f'<crs:removed value="true"/><crs:info><crs:id value="{USER}"/>'
                          '<crs:name value="Test Author"/><crs:rights value="1"/>'
                          '<crs:password value="removed user digest"/></crs:info>'
                          '</crs:second></crs:value></crs:users>')
        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   'DevDepot_devObjectsStatistic': (200, users),
                   'DevDepot_devDepotVersions': versions,
                   'DevDepot_versionObjects': lambda call: (200, objects(rows[int(
                       call.find(q+'params/'+q+'verNum').get('value'))]))}
        for scheme in ('http', 'tcp'):
            with self.subTest(scheme=scheme), tempfile.TemporaryDirectory() as tmp, \
                    repository_socket(scheme, replies) as (url, seen), \
                    mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
                cfg = connection_config(Path(tmp), url)
                server, output = self.server(mcp.CLIRunner(cfg, tmp))
                start(server)
                calls = [(2, 'versions', dict(user='test author', label='#RELEASE', date_from='2026-11-03',
                                              date_to='2026-11-05', limit=1)),
                         (3, 'labels', dict(version=40, label='#release')),
                         (4, 'object', dict(object_id=removed, from_version=41, to_version=42)),
                         (5, 'compare', dict(before_version=40, after_version=42)),
                         (6, 'compare', dict(before_version=42, after_version=40)),
                         (7, 'versions', dict(user='test author', label='#release', date_from='2026-11-03',
                                              date_to='2026-11-05', from_version=40, to_version=42,
                                              object_id=removed, config_version='Release-1', limit=1)),
                         (8, 'versions', dict(from_version=40, to_version=42, object_id=removed,
                                              config_version='Release-1', limit=1, offset=1)),
                         (9, 'versions', dict(config_version='')),
                         (10, 'versions', dict(object_id=added, config_version='release-1'))]
                for request_id, name, args in calls:
                    if request_id == 7:
                        server.pool.submit(lambda: None).result(timeout=30)
                    tool = 'crs_history_' + name
                    self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])
                    server.receive(request('tools/call', request_id, name=tool, arguments=dict(args, profile='lab')))
                server.pool.shutdown(wait=True)
                results = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
                self.assertEqual(set(results), set(range(2, 11)))
                self.assertTrue(all(result['ok'] for result in results.values()), results)
                results = {key: value['result'] for key, value in results.items()}
                self.assertEqual(results[2]['total'], 2)
                self.assertEqual(results[2]['next_offset'], 1)
                self.assertEqual([row['number'] for row in results[2]['versions']], [42])
                self.assertNotIn('file', results[2]['versions'][0])
                self.assertNotIn('removed user digest', json.dumps(results))
                self.assertEqual([row['number'] for row in results[3]['labels']], [40])
                self.assertEqual([row['repository_version'] for row in results[4]['changes']], [42])
                self.assertEqual(results[4]['changes'][0]['repository_version_id'], results[2]['versions'][0]['id'])
                self.assertTrue(results[4]['changes'][0]['object']['deleted'])
                self.assertEqual(results[5]['after_version_id'], results[2]['versions'][0]['id'])
                forward, reverse = [{row['object_id']: row for row in results[key]['changes']} for key in (5, 6)]
                self.assertEqual({key: row['action'] for key, row in forward.items()},
                                 {renamed: 'modified', removed: 'removed', added: 'added'})
                self.assertEqual({key: row['action'] for key, row in reverse.items()},
                                 {renamed: 'modified', removed: 'added', added: 'removed'})
                self.assertEqual(forward[renamed]['fields'], [dict(field='name', before='Old', after='New')])
                self.assertEqual(forward[removed]['after'], None)
                self.assertEqual(results[7]['total'], 2)
                self.assertEqual(results[7]['next_offset'], 1)
                self.assertEqual([row['number'] for row in results[7]['versions']], [42])
                self.assertEqual(results[8]['total'], 2)
                self.assertIsNone(results[8]['next_offset'])
                self.assertEqual([row['number'] for row in results[8]['versions']], [40])
                self.assertEqual([row['number'] for row in results[9]['versions']], [41])
                self.assertEqual(results[10]['total'], 0)
                self.assertEqual({call.get('name') for _, call, _ in seen}, set(replies))

    def test_history_names_share_authenticated_root_and_one_statistics_request(self):
        from test_label_write import USER, history_response
        from crs_tools.repository.repository_user_rpc import STATISTICS
        q = '{' + CRS_NS + '}'
        root, depot = str(uuid.uuid4()), str(uuid.uuid4())
        replies = {
            AUTH: (200, crs_reply(f'<crs:info><crs:info><crs:depotID value="{depot}"/>'
                                  f'<crs:rootID value="{root}"/></crs:info></crs:info>')),
            'DevDepot_devDepotVersions': (200, ET.tostring(history_response([42], {}))),
            STATISTICS: (200, crs_reply(f'<crs:users><crs:value><crs:first value="{USER}"/><crs:second>'
                                        f'<crs:removed value="true"/><crs:info><crs:id value="{USER}"/>'
                                        '<crs:name value="Former"/><crs:rights value="1"/>'
                                        '<crs:password value="sensitive"/></crs:info>'
                                        '</crs:second></crs:value></crs:users>'))}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('http', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            cfg.write_text(cfg.read_text(encoding='utf-8').replace('8.5.1.1529','8.3.27.1936'), encoding='utf-8')
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            for i, args in enumerate([dict(user='former', include_user_names=True),
                                      dict(include_user_names=True), dict(user=USER),
                                      dict(include_user_names=True, offset=10)], 2):
                server.receive(request('tools/call', i, name='crs_history_versions', arguments=dict(profile='lab', **args)))
            server.pool.shutdown(wait=True)
            results = {r['id']: r['result']['structuredContent'] for r in self.messages(output)[1:]}
            self.assertTrue(all(v['ok'] for v in results.values()), results)
            self.assertNotIn('sensitive', str(results))
            for i in [2,3]:
                row = results[i]['result']['versions'][0]
                self.assertEqual((row['user'], row['user_name']), (USER, 'Former'))
            self.assertNotIn('user_name', results[4]['result']['versions'][0])
            self.assertEqual(results[5]['result']['versions'], [])
            self.assertEqual(sum(call.get('name') == AUTH for _, call, _ in seen), 4)
            stats = [call.find(q+'params') for _, call, _ in seen if call.get('name') == STATISTICS]
            self.assertEqual(len(stats), 2)
            for params in stats:
                self.assertEqual([x.get('value') for x in params.findall(q+'objRefs/'+q+'value')], [root])
                self.assertEqual(params.find(q+'removed').get('value'), 'true')

    def test_version_object_filter_rejects_replaced_candidate_history(self):
        from test_label_write import history_response
        from test_object_changes_api import objects

        oid = str(uuid.UUID(int=81))
        q = '{' + CRS_NS + '}'
        replaced = False

        def versions(_):
            root = history_response([42, 40], {})
            version = root.find(f'{q}versions/{q}value/{q}second/{q}info/{q}versionID')
            version.set('value', str(uuid.UUID(int=43 if replaced else 42)))
            return 200, ET.tostring(root, encoding='utf-8')

        def descriptors(call):
            nonlocal replaced
            number = call.find(f'{q}params/{q}verNum').get('value')
            self.assertEqual(number, '42')
            replaced = True
            return 200, objects([(oid, 'Deleted', 42, True)])

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   'DevDepot_devDepotVersions': versions,
                   'DevDepot_versionObjects': descriptors}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            server, output = self.server(mcp.CLIRunner(connection_config(Path(tmp), url), tmp))
            start(server)
            server.receive(request('tools/call', 2, name='crs_history_versions',
                                   arguments=dict(profile='lab', object_id=oid, from_version=42)))
            server.pool.shutdown(wait=True)
            response = self.messages(output)[-1]['result']['structuredContent']
            self.assertFalse(response['ok'])
            self.assertEqual(response['error']['code'], 'history_changed')
            self.assertNotIn('result', response)
            native_calls = [call.get('name') for _, call, _ in seen if call.get('name') != AUTH]
            self.assertEqual(native_calls, ['DevDepot_devDepotVersions', 'DevDepot_versionObjects',
                                            'DevDepot_devDepotVersions'])

    def test_history_rejects_invalid_dates_bounds_and_missing_endpoints(self):
        for action, args in (
                ('versions', dict(date_from='2026-02-29')),
                ('versions', dict(date_from='2026-12-01', date_to='2026-11-30')),
                ('versions', dict(from_version=43, to_version=42)),
                ('versions', dict(object_id='Catalog.Example')),
                ('versions', dict(config_version=1)),
                ('object', dict(object_id=VERSION, from_version=3, to_version=2)),
                ('labels', dict(version=True)),
                ('export_cf', dict(version=42, output_file='archive.cf', expected_version_id='wrong')),
                ('compare', dict(before_version=42)),
                ('compare', dict(before_version=42, after_version=43, content='bsl')),
                ('compare_object', dict(object_id=VERSION, before_version=42)),
                ('compare_object', dict(object_id=VERSION, before_version=42, after_version=43, format='bsl'))):
            with self.subTest(action=action, args=args), self.assertRaises(agent_cli.CLIError):
                agent_cli.validate(dict(schema=1, action='history.' + action, profile='lab', params=args))

    def test_compare_historical_object_reads_only_selected_snapshots(self):
        self._compare_historical_object(False)

    def test_native_bsl_container_diff_has_no_extra_calls(self):
        self._compare_historical_object(True)

    def _compare_historical_object(self, wrapped):
        from test_module_commit import native_module
        from test_label_write import history_response
        from test_repository_cache import CHILD, ROOT as root_id, OLD, NEW, OTHER, docs, snapshot, snapshot_descriptor
        from test_repository_objects import Fixture, element
        from crs_tools.repository.repository_objects import FIELDS
        from crs_tools.formats import native_metadata as native

        q = '{' + CRS_NS + '}'
        base = Fixture('success')
        stream = CHILD + '.0'
        unselected = str(uuid.UUID('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'))
        first = docs(CHILD, root_id, OLD, streams={stream: OLD})
        changed = docs(CHILD, root_id, NEW, streams={stream: NEW})
        changed[0][5] = changed[0][6] = native.atom(3)

        def versions(_):
            root = history_response([4, 2, 1, 3], {})
            for entry in root.find(q+'versions'):
                number = int(entry.find(q+'first').get('value'))
                entry.find(f'{q}second/{q}info/{q}versionID').set('value', str(uuid.UUID(int=number)))
            return 200, ET.tostring(root, encoding='utf-8')

        def descriptors(call):
            number = int(call.find(f'{q}params/{q}verNum').get('value'))
            root = ET.Element(q+'call_return')
            group = element(root, 'objects')
            if number != 2:
                row = element(group, 'value')
                element(row, 'first', CHILD)
                info = element(element(row, 'second'), 'info')
                public = dict(snapshot_descriptor(CHILD, first if number == 1 else changed),
                              deleted='true' if number == 4 else 'false')
                for key, name in FIELDS.items():
                    element(info, key, public[name])
                if number == 3:
                    extra = copy.deepcopy(row)
                    extra.find(q+'first').set('value', unselected)
                    extra.find(f'{q}second/{q}info/{q}id').set('value', unselected)
                    group.append(extra)
            return 200, ET.tostring(root, encoding='utf-8')

        reads = []

        def read_snapshot(call):
            params = call.find(q+'params')
            entry = params.find(f'{q}changes/{q}value')
            self.assertEqual(entry.find(q+'first').get('value'), CHILD)
            change = entry.find(q+'second')
            number = int(change.find(f'{q}_super/{q}verNum').get('value'))
            self.assertIn(number, (1, 3))
            selected = change.findall(f'{q}externals/{q}value')
            self.assertEqual([item.find(q+'first').get('value') for item in selected], [stream] if selected else [])
            reads.append((number, bool(selected)))
            source = 'old\n' if number == 1 else 'new\n'
            payload = {stream: native_module(source) if wrapped else source.encode()} if selected else {}
            packed = snapshot(CHILD, first if number == 1 else changed, b'Body', payload)
            return 200, crs_reply(f'<crs:snapshots><crs:data>{packed}</crs:data></crs:snapshots>')

        replies = {AUTH: base.reply, LATEST: base.reply, 'DevDepot_devDepotVersions': versions,
                   'DevDepot_versionObjects': descriptors, 'DevDepot_updateObjects': read_snapshot}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            tool = 'crs_history_compare_object'
            self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])
            for request_id, (before, after, oid) in enumerate(
                    [(2, 3, CHILD), (1, 2, CHILD), (4, 1, CHILD), (1, 4, CHILD), (1, 3, OTHER), (99, 2, CHILD)], 2):
                server.receive(request('tools/call', request_id, name=tool, arguments=dict(
                    profile='lab', object_id=oid, before_version=before, after_version=after, format='native')))
            server.receive(request('tools/call', 8, name='crs_history_compare', arguments=dict(
                profile='lab', before_version=3, after_version=2, content='native', limit=1)))
            server.pool.shutdown(wait=True)
            results = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(all(results[idx]['ok'] for idx in range(2, 7)), results)
            self.assertFalse(results[7]['ok'], results[7])
            changed, same, added, removed, absent = [results[idx]['result'] for idx in range(2, 7)]
            self.assertEqual(changed['before']['id'], str(uuid.UUID(int=2)))
            self.assertEqual(changed['before']['object']['version'], 1)
            self.assertEqual(changed['after']['object']['version'], 3)
            self.assertEqual(changed['action'], 'modified')
            row, = changed['streams']
            self.assertEqual(row['name'], stream)
            if wrapped:
                self.assertEqual(row['before']['format'], 'binary')
                self.assertEqual(row['bsl']['status'], 'available')
                self.assertIn('-old\n+new\n', row['bsl']['diff'])
            else:
                self.assertIn('-old\n+new\n', row['diff'])
            self.assertEqual(set(row['before']), {'format', 'size', 'sha256'})
            self.assertEqual([item['action'] for item in (same, added, removed, absent)],
                             ['unchanged', 'added', 'removed', 'absent'])
            self.assertIsNone(added['before']['object'])
            self.assertIsNone(removed['after']['object'])
            self.assertEqual(same['streams'], absent['streams'])
            self.assertTrue(results[8]['ok'], results[8])
            page = results[8]['result']
            self.assertEqual((page['total'], page['next_offset']), (2, 1))
            self.assertEqual(page['before_version_id'], str(uuid.UUID(int=3)))
            self.assertEqual(page['after_version_id'], str(uuid.UUID(int=2)))
            compared, = page['changes']
            self.assertEqual(compared['object_id'], CHILD)
            reverse = compared['content']['streams'][0]
            self.assertIn('-new\n+old\n', (reverse['bsl'] if wrapped else reverse)['diff'])
            self.assertEqual(reads, [(number, selected) for number in (1, 3, 1, 1, 3, 1)
                                     for selected in (False, True)])

    def test_history_reads_reject_replacement_and_allow_appends_above_observed_range(self):
        from test_label_write import history_response
        from test_object_changes_api import objects

        oid = str(uuid.UUID(int=81))
        q = '{' + CRS_NS + '}'
        changed = False
        replacement = True

        def versions(_):
            numbers = [42, 40] if replacement or not changed else [44, 42, 40]
            root = history_response(numbers, {})
            for entry in root.find(q+'versions'):
                number = int(entry.find(q+'first').get('value'))
                entry.find(f'{q}second/{q}info/{q}versionID').set('value',
                    str(uuid.UUID(int=43 if number == 42 and changed and replacement else number)))
            return 200, ET.tostring(root, encoding='utf-8')

        def descriptors(call):
            nonlocal changed
            changed = True
            return 200, objects([(oid, 'Same body', 40, False)])

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   'DevDepot_devDepotVersions': versions, 'DevDepot_versionObjects': descriptors}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('http', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            runner = mcp.CLIRunner(connection_config(Path(tmp), url), tmp)
            endpoints = dict(before_version=40, after_version=42)
            cases = [('object', dict(object_id=oid)), ('compare', endpoints),
                     ('compare', dict(endpoints, content='native', offset=1)),
                     ('compare_object', dict(endpoints, object_id=oid, format='native'))]
            for replacement in (True, False):
                for action, args in cases:
                    with self.subTest(replacement=replacement, action=action, args=args):
                        changed = False
                        seen.clear()
                        server, output = self.server(runner)
                        start(server)
                        server.receive(request('tools/call', 2, name='crs_history_'+action,
                                               arguments=dict(args, profile='lab')))
                        server.pool.shutdown(wait=True)
                        response = self.messages(output)[-1]['result']['structuredContent']
                        if replacement:
                            self.assertFalse(response['ok'], response)
                            self.assertEqual(response['error']['code'], 'history_changed')
                            self.assertNotIn('result', response)
                        else:
                            self.assertTrue(response['ok'], response)
                            if action == 'object':
                                self.assertEqual([row['repository_version'] for row in response['result']['changes']],
                                                 [42, 40])
                        self.assertEqual([call.get('name') for _, call, _ in seen if call.get('name') != AUTH],
                                         ['DevDepot_devDepotVersions', 'DevDepot_versionObjects',
                                          'DevDepot_versionObjects', 'DevDepot_devDepotVersions'])
                        self.assertEqual({call.get('name') for _, call, _ in seen}, set(replies))

    def test_existing_version_label_requires_fresh_approval_and_never_retries(self):
        from test_label_write import history_response

        q = '{' + CRS_NS + '}'
        write = 'DevDepot_createVersionLabel'
        remove = 'DevDepot_removeVersionLabel'
        for scheme in ('http', 'tcp'):
            labels = {43: ('#Other', 'Unchanged')}
            depot_id = str(uuid.UUID(int=10))
            version_id = str(uuid.UUID(int=11))
            reject_reply = False

            def depot(_):
                return 200, crs_reply(f'<crs:info><crs:info><crs:depotID value="{depot_id}"/>'
                                      '</crs:info></crs:info>')

            def versions(call):
                only_labels = call.find(f'{q}params/{q}filter/{q}onlyLabels').get('value') == 'true'
                root = history_response([42, 43], labels, only_labels)
                for entry in root.find(q+'versions'):
                    if entry.find(q+'first').get('value') == '42':
                        entry.find(f'{q}second/{q}info/{q}versionID').set('value', version_id)
                return 200, ET.tostring(root, encoding='utf-8')

            def create(call):
                params = call.find(q+'params')
                label = params.find(q+'label')
                self.assertEqual(params.find(q+'verNum').get('value'), '42')
                self.assertEqual(label.find(q+'verNum').get('value'), '42')
                labels[42] = label.find(q+'name').get('value'), label.find(q+'comment').text or ''
                if reject_reply:
                    return 200, b'<broken'
                return 200, crs_reply('<crs:ok value="true"/>')

            def delete(call):
                params = call.find(q+'params')
                self.assertEqual([(node.tag, node.get('value')) for node in params], [(q+'verNum', '42')])
                del labels[42]
                if scheme == 'tcp':
                    return 200, b'<broken'
                return 200, crs_reply('<crs:ok value="true"/>')

            replies = {AUTH: depot, 'DevDepot_devDepotVersions': versions, write: create, remove: delete}
            with self.subTest(scheme=scheme), tempfile.TemporaryDirectory() as tmp, \
                    repository_socket(scheme, replies) as (url, seen), \
                    mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
                cfg = connection_config(Path(tmp), url)
                server, output = self.server(mcp.CLIRunner(cfg, tmp), configuration_writes=True)
                start(server)
                args = dict(profile='lab', version=42, name='#Release<&あ', comment='Первый\nВторой & "тест"')

                def call(action, **extra):
                    arguments = dict(args, **extra)
                    if extra.get('operation') == 'delete' and 'comment' not in extra:
                        arguments.pop('comment')
                    server.receive(request('tools/call', len(self.messages(output))+1,
                                           name='crs_history_'+action, arguments=arguments))
                    server.pool.submit(lambda: None).result(timeout=12)
                    return self.messages(output)[-1]['result']['structuredContent']

                result = call('label_plan')
                self.assertTrue(result['ok'], result)
                review = result['result']
                self.assertEqual(review['plan']['target']['repository_id'], depot_id)
                self.assertEqual(review['plan']['version']['id'], version_id)
                self.assertNotIn('file', review['plan']['version'])
                self.assertEqual(review['plan']['before'], [])
                approval = dict(execute=True, approved_plan_sha256=review['plan_sha256'])

                version_id = str(uuid.UUID(int=20))
                self.assertEqual(call('label_apply', **approval)['error']['code'], 'conflict')
                version_id = review['plan']['version']['id']
                labels[42] = ('#Concurrent', 'Someone else')
                self.assertEqual(call('label_apply', **approval)['error']['code'], 'conflict')
                self.assertEqual(call('label_plan')['error']['code'], 'label_conflict')
                del labels[42]
                self.assertNotIn(write, [rpc.get('name') for _, rpc, _ in seen])

                reject_reply = scheme == 'tcp'
                result = call('label_apply', **approval)
                if reject_reply:
                    self.assertEqual(result['error']['code'], 'outcome_unknown')
                else:
                    self.assertTrue(result['ok'], result)
                    self.assertTrue(result['result']['executed'])
                    self.assertEqual(result['result']['label']['comment'], args['comment'])
                self.assertEqual(labels[42], (args['name'], args['comment']))
                self.assertEqual(labels[43], ('#Other', 'Unchanged'))
                same = call('label_plan')['result']
                self.assertEqual(same['plan']['operation'], 'noop')
                result = call('label_apply', execute=True, approved_plan_sha256=same['plan_sha256'])
                self.assertTrue(result['ok'], result)
                self.assertFalse(result['result']['executed'])
                self.assertEqual([rpc.get('name') for _, rpc, _ in seen].count(write), 1)

                replacement = dict(operation='replace', name='#Revised', comment='Обновлено')
                review = call('label_plan', **replacement)['result']
                self.assertEqual(review['plan']['operation'], 'replace')
                self.assertEqual(review['plan']['before'][0]['name'], args['name'])
                reject_reply = False
                result = call('label_apply', **replacement, execute=True, approved_plan_sha256=review['plan_sha256'])
                self.assertTrue(result['ok'], result)
                self.assertTrue(result['result']['executed'])
                self.assertEqual(labels[42], ('#Revised', 'Обновлено'))
                self.assertEqual(labels[43], ('#Other', 'Unchanged'))
                self.assertEqual([rpc.get('name') for _, rpc, _ in seen].count(write), 2)

                deletion = dict(operation='delete', name='#Revised')
                self.assertEqual(call('label_plan', operation='delete')['error']['code'], 'label_conflict')
                self.assertEqual(call('label_plan', **deletion, comment='Unexpected')['error']['code'],
                                 'invalid_request')
                result = call('label_plan', **deletion)
                self.assertTrue(result['ok'], result)
                review = result['result']
                self.assertEqual(review['plan']['operation'], 'delete')
                self.assertEqual(review['plan']['before'][0]['name'], '#Revised')
                self.assertIsNone(review['plan']['after'])
                approval = dict(execute=True, approved_plan_sha256=review['plan_sha256'])
                labels[42] = ('#Revised', 'A different comment')
                self.assertEqual(call('label_apply', **deletion, **approval)['error']['code'], 'conflict')
                self.assertNotIn(remove, [rpc.get('name') for _, rpc, _ in seen])
                labels[42] = ('#Revised', 'Обновлено')
                result = call('label_apply', **deletion, **approval)
                if scheme == 'tcp':
                    self.assertEqual(result['error']['code'], 'outcome_unknown')
                else:
                    self.assertTrue(result['ok'], result)
                    self.assertTrue(result['result']['executed'])
                    self.assertIsNone(result['result']['label'])
                self.assertNotIn(42, labels)
                self.assertEqual(labels[43], ('#Other', 'Unchanged'))
                self.assertEqual(call('label_apply', **deletion, **approval)['error']['code'], 'conflict')
                self.assertEqual([rpc.get('name') for _, rpc, _ in seen].count(remove), 1)

    def test_administration_history_preview_pages_actual_versions_without_writes(self):
        from test_label_write import history_response

        q = '{' + CRS_NS + '}'
        depot_id = str(uuid.UUID(int=70))
        labels = {12: ('#Release', 'Original')}
        numbers = [17, 10, 12]

        def versions(call):
            self.assertEqual(call.find(f'{q}params/{q}filter/{q}onlyLabels').get('value'), 'false')
            root = history_response(numbers, labels)
            for entry in root.find(q+'versions'):
                number = int(entry.find(q+'first').get('value'))
                info = entry.find(f'{q}second/{q}info')
                info.find(q+'versionID').set('value', str(uuid.UUID(int=number)))
                ET.SubElement(info, q+'file').text = 'Private native payload'
            return 200, ET.tostring(root, encoding='utf-8')

        replies = {AUTH: (200, crs_reply(f'<crs:info><crs:info><crs:depotID value="{depot_id}"/>'
                                        '</crs:info></crs:info>')),
                   'DevDepot_devDepotVersions': versions}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            config = connection_config(Path(tmp), url)
            settings = json.loads(config.read_text(encoding='utf-8'))
            settings['repositories']['same_repository'] = settings['repositories']['lab']
            config.write_text(json.dumps(settings), encoding='utf-8')
            server, output = self.server(mcp.CLIRunner(config, tmp))
            start(server)
            tool = 'crs_history_maintenance_preview'
            self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])

            def preview(profile='lab', **args):
                server.receive(request('tools/call', len(self.messages(output))+1, name=tool,
                                       arguments=dict(args, profile=profile)))
                server.pool.submit(lambda: None).result(timeout=12)
                return self.messages(output)[-1]['result']['structuredContent']

            rollback = preview(operation='rollback', version=10)['result']
            self.assertEqual([r['number'] for r in rollback['affected_versions']], [12, 17])
            self.assertEqual(rollback['affected_labeled_versions'], 1)
            self.assertEqual(rollback['repository_id'], depot_id)
            self.assertEqual(rollback['target'],
                dict(profile='lab', url=url, repository='Nested/Lab', repository_id=depot_id,
                     platform='8.5.1.1529', username=settings['repositories']['lab']['username']))
            other_profile = preview(profile='same_repository', operation='rollback', version=10)['result']
            self.assertEqual(other_profile['target'], dict(rollback['target'], profile='same_repository'))
            self.assertEqual(other_profile['affected_versions'], rollback['affected_versions'])
            self.assertNotEqual(other_profile['snapshot_sha256'], rollback['snapshot_sha256'])
            self.assertEqual(rollback['latest_version']['number'], 17)
            version_10 = dict(number=10, id=str(uuid.UUID(int=10)))
            version_17 = dict(number=17, id=str(uuid.UUID(int=17)))
            self.assertEqual(rollback['effect'], dict(no_op=False, first_version=version_10,
                latest_version=version_10, remaining_versions=1, replacement_versions=0))
            self.assertNotIn('Private native payload', json.dumps(rollback))
            truncate = preview(operation='truncate', version=17)['result']
            self.assertEqual([r['number'] for r in truncate['affected_versions']], [10, 12])
            self.assertEqual(truncate['effect'], dict(no_op=False, first_version=version_17,
                latest_version=version_17, remaining_versions=1, replacement_versions=0))
            self.assertTrue(preview(operation='truncate', version=10)['result']['effect']['no_op'])
            merge = dict(operation='merge', from_version=10, to_version=17, limit=2)
            first = preview(**merge)['result']
            second = preview(**merge, offset=first['next_offset'])['result']
            self.assertEqual(first['total'], 3)
            self.assertEqual([r['number'] for r in first['selected_versions']], [10, 17])
            self.assertEqual([r['number'] for r in second['affected_versions']], [17])
            self.assertEqual(first['affected_versions'][1]['labels'][0]['name'], '#Release')
            self.assertEqual(first['snapshot_sha256'], second['snapshot_sha256'])
            self.assertEqual(first['effect'], dict(no_op=False, first_version=None,
                latest_version=None, remaining_versions=1, replacement_versions=1))
            self.assertEqual(first['effect'], second['effect'])
            self.assertEqual(preview(operation='merge', from_version=10, to_version=12)['result']['effect'],
                             dict(no_op=False, first_version=None, latest_version=version_17,
                                  remaining_versions=2, replacement_versions=1))
            self.assertEqual(preview(operation='merge', from_version=12, to_version=17)['result']['effect'],
                             dict(no_op=False, first_version=version_10, latest_version=None,
                                  remaining_versions=2, replacement_versions=1))
            latest = preview(operation='rollback', version=17)['result']
            self.assertEqual(latest['effect'], dict(no_op=True, first_version=version_10,
                latest_version=version_17, remaining_versions=3, replacement_versions=0))
            labels[12] = ('#Changed', 'Later')
            self.assertNotEqual(first['snapshot_sha256'], preview(**merge)['result']['snapshot_sha256'])
            changed_latest = preview(operation='rollback', version=17)['result']
            self.assertEqual(changed_latest['total'], 0)
            self.assertNotEqual(latest['snapshot_sha256'], changed_latest['snapshot_sha256'])
            self.assertEqual(preview(operation='truncate', version=11)['error']['code'], 'version_not_found')
            numbers.append(12)
            self.assertEqual(preview(**merge)['error']['code'], 'invalid_history')
            observations = len(seen)
            self.assertFalse(preview(operation='merge', from_version=17, to_version=17)['ok'])
            self.assertFalse(preview(operation='rollback', version=10, to_version=17)['ok'])
            self.assertEqual(len(seen), observations)
            server.pool.shutdown(wait=True)
            self.assertEqual(set(call.get('name') for _, call, _ in seen), set(replies))

    def test_administration_release_preview_reads_capture_and_checks_again_after_sessions(self):
        oid, owner, other, binding, depot_id = (str(uuid.UUID(int=i)) for i in range(70, 75))
        q = '{' + CRS_NS + '}'
        observed_owner = owner
        change_on_sessions = False
        online = 'true'

        def statistics(_):
            return 200, crs_reply(f'<crs:statMap><crs:value><crs:first value="{oid}"/>'
                                  f'<crs:second><crs:verNum value="0"/><crs:revised value="true"/>'
                                  f'<crs:revisorID value="{observed_owner}"/>'
                                  '<crs:reviseDate value="2026-12-01T10:00:00"/>'
                                  '</crs:second></crs:value></crs:statMap>')

        def sessions(_):
            nonlocal observed_owner
            if change_on_sessions:
                observed_owner = other
            return 200, crs_reply(f'<crs:bindInfos><crs:value><crs:userID value="{owner}"/>'
                                  f'<crs:bindID value="{binding}"/><crs:online value="{online}"/>'
                                  '</crs:value></crs:bindInfos>')

        replies = {AUTH: (200, crs_reply(f'<crs:info><crs:info><crs:depotID value="{depot_id}"/>'
                                        '</crs:info></crs:info>')),
                   'DevDepot_devObjectsStatistic': statistics,
                   'DevDepot_bindInfos': sessions}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('http', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            config = connection_config(Path(tmp), url)
            settings = json.loads(config.read_text(encoding='utf-8'))
            server, output = self.server(mcp.CLIRunner(config, tmp))
            start(server)
            tool = 'crs_locks_release_preview'
            self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])

            def preview(object_id):
                server.receive(request('tools/call', len(self.messages(output))+1, name=tool,
                                       arguments=dict(object_id=object_id, profile='lab')))
                server.pool.submit(lambda: None).result(timeout=12)
                return self.messages(output)[-1]['result']['structuredContent']

            result = preview(oid)['result']
            self.assertEqual({key: value for key, value in result.items() if key != 'snapshot_sha256'},
                dict(repository_id=depot_id, active_sessions=1,
                target=dict(profile='lab', url=url, repository='maincr', repository_id=depot_id,
                            platform='8.5.1.1529', username=settings['repositories']['lab']['username']),
                capture=dict(object_id=oid, user_id=owner, version=0, captured_at='2026-12-01T10:00:00')))
            self.assertRegex(result['snapshot_sha256'], '[0-9a-f]{64}')
            self.assertEqual(result, preview(oid)['result'])
            username = settings['repositories']['lab']['username']
            settings['repositories']['lab']['username'] = 'another admin'
            config.write_text(json.dumps(settings), encoding='utf-8')
            other_account = preview(oid)['result']
            self.assertEqual(other_account['target'], dict(result['target'], username='another admin'))
            self.assertEqual(other_account['capture'], result['capture'])
            self.assertNotEqual(other_account['snapshot_sha256'], result['snapshot_sha256'])
            settings['repositories']['lab']['username'] = username
            config.write_text(json.dumps(settings), encoding='utf-8')
            online = 'false'
            offline = preview(oid)['result']
            self.assertEqual(offline['active_sessions'], 0)
            self.assertEqual(offline['capture'], result['capture'])
            self.assertNotEqual(offline['snapshot_sha256'], result['snapshot_sha256'])
            observed_owner = other
            other_capture = preview(oid)['result']
            self.assertEqual(other_capture['active_sessions'], 0)
            self.assertNotEqual(offline['snapshot_sha256'], other_capture['snapshot_sha256'])
            observed_owner = owner
            self.assertNotIn(binding, json.dumps(result))
            self.assertEqual(preview(other)['error']['code'], 'lock_not_found')
            change_on_sessions = True
            self.assertEqual(preview(oid)['error']['code'], 'lock_changed')
            server.pool.shutdown(wait=True)
            inspect_capture = [AUTH, AUTH, 'DevDepot_devObjectsStatistic']
            reread = ['DevDepot_bindInfos', 'DevDepot_devObjectsStatistic']
            self.assertEqual([call.get('name') for _, call, _ in seen],
                             (inspect_capture + reread) * 5 + inspect_capture + inspect_capture + reread)

    def test_list_locks_reads_only_statistics(self):
        first, second, unlocked, owner, other = (str(uuid.UUID(int=i)) for i in range(1, 6))
        q = '{' + CRS_NS + '}'

        def statistics(call):
            root = ET.Element(q+'call_return')
            stat_map = ET.SubElement(root, q+'statMap')
            for oid, user_id, held, number in ((unlocked, other, False, 7), (second, other, True, 9),
                                               (first, owner, True, 0)):
                entry = ET.SubElement(stat_map, q+'value')
                ET.SubElement(entry, q+'first', value=oid)
                info = ET.SubElement(entry, q+'second')
                for key, value in dict(verNum=str(number), revised=str(held).lower(), revisorID=user_id.upper(),
                                       reviseDate='2026-12-01T10:00:00').items():
                    ET.SubElement(info, q+key, value=value)
            self.assertEqual(len(call.find(q+'params/'+q+'objRefs')), 0)
            return 200, ET.tostring(root, encoding='utf-8')

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   'DevDepot_devObjectsStatistic': statistics}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            tool = 'crs_locks_list'
            self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])
            for index, args in enumerate((dict(limit=1), dict(user_id=owner), dict(object_id=unlocked)), 2):
                server.receive(request('tools/call', index, name=tool, arguments=dict(args, profile='lab')))
            server.pool.shutdown(wait=True)
            responses = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(all(result['ok'] for result in responses.values()), responses)
            results = {key: value['result'] for key, value in responses.items()}
            first_row = dict(object_id=first, user_id=owner, version=0, captured_at='2026-12-01T10:00:00')
            self.assertEqual(results[2], dict(locks=[first_row], total=2, offset=0, next_offset=1))
            self.assertEqual(results[3], dict(locks=[first_row], total=1, offset=0, next_offset=None))
            self.assertEqual(results[4], dict(locks=[], total=0, offset=0, next_offset=None))
            self.assertEqual([call.get('name') for _, call, _ in seen], list(replies) * 3)

    def test_list_sessions_groups_online_bindings_and_hides_internal_fields(self):
        first, second = (str(uuid.UUID(int=i)) for i in (1, 2))
        q = '{' + CRS_NS + '}'
        malformed = False

        def bind_infos(call):
            root = ET.Element(q+'call_return')
            bindings = ET.SubElement(root, q+'bindInfos')
            self.assertIsNone(call.find(q+'params/'+q+'self'))
            for index, (user_id, online) in enumerate(((second, 'false'), (first, '1'), (first, 'true'),
                                                        (first, '0')), 20):
                row = ET.SubElement(bindings, q+'value')
                ET.SubElement(row, q+'userID', value=user_id)
                ET.SubElement(row, q+'bindID', value=str(uuid.UUID(int=20 if malformed else index)))
                ET.SubElement(row, q+'bindString', value='Private connection details')
                ET.SubElement(row, q+'online', value=online)
            return 200, ET.tostring(root, encoding='utf-8')

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')), 'DevDepot_bindInfos': bind_infos}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            tool = 'crs_sessions_list'
            self.assertTrue(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])
            for index, args in enumerate(({}, dict(include_offline=True),
                                          dict(user_id=second, include_offline=True),
                                          dict(limit=1, include_offline=True)), 2):
                server.receive(request('tools/call', index, name=tool, arguments=dict(args, profile='lab')))
            server.pool.submit(lambda: None).result(timeout=12)
            malformed = True
            server.receive(request('tools/call', 6, name=tool, arguments=dict(profile='lab')))
            server.pool.shutdown(wait=True)
            results = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(all(results[index]['ok'] for index in (2, 3, 4, 5)), results)
            self.assertEqual(results[6]['error']['code'], 'backend_error')
            self.assertNotIn('Private connection details', json.dumps(results))
            self.assertNotIn(str(uuid.UUID(int=20)), json.dumps(results))
            first_row = dict(user_id=first, active_sessions=2, offline_sessions=0)
            second_row = dict(user_id=second, active_sessions=0, offline_sessions=1)
            self.assertEqual(results[2]['result']['sessions'], [first_row])
            self.assertEqual(results[3]['result']['sessions'], [dict(first_row, offline_sessions=1), second_row])
            self.assertEqual(results[4]['result']['sessions'], [second_row])
            self.assertEqual(results[5]['result']['next_offset'], 1)
            self.assertEqual([call.get('name') for _, call, _ in seen], list(replies) * 5)

    def test_owner_logins_filter_locks_and_sessions_before_paging(self):
        first, second, missing, object_id, other_object = (str(uuid.UUID(int=i)) for i in range(1, 6))
        q = '{' + CRS_NS + '}'
        stat = 'DevDepot_devObjectsStatistic'
        bind = 'DevDepot_bindInfos'

        def statistics(call):
            root = ET.Element(q+'call_return')
            if call.find(f'{q}params/{q}removed').get('value') == 'true':
                user_map = ET.SubElement(root, q+'users')
                for user_id, name, removed in ((first, 'Алиса', 'false'), (second, 'Борис', 'true')):
                    row = ET.SubElement(user_map, q+'value')
                    ET.SubElement(row, q+'first', value=user_id)
                    value = ET.SubElement(row, q+'second')
                    ET.SubElement(value, q+'removed', value=removed)
                    info = ET.SubElement(value, q+'info')
                    for key, text in dict(id=user_id, name=name, rights='7', password='private digest').items():
                        ET.SubElement(info, q+key, value=text)
            else:
                stat_map = ET.SubElement(root, q+'statMap')
                for oid, owner in ((object_id, first), (other_object, second)):
                    row = ET.SubElement(stat_map, q+'value')
                    ET.SubElement(row, q+'first', value=oid)
                    value = ET.SubElement(row, q+'second')
                    for key, text in dict(verNum='9', revised='true', revisorID=owner,
                                          reviseDate='2026-12-01T10:00:00').items():
                        ET.SubElement(value, q+key, value=text)
            return 200, ET.tostring(root, encoding='utf-8')

        def bindings(_):
            root = ET.Element(q+'call_return')
            group = ET.SubElement(root, q+'bindInfos')
            for index, owner in enumerate((first, second, missing), 20):
                row = ET.SubElement(group, q+'value')
                ET.SubElement(row, q+'userID', value=owner)
                ET.SubElement(row, q+'bindID', value=str(uuid.UUID(int=index)))
                ET.SubElement(row, q+'online', value='true')
            return 200, ET.tostring(root, encoding='utf-8')

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')), stat: statistics, bind: bindings}
        cases = [
            ('locks', dict(user_name='бОрИс', include_user_names=True, limit=1), [(second, 'Борис')], 1, 1),
            ('locks', dict(user_name='missing'), [], 0, 1),
            ('sessions', dict(user_name='АЛИСА', user_id=second), [], 0, 1),
            ('sessions', dict(user_name='АЛИСА', user_id=first, include_user_names=True), [(first, 'Алиса')], 1, 1),
            ('sessions', dict(include_user_names=True, offset=2, limit=1), [(missing, None)], 3, 1),
            ('sessions', dict(include_user_names=True, offset=3), [], 3, 0),
        ]
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            for index, (field, args, expected, total, lookups) in enumerate(cases, 2):
                with self.subTest(field=field, args=args):
                    start_seen = len(seen)
                    server.receive(request('tools/call', index, name='crs_'+field+'_list',
                                           arguments=dict(args, profile='lab')))
                    server.pool.submit(lambda: None).result(timeout=12)
                    response = self.messages(output)[-1]['result']['structuredContent']
                    self.assertTrue(response['ok'], response)
                    result = response['result']
                    self.assertEqual(result['total'], total)
                    self.assertIsNone(result['next_offset'])
                    self.assertEqual([(row['user_id'], row['user_name']) for row in result[field]], expected)
                    self.assertNotIn('private digest', json.dumps(result))
                    self.assertNotIn('rights', json.dumps(result))
                    methods = [call.get('name') for _, call, _ in seen[start_seen:]]
                    self.assertEqual(methods, [AUTH, stat if field == 'locks' else bind] + [stat] * lookups)

    def test_managed_form_module_read_returns_the_preparation_hash_without_a_compiler(self):
        from hashlib import sha256
        from test_module_commit import ModuleCommitTests
        from test_repository_cache import CHILD, OLD, NEW, snapshot
        from test_repository_objects import Fixture
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import module_commit
        from crs_tools.formats.native_metadata import atom

        model = ModuleCommitTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        _, native_form = model.managed_form_request()
        source = module_commit.snapshot_module_text(native_form, module_commit.FORM_MODULE_PATH)
        data = source.encode('utf-8')
        fixture = Fixture('success')
        fixture.child[0][2] = atom(metadata_identifiers.class_id('ChartOfCalculationTypesForm'))
        fixture.child[0][9] = atom('Products', True)
        methods = (AUTH, LATEST, 'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateObjects')

        def reply(call):
            status, response = fixture.reply(call)
            if call.get('name') == 'DevDepot_updateObjects' and fixture.snapshots[-1][3]:
                root = ET.fromstring(response)
                root.find(f'{{{CRS_NS}}}snapshots/{{{CRS_NS}}}data').text = snapshot(
                    CHILD, fixture.child, b'Object body', {fixture.stream: native_form})
                response = ET.tostring(root, encoding='utf-8')
            return status, response

        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', dict.fromkeys(methods, reply)) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            working = Path(tmp)
            server, output = self.server(mcp.CLIRunner(connection_config(working, url), tmp))
            start(server)
            params = dict(profile='lab', object_id=CHILD, module_path=module_commit.FORM_MODULE_PATH)
            server.receive(request('tools/call', 2, name='crs_modules_read', arguments=params))
            for request_id in (3, 4):
                server.receive(request('tools/call', request_id, name='crs_modules_read',
                                       arguments=dict(params, output_file='FormModule.bsl')))
            server.pool.shutdown(wait=True)
            responses = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(responses[2]['ok'], responses[2])
            self.assertTrue(responses[3]['ok'], responses[3])
            self.assertFalse(responses[4]['ok'])
            inline, saved = (responses[index]['result'] for index in (2, 3))
            self.assertEqual(inline['module_text'], source)
            self.assertEqual((inline['repository_version'], inline['object_version'], inline['stream_version']),
                             (NEW, 3, OLD))
            self.assertEqual(inline['source_sha256'], saved['source_sha256'])
            self.assertEqual(saved['source_sha256'], sha256(data).hexdigest())
            self.assertNotIn('module_text', saved)
            self.assertEqual(Path(saved['source_file']), working/'FormModule.bsl')
            self.assertEqual(Path(saved['source_file']).read_bytes(), data)
            self.assertEqual({call.get('name') for _, call, _ in seen}, set(methods))
            self.assertEqual([tuple(key for key, _ in row[3]) for row in fixture.snapshots],
                             [(), (fixture.stream,), (), (fixture.stream,)])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_prepare_historical_module_uses_only_read_requests_and_real_compiler(self):
        from hashlib import sha256
        from test_label_write import history_response
        from test_module_commit import native_module
        from test_repository_cache import CHILD, ROOT as root_id, OLD, NEW, OTHER, docs, snapshot, snapshot_descriptor
        from test_repository_objects import Fixture, element
        from crs_tools.repository.repository_objects import FIELDS
        from crs_tools.changes.commit_artifacts import artifact
        from crs_tools.formats import native_metadata as native

        q = '{' + CRS_NS + '}'
        stream = CHILD + '.0'
        sibling = CHILD + '.1'
        old_text = 'Процедура СтароеИмя()\nКонецПроцедуры\n'
        current_text = 'Процедура ТекущееИмя()\nКонецПроцедуры\n'
        historical = docs(CHILD, root_id, OLD, streams={stream: OLD})
        current = docs(CHILD, root_id, NEW, streams={stream: NEW, sibling: OTHER})
        current[0][5] = current[0][6] = native.atom(3)
        history_ids = {1: OTHER, 2: OLD, 3: NEW}
        base = Fixture('success')
        read_streams = []

        def versions(_):
            root = history_response([3, 1, 2], {})
            for entry in root.find(q+'versions'):
                number = int(entry.find(q+'first').get('value'))
                entry.find(f'{q}second/{q}info/{q}versionID').set('value', history_ids[number])
            return 200, ET.tostring(root, encoding='utf-8')

        def descriptors(call):
            number = int(call.find(f'{q}params/{q}verNum').get('value'))
            root = ET.Element(q+'call_return')
            group = element(root, 'objects')
            if number != 2:
                row = element(group, 'value')
                element(row, 'first', CHILD)
                info = element(element(row, 'second'), 'info')
                public = dict(snapshot_descriptor(CHILD, historical if number == 1 else current), deleted='false')
                for key, name in FIELDS.items():
                    element(info, key, public[name])
            return 200, ET.tostring(root, encoding='utf-8')

        def read_snapshot(call):
            params = call.find(q+'params')
            self.assertEqual(params.find(q+'clientVerID').get('value'), NEW)
            change = params.find(f'{q}changes/{q}value/{q}second')
            number = change.find(f'{q}_super/{q}verNum').get('value')
            self.assertIn(number, ('1', '3'))
            description, text = (historical, old_text) if number == '1' else (current, current_text)
            selected = change.findall(f'{q}externals/{q}value')
            names = [entry.find(q+'first').get('value') for entry in selected]
            self.assertIn(names, ([], [stream]))
            read_streams.append((number, names))
            payload = {stream: native_module(text)} if selected else {}
            packed = snapshot(CHILD, description, b'Native object body', payload)
            return 200, crs_reply(f'<crs:snapshots><crs:data>{packed}</crs:data></crs:snapshots>')

        replies = {AUTH: base.reply, LATEST: base.reply, 'DevDepot_devObjectsStatistic': base.reply,
                   'DevDepot_devDepotVersions': versions, 'DevDepot_versionObjects': descriptors,
                   'DevDepot_updateObjects': read_snapshot}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            working = Path(tmp)
            cfg = connection_config(working, url)
            config = json.loads(cfg.read_text(encoding='utf-8'))
            config['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            cfg.write_text(json.dumps(config), encoding='utf-8')
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            name = 'crs_history_restore_module'
            for request_id, version, path in [(2, 2, 'restore'), (3, 3, 'identical'), (4, 99, 'missing')]:
                server.receive(request('tools/call', request_id, name=name, arguments=dict(
                    profile='lab', object_id=CHILD, module_path='Ext/ObjectModule.bsl',
                    version=version, output_directory=path)))
            server.pool.shutdown(wait=True)
            results = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(results[2]['ok'], results[2])
            self.assertTrue(results[3]['ok'], results[3])
            self.assertFalse(results[4]['ok'], results[4])
            restored, same = (results[index]['result'] for index in (2, 3))
            self.assertTrue(restored['has_changes'])
            self.assertFalse(restored['captured'] or restored['committed'])
            self.assertEqual(restored['restored_from'], dict(version=2, repository_version=OLD, object_version=1,
                                                             sha256=sha256(old_text.encode()).hexdigest()))
            self.assertIn('-Процедура ТекущееИмя()', restored['diff'])
            self.assertIn('+Процедура СтароеИмя()', restored['diff'])
            stored = artifact(working/'restore')
            self.assertEqual(stored['packet']['repository_version'], NEW)
            self.assertEqual(stored['packet']['changed_ids'], [CHILD])
            self.assertEqual([(row['name'], row['action']) for row in stored['packet']['externals']],
                             [(stream, 1), (sibling, 0)])
            self.assertFalse(same['has_changes'])
            self.assertIsNone(same['packet_file'])
            self.assertFalse((working/'missing'/'packet.bin').exists())
            self.assertEqual(set(rpc.get('name') for _, rpc, _ in seen), set(replies))
            self.assertEqual(read_streams, [(number, names) for number in ('1', '3', '3', '3')
                                            for names in ([], [stream])])

    def test_export_historical_cf_checks_version_root_and_destination(self):
        from test_label_write import history_response
        from test_repository_cache import ROOT as root_id, CHILD, OLD, docs, joined_snapshots, snapshot
        from crs_tools.formats import cf_records
        from crs_tools.runtime.resource_limits import file_digest

        stream = CHILD + '.0'
        archive = joined_snapshots([
            snapshot(root_id, docs(root_id, str(uuid.UUID(int=0))), b'old root'),
            snapshot(CHILD, docs(CHILD, root_id, streams={stream: OLD}), b'old object', {stream: b'old stream'}),
        ])
        q = '{' + CRS_NS + '}'
        inventory = history_response([42, 43], {})
        version_id = inventory.find('.//' + q + 'versionID').get('value')
        replacement_id = str(uuid.UUID(int=42))
        outcomes = iter([(42, root_id, False), (43, root_id, False), (42, CHILD, False), (42, root_id, True)])

        def versions(_):
            return 200, ET.tostring(inventory, encoding='utf-8')

        def historical(call):
            self.assertEqual(call.find(q+'params/'+q+'verNum').get('value'), '42')
            number, response_root, replaced = next(outcomes)
            if replaced:
                inventory.find('.//' + q + 'versionID').set('value', replacement_id)
            info = f'<crs:verNum value="{number}"/><crs:versionID value="{version_id}"/>'
            return 200, crs_reply(f'<crs:info><crs:verNum value="{number}"/><crs:rootID value="{response_root}"/>'
                                  f'<crs:version>{info}</crs:version><crs:info>{info}</crs:info>'
                                  f'<crs:file>{archive}</crs:file></crs:info>')

        replies = {AUTH: (200, crs_reply('<crs:ok value="true"/>')),
                   'DevDepot_devDepotVersions': versions,
                   'DevDepot_devObjectsVersionEx': historical}
        with tempfile.TemporaryDirectory() as tmp, repository_socket('tcp', replies) as (url, seen), \
                mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), url)
            server, output = self.server(mcp.CLIRunner(cfg, tmp))
            start(server)
            tool = 'crs_history_export_cf'
            self.assertFalse(mcp.tool_definitions()[tool]['annotations']['readOnlyHint'])
            cases = [('previous.cf', version_id.upper()), ('mismatch.cf', None), ('root.cf', None),
                     ('previous.cf', None), ('stale.cf', replacement_id), ('replaced.cf', version_id)]
            for index, (name, expected) in enumerate(cases, 2):
                args = dict(profile='lab', version=42, output_file=name)
                if expected:
                    args['expected_version_id'] = expected
                server.receive(request('tools/call', index, name=tool, arguments=args))
            server.pool.shutdown(wait=True)
            responses = {row['id']: row['result']['structuredContent'] for row in self.messages(output)[1:]}
            self.assertTrue(responses[2]['ok'], responses[2])
            path = Path(responses[2]['result']['file'])
            self.assertEqual(path, Path(tmp).resolve() / 'previous.cf')
            self.assertEqual(responses[2]['result']['sha256'], file_digest(path))
            self.assertEqual(responses[2]['result']['version'], 42)
            self.assertEqual(responses[2]['result']['repository_version'], version_id)
            records = cf_records.read_cf(path)
            self.assertEqual({key: records[key] for key in (root_id, CHILD, stream)},
                             {root_id: b'old root', CHILD: b'old object', stream: b'old stream'})
            self.assertFalse(any(responses[key]['ok'] for key in (3, 4, 5)))
            self.assertEqual([responses[key]['error']['code'] for key in (6, 7)], ['history_changed'] * 2)
            self.assertEqual(list(Path(tmp).glob('*.cf')), [path])
            self.assertEqual(list(Path(tmp).glob('crs-export-*')), [])
            auth, headers, download = replies
            self.assertEqual([call.get('name') for _, call, _ in seen], [
                auth, headers, download, headers, auth, headers, download, auth, headers, download,
                auth, auth, headers, auth, headers, download, headers])

    def test_python_connect_stops_on_rejection_and_sanitizes_errors(self):
        valid_auth = crs_reply('')
        rejected = f'<crs:call_exception xmlns:crs="{CRS_NS}">PRIVATE</crs:call_exception>'.encode()
        cases = [
            ((200, rejected), b'', {}, 'authentication_failed', 1),
            ((403, b'PRIVATE'), b'', {}, 'authentication_failed', 1),
            ((200, valid_auth), crs_reply('<crs:verID value="PRIVATE"/>'), {}, 'backend_error', 2),
            ((200, valid_auth), b'<!DOCTYPE test [<!ENTITY x "PRIVATE">]>' + crs_reply('&x;'), {}, 'backend_error', 2),
            ((200, valid_auth), crs_reply('x' * 1024), dict(limits=dict(message_bytes=512)), 'backend_error', 2),
        ]
        for auth, latest, profile, code, count in cases:
            with self.subTest(code=code, latest=latest[:30]), tempfile.TemporaryDirectory() as tmp, \
                    repository_socket('http', {AUTH: auth, LATEST: (200, latest)}) as (url, seen), \
                    mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD='test password'):
                cfg = connection_config(Path(tmp), url, **profile)
                result = mcp.CLIRunner(cfg, tmp)(dict(schema=1, action='connect', profile='lab', params={}))
                self.assertEqual(result['error']['code'], code, result)
                self.assertNotIn('PRIVATE', json.dumps(result))
                self.assertEqual(len(seen), count)

    def test_tcp_alias_mismatch_is_a_configuration_error_before_network(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''):
            cfg = connection_config(Path(tmp), 'tcp://127.0.0.1:1/Named', repository='Other')
            result = mcp.CLIRunner(cfg, tmp)(dict(schema=1, action='connect', profile='lab', params={}))
            self.assertEqual(result['error']['code'], 'configuration_error')
            self.assertIn('TCP address', result['error']['message'])


if __name__ == '__main__':
    unittest.main()
