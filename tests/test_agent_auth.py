"""Interactive sessions use a simulated read-only 1C endpoint and a fake dialog."""
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from crs_tools.agent import auth
from crs_tools.agent import config as agent_config
from crs_tools.agent import mcp as agent_mcp
from crs_tools.repository.repository_connection import password_digest
from test_agent_mcp import AUTH, LATEST, repository_socket, request, start
from test_repository_objects import Fixture
from test_repository_cache import CHILD, ROOT as OWNER


class InteractiveTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.folder = Path(area.name)
        self.path = self.folder / 'profiles.json'
        self.secret = secrets.token_hex(16)
        self.sensitive = (self.secret, password_digest(self.secret))
        self.prompt = stack.enter_context(patch.object(auth, 'prompt', return_value=self.sensitive[1]))
        stack.enter_context(patch.dict(os.environ))
        os.environ.pop(auth.session_ipc.MCP_SCOPE, None)
        self.fixture = Fixture('success')
        self.replies = dict.fromkeys((AUTH, LATEST, 'DevDepot_devObjectsStatistic',
                                     'DevDepot_versionObjects', 'DevDepot_updateObjects'), self.fixture.reply)
        url, self.seen = stack.enter_context(repository_socket('tcp', self.replies))
        base = dict(url=url, username='reader', platform='8.5.1.1529', authentication='interactive')
        self.doc = dict(schema=1, repositories=dict(lab=base, same=base, user=dict(base, username='second'),
                        other=dict(base, url=url.replace('/Lab', '/Other'))))
        self.path.write_text(json.dumps(self.doc), encoding='utf-8')

    def check_clean(self, value):
        for secret in self.sensitive:
            self.assertFalse(secret in str(value), 'Sensitive value escaped')

    def tearDown(self):
        for p in self.folder.rglob('*'):
            if p.is_file():
                self.check_clean(p.read_bytes())

    def cli(self, action='connect', profile='lab', **params):
        command = [sys.executable, '-B', str(ROOT/'tools/crs.py'), '--config', str(self.path)]
        data = json.dumps(dict(schema=1, profile=profile, action=action, params=params)).encode()
        self.check_clean((command, data, os.environ.copy()))
        run = subprocess.run(command, input=data, capture_output=True, timeout=30, cwd=self.folder)
        self.check_clean((run.stderr, run.stdout))
        return json.loads(run.stdout)

    def test_cli_processes_share_only_matching_identities(self):
        with auth.shared(self.path):
            self.assertTrue(self.cli()['ok'])
            self.assertTrue(self.cli('objects.search', 'same', query='Products')['ok'])
            for oid in (OWNER, CHILD):
                response = self.cli('objects.read', object_id=oid, format='native')
                self.assertTrue(response['ok'], response.get('error'))
            self.assertEqual(self.prompt.call_count, 1)
            for profile in ('user', 'other'):
                self.assertTrue(self.cli(profile=profile)['ok'])
            self.assertEqual(self.prompt.call_count, 3)
        with auth.shared(self.path):
            self.assertTrue(self.cli()['ok'])
            self.assertEqual(self.prompt.call_count, 4)

    def test_mcp_workers_share_one_sign_in_until_shutdown(self):
        for count in (1, 2):
            runner = agent_mcp.CLIRunner(self.path, self.folder, timeout=30)
            output = io.BytesIO()
            with auth.shared(self.path, mcp=True) as runner.auth_instance:
                server = agent_mcp.Server(runner, output)
                start(server)
                for i, (name, args) in enumerate((
                        ('crs_connect', {}), ('crs_objects_search', {'query':'Products'}),
                        ('crs_objects_read', dict(object_id=CHILD, format='native')),
                        ('crs_objects_read', dict(object_id=OWNER, format='native'))), 2):
                    server.receive(request('tools/call', i, name=name, arguments=dict(profile='lab', **args)))
                server.pool.shutdown(wait=True)
            self.check_clean(output.getvalue())
            rows = [json.loads(row) for row in output.getvalue().splitlines()][1:]
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertFalse(row['result']['isError'], row)
            self.assertEqual(self.prompt.call_count, count)

    def test_rejection_discards_only_that_entry_and_cancel_sends_no_request(self):
        self.prompt.side_effect = [self.sensitive[1], password_digest('bad'), self.sensitive[1], None]
        def check(call):
            if list(call)[0].get('password') != self.sensitive[1]:
                return 401, b'not authorized'
            return self.fixture.reply(call)
        self.replies[AUTH] = check
        with auth.shared(self.path):
            self.assertTrue(self.cli(profile='user')['ok'])
            self.assertTrue(self.cli()['ok'])
            self.assertTrue(self.prompt.call_args.args[1])
            self.assertTrue(self.cli(profile='user')['ok'])
            self.assertEqual(self.prompt.call_count, 3)
            before = len(self.seen)
            self.assertEqual(self.cli(profile='other')['error']['code'], 'authentication_cancelled')
            self.assertEqual(len(self.seen), before)
        self.assertEqual([call.get('name') for _, call, _ in self.seen],
                         [AUTH, LATEST, AUTH, AUTH, LATEST, AUTH, LATEST])

    def test_retry_is_bounded_and_errors_are_sanitized(self):
        self.replies[AUTH] = (403, self.secret.encode())
        with auth.shared(self.path):
            self.assertEqual(self.cli()['error']['code'], 'authentication_failed')
            self.assertEqual(len(self.seen), 2)
            self.prompt.side_effect = RuntimeError(self.secret)
            self.assertEqual(self.cli()['error']['code'], 'authentication_unavailable')
            self.assertEqual(len(self.seen), 2)

    def test_config_excludes_ambiguous_sources_and_allows_empty_password(self):
        self.doc['repositories']['lab']['password_env'] = 'SOME_PASSWORD'
        with self.assertRaises(agent_config.CLIError):
            agent_config.repository(self.doc, self.path, 'lab')
        self.prompt.return_value = password_digest('')
        with auth.shared(self.path):
            self.assertTrue(self.cli()['ok'])
            self.assertEqual(self.prompt.call_count, 1)

    def test_invalid_key_and_stale_rejection_do_not_disclose_or_evict_credentials(self):
        settings = agent_config.repository(self.doc, self.path, 'lab')
        session = auth.Session([settings])
        self.assertIn('error', session.respond(dict(key='unknown')))
        self.assertFalse(self.prompt.called)
        key = auth.identity(settings)
        first = session.respond(dict(key=key))
        session.respond(dict(key=key, discard=first['ticket']))
        second = session.respond(dict(key=key))
        session.respond(dict(key=key, discard=first['ticket']))
        self.assertIs(session.respond(dict(key=key)), second)
        self.assertEqual(self.prompt.call_count, 2)

    def test_cli_session_command_stops_and_releases_the_endpoint(self):
        command = [sys.executable, '-B', str(ROOT/'tools/crs.py'), 'auth', 'session', '--config', str(self.path)]
        for _ in range(2):
            process = subprocess.run(command, input=b'\n', cwd=self.folder, capture_output=True, timeout=20)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn(b'session ready', process.stdout)
            self.check_clean((process.stdout, process.stderr))

    def test_offline_checks_do_not_prompt_and_session_cannot_cross_profiles(self):
        from crs_tools.onboarding import doctor as agent_doctor
        seen = []
        agent_doctor.check_profile(self.doc, self.path, 'lab', True, lambda *args, **kw: seen.append(args[1]))
        self.assertEqual(seen, ['skipped'])
        settings = agent_config.repository(self.doc, self.path, 'lab')
        with auth.shared(self.path):
            response = auth.exchange(dict(settings, username='unknown'))
            self.assertEqual(response, {'error':'authentication_unavailable'})
        self.prompt.assert_not_called()

    def test_dialog_identifies_account_and_hides_input(self):
        from unittest.mock import Mock
        fake = Mock()
        fake.simpledialog.askstring.return_value = None
        settings = agent_config.repository(self.doc, self.path, 'lab')
        with patch.dict(sys.modules, tkinter=fake):
            result = auth.dialog(settings, False)
        self.assertIsNone(result)
        args, kwargs = fake.simpledialog.askstring.call_args
        self.assertEqual(kwargs['show'], '*')
        self.assertIn(settings['username'], args[1])
        self.assertIn(settings['url'], args[1])
        fake.Tk.return_value.destroy.assert_called_once()

    @unittest.skipUnless(os.name == 'nt', 'Windows named pipe')
    def test_different_logon_is_rejected_before_credentials_are_requested(self):
        ipc = auth.session_ipc
        name = secrets.token_hex(16)
        with ipc.listen(name) as server:
            with patch.object(ipc, 'address', return_value=ipc.address(name)), \
                    patch.object(ipc, 'logon_sid', side_effect=['other', 'current']):
                with self.assertRaises(PermissionError):
                    ipc.connect(name)
        self.prompt.assert_not_called()

    def test_without_shared_process_cache_is_limited_to_one_command(self):
        settings = agent_config.repository(self.doc, self.path, 'lab')
        for count in (1, 2):
            with auth.command():
                auth.exchange(settings)
                auth.exchange(settings)
                self.assertEqual(self.prompt.call_count, count)

    def test_transport_failure_never_retries_or_reveals_credentials(self):
        self.replies[AUTH] = (500, self.secret.encode())
        with auth.shared(self.path):
            response = self.cli()
            self.assertFalse(response['ok'])
            self.assertEqual(len(self.seen), 1)
            self.assertEqual(self.prompt.call_count, 1)

    def test_worker_dialog_uses_an_anonymous_pipe_and_exits_cleanly(self):
        # Spawn the same way as the worker thread in a long-lived CLI/MCP process.
        script = self.folder/'dialog_check.py'
        script.write_text("""
import sys
import threading
from unittest.mock import Mock
sys.path.insert(0, sys.argv[1])
from crs_tools.agent import auth as agent_auth

if __name__ == '__mp_main__':
    widget = Mock()
    widget.simpledialog.askstring.return_value = None
    sys.modules['tkinter'] = widget

if __name__ == '__main__':
    results = []
    def run():
        for retry in (False, True):
            results.append(agent_auth.ask(dict(url='tcp://localhost/example', repository='example',
                                              username='reader'), retry))
    worker = threading.Thread(target=run)
    worker.start()
    worker.join()
    assert results == [{'error':'authentication_cancelled'}]*2
""", encoding='utf-8')
        process = subprocess.run([sys.executable, '-B', str(script), str(ROOT/'src')],
                                 cwd=self.folder, capture_output=True, timeout=30)
        self.assertEqual((process.returncode, process.stdout, process.stderr), (0, b'', b''))
