from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest import mock
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from crs_tools.agent import cli
from crs_tools.agent import users
from crs_tools.repository.repository_user_rpc import FIND_USER, current_user, find_user
from test_version_labels import OSCRIPT
from crs_tools.repository.file_exchange import NS
from crs_tools.repository.repository_connection import DEPOT_INFO, password_digest


Q = '{'+NS+'}'
ACCOUNT = '11111111-1111-4111-8111-111111111111'
OLD_DIGEST = password_digest('existing user password')


class FixtureServer:
    def __init__(self):
        self.accounts = {ACCOUNT: dict(name='Original', rights='65535', deleted=False, password=OLD_DIGEST)}
        self.calls = []
        self.fail_method = None
        self.change_readback = False

    def receive(self, url, method, body, write, **_):
        query = ET.fromstring(body)
        assert query.attrib['name'] == method
        assert query.find(Q+'auth').attrib['password'] == password_digest('synthetic admin password')
        params = query.find(Q+'params')
        self.calls.append(method)
        if self.fail_method == method:
            raise TimeoutError('PRIVATE server details')
        reply = ET.Element(Q+'call_return')
        if method == DEPOT_INFO:
            ET.SubElement(reply, Q+'ok', value='true')
        elif method == users.STATISTICS:
            assert params.find(Q+'removed').get('value') == 'true'
            ET.SubElement(reply, Q+'statMap')  # The user path ignores object statistics.
            user_map = ET.SubElement(reply, Q+'users')
            for identifier, row in self.accounts.items():
                item = ET.SubElement(user_map, Q+'value')
                ET.SubElement(item, Q+'first', value=identifier)
                self.user_record(ET.SubElement(item, Q+'second'), identifier, row)
        elif method == FIND_USER:
            name = params.find(Q+'name').get('value')
            for identifier, row in self.accounts.items():
                if row['name'] == name:
                    self.user_record(ET.SubElement(reply, Q+'user'), identifier, row)
                    break
        else:
            user = params.find(Q+'user')
            if user is not None:
                fields = {child.tag[len(Q):]: child.get('value') for child in user}
                identifier = fields.pop('id')
                self.accounts[identifier] = dict(fields, deleted=False)
                if self.change_readback:
                    self.accounts[identifier]['rights'] = '0'
            else:
                identifier = params.find(Q+'id').get('value')
                self.accounts[identifier]['deleted'] = method == users.MUTATIONS['delete']
        data = ET.tostring(reply)
        for start in range(0, len(data), 31):
            write(data[start:start+31])


    @staticmethod
    def user_record(node, identifier, row):
        info = ET.SubElement(node, Q+'info')
        for field in ('name', 'rights', 'password'):
            if row[field] is not None:
                ET.SubElement(info, Q+field, value=row[field])
        ET.SubElement(info, Q+'id', value=identifier)
        ET.SubElement(node, Q+'removed', value=str(row['deleted']).lower())
        ET.SubElement(node, Q+'online', value='true')


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript is not installed')
class OneScriptUsersTests(unittest.TestCase):
    def test_existing_typed_api_uses_shared_user_rpcs(self):
        fixture = FixtureServer()
        errors = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                try:
                    query = self.rfile.read(int(self.headers['Content-Length']))
                    payload = bytearray()
                    fixture.receive('', ET.fromstring(query).get('name'), query, payload.extend)
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (AssertionError, KeyError, ValueError) as error:
                    errors.append(str(error))
                    self.send_error(500)

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                result = subprocess.run(
                    [OSCRIPT, str(ROOT / 'tests' / 'check-repository-users.os'),
                     f'http://127.0.0.1:{server.server_port}/repo.1ccr'],
                    env=dict(os.environ, CRS_IO_PYTHON=sys.executable), cwd=ROOT, capture_output=True, timeout=60)
            finally:
                server.shutdown()
                worker.join()

        self.assertEqual(errors, [])
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode('utf-8', errors='replace'))
        self.assertEqual(fixture.calls, [DEPOT_INFO, users.STATISTICS, FIND_USER, FIND_USER] +
                         [users.MUTATIONS[name] for name in ('update', 'delete', 'restore', 'create')])
        self.assertEqual(fixture.accounts[ACCOUNT],
                         dict(name='Переименованный', rights='65535', deleted=False, password=OLD_DIGEST))
        new, = [account for identifier, account in fixture.accounts.items() if identifier != ACCOUNT]
        self.assertEqual(new, dict(name='Новый', rights='0', deleted=False, password=password_digest('')))


class HistoryAuthorTests(unittest.TestCase):
    def test_scoped_fallback_errors_and_unfiltered_administration(self):
        from crs_tools.repository.repository_user_rpc import author_names, read_users
        from test_agent_mcp import crs_reply
        root = '22222222-2222-4222-8222-222222222222'
        depot = '33333333-3333-4333-8333-333333333333'
        session = mock.Mock(platform='8.3.27.1936', depot_info_ids=dict(depotID=depot, rootID=root))
        requests = []
        empty = crs_reply('<crs:users/>')
        complete = crs_reply(f'<crs:users><crs:value><crs:first value="{ACCOUNT}"/><crs:second>'
                             f'<crs:removed value="true"/><crs:info><crs:id value="{ACCOUNT}"/>'
                             f'<crs:name value="Old"/><crs:rights value="1"/><crs:password value="{OLD_DIGEST}"/>'
                             '</crs:info></crs:second></crs:value></crs:users>')
        scoped = empty

        def receive(method, write, build):
            self.assertEqual(method, users.STATISTICS)
            node = ET.Element('params')
            build(node)
            self.assertEqual([x.tag for x in node], ['crs:objRefs', 'crs:removed'])
            self.assertEqual(node[1].get('value'), 'true')
            requests.append([x.get('value') for x in node[0]])
            write(scoped if len(node[0]) else complete)

        session.receive.side_effect = receive
        for kwargs in (dict(required={ACCOUNT}), dict(login='old')):
            self.assertEqual(author_names(session, **kwargs), {ACCOUNT:'Old'})
            self.assertEqual(requests, [[root], []])
            requests.clear()
        self.assertEqual(read_users(session)[ACCOUNT][1], OLD_DIGEST)
        self.assertEqual(requests, [[]])
        requests.clear()
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            author_names(session, component=(ACCOUNT, root))
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            author_names(session, component=(depot, ACCOUNT))
        self.assertEqual(requests, [])
        scoped = crs_reply('<crs:users/><crs:users/>')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            author_names(session, required={ACCOUNT})
        self.assertEqual(requests, [[root]])
        session.depot_info_ids = dict(depotID=depot)
        self.assertEqual(author_names(session, required={ACCOUNT}), {ACCOUNT:'Old'})
        self.assertEqual(requests.pop(), [])
        session.receive.side_effect = TimeoutError()
        session.receive.reset_mock()
        with self.assertRaises(TimeoutError):
            author_names(session, component=(depot, root))
        session.receive.assert_called_once()


class ActorTests(unittest.TestCase):
    def session(self, xml):
        class Session:
            username = 'test'

            def receive(self, method, write, build):
                params = ET.Element('params')
                build(params)
                self.request = method, params.find('crs:name').get('value')
                payload = f'<call_return xmlns="{NS}">{xml}</call_return>'.encode()
                for offset in range(0, len(payload), 13):
                    write(payload[offset:offset+13])

        return Session()

    def test_identity_accepts_minimal_record_and_preserves_zero_rights(self):
        session = self.session(f'<user><info><id value="{ACCOUNT}"/><rights value="0"/></info>'
                               '<removed value="0"/></user>')
        self.assertEqual(current_user(session), (ACCOUNT, 0))
        self.assertEqual(session.request, (FIND_USER, 'test'))
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            find_user(session, 'test')

    def test_invalid_identity_is_rejected_before_authorization(self):
        actor = (f'<user><info><id value="{ACCOUNT}"/><rights value="1"/></info>'
                 '<removed value="false"/></user>')
        for xml in ('', actor*2, actor.replace('</info>', '</info><info/>'),
                    actor.replace(ACCOUNT, '00000000-0000-0000-0000-000000000000'),
                    actor.replace('false', 'true'), actor.replace('false', '1'), actor.replace('false', 'bad'),
                    actor.replace('</info>', '<rights value="1"/></info>'), actor.replace('rights', 'other'),
                    actor.replace('value="1"', 'value="-1"'), actor.replace('value="1"', 'value="4294967296"'),
                    actor.replace('</info>', '').replace('</user>', '</info></user>'),
                    actor + '<exception>failure</exception>'):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                current_user(self.session(xml))


class AgentUsersTests(unittest.TestCase):
    def setUp(self):
        self.server = FixtureServer()
        self.config = dict(url='tcp://localhost:1542/Fixture', platform='8.5.1.1529',
                           username='admin', password_env='CRS_USER_ADMIN')
        self.password = 'Пароль ! $ < > «test»'
        environment = mock.patch.dict(os.environ, CRS_USER_ADMIN='synthetic admin password',
                                      CRS_USER_NEW=self.password)
        transport = mock.patch('crs_tools.repository.repository_connection.receive_rpc', side_effect=self.server.receive)
        child = mock.patch.object(subprocess, 'run', side_effect=AssertionError('No OneScript subprocess'))
        for patch in (environment, transport, child):
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, action, **params):
        request = cli.validate(dict(schema=1, action='users.'+action, profile='lab', params=params))
        return cli.backend(request, self.config)

    def test_reads_raw_rights_without_secrets_and_plans_without_a_password(self):
        self.server.accounts[ACCOUNT]['rights'] = '123'
        user, = self.call('list')['users']
        self.assertEqual(user, dict(id=ACCOUNT, name='Original', role='unknown', rights='123', deleted=False))
        plan = self.call('plan', operation='update', user_id=ACCOUNT, name='New',
                         password_env='CRS_MISSING_PASSWORD')
        self.assertEqual(plan, dict(operation='update', before=user, after=dict(user, name='New'),
                                    password_change=True, executed=False))
        self.assertNotIn(OLD_DIGEST, json.dumps(plan))
        self.assertEqual(self.server.calls, [DEPOT_INFO, users.STATISTICS]*2)

    @mock.patch('crs_tools.agent.auth.prompt')
    def test_prompt_is_one_shot_only_for_approved_password_changes(self, prompt):
        create = dict(operation='create', name='New account')
        plan = self.call('plan', **create)
        self.assertTrue(plan['password_change'])
        prompt.assert_not_called()
        prompt.side_effect = [password_digest(self.password), password_digest('')]
        created = self.call('apply', **create, execute=True)
        account = created['user']
        identifier = account['id']
        self.assertEqual(self.server.accounts[identifier]['password'], password_digest(self.password))
        self.assertEqual(prompt.call_args.args[0]['username'], create['name'])
        self.assertEqual(prompt.call_args.kwargs['operation'], 'create')
        change = dict(operation='update', user_id=identifier, password_prompt=True)
        self.assertTrue(self.call('plan', **change)['password_change'])
        self.assertEqual(prompt.call_count, 1)
        changed = self.call('apply', **change, execute=True, expected=account)
        self.assertTrue(changed['password_changed'])
        self.assertEqual(prompt.call_args.kwargs['operation'], 'update')
        self.assertEqual(self.server.accounts[identifier]['password'], password_digest(''))
        self.assertEqual(self.server.calls.count(users.MUTATIONS['update']), 1)
        self.assertEqual(self.server.calls.count(users.MUTATIONS['create']), 1)
        renamed = self.call('apply', operation='update', user_id=identifier, execute=True,
                            expected=account, name='Renamed')
        self.assertFalse(renamed['password_changed'])
        self.assertEqual(prompt.call_count, 2)
        for value in (self.password, password_digest(self.password), password_digest('')):
            self.assertNotIn(value, json.dumps([plan, created, changed], ensure_ascii=False))

    @mock.patch('crs_tools.agent.auth.prompt')
    def test_cancel_timeout_and_missing_dialog_never_send_a_mutation(self, prompt):
        for answer, code in ((None, 'password_cancelled'), (TimeoutError(), 'password_unavailable'),
                             (EOFError(), 'password_unavailable'), ('bad', 'password_unavailable')):
            prompt.side_effect = [answer]
            with self.assertRaises(cli.CLIError) as failed:
                self.call('apply', operation='create', name='New', execute=True)
            self.assertEqual(failed.exception.code, code)
        self.assertFalse(set(self.server.calls) & set(users.MUTATIONS.values()))

    @mock.patch('crs_tools.agent.auth.prompt')
    def test_rechecks_account_during_password_prompt(self, prompt):
        before, = self.call('list')['users']
        params = dict(operation='update', user_id=ACCOUNT, password_prompt=True, execute=True)
        with self.assertRaises(cli.CLIError):
            self.call('apply', expected=dict(before, name='Stale'), **params)
        prompt.assert_not_called()

        def concurrent_edit(*args, **kwargs):
            self.server.accounts[ACCOUNT]['password'] = password_digest('another password')
            return password_digest(self.password)

        prompt.side_effect = concurrent_edit
        with self.assertRaises(cli.CLIError) as failed:
            self.call('apply', expected=before, **params)
        self.assertEqual(failed.exception.code, 'user_conflict')
        self.assertFalse(set(self.server.calls) & set(users.MUTATIONS.values()))

    def test_applies_create_update_delete_and_restore_once_with_readback(self):
        name = 'Bot <&> "quoted"'
        created = self.call('apply', operation='create', name=name, password_env='CRS_USER_NEW', execute=True)
        account = created['user']
        identifier = account['id']
        self.assertEqual(self.server.accounts[identifier]['password'], password_digest(self.password))
        self.assertTrue(created['password_changed'])
        self.server.accounts[ACCOUNT]['rights'] = '123'
        initial = self.call('plan', operation='update', user_id=ACCOUNT, name=name+'2')['before']
        updated = self.call('apply', operation='update', user_id=ACCOUNT, name=name+'2',
                            execute=True, expected=initial)
        self.assertEqual(updated['user']['rights'], '123')
        self.assertEqual(self.server.accounts[ACCOUNT]['password'], OLD_DIGEST)
        self.assertFalse(updated['password_changed'])
        deleted = self.call('apply', operation='delete', user_id=identifier, execute=True, expected=account)
        self.assertTrue(deleted['user']['deleted'])
        restored = self.call('apply', operation='restore', user_id=identifier, execute=True, expected=deleted['user'])
        self.assertEqual(restored['user'], account)
        for method in users.MUTATIONS.values():
            index = self.server.calls.index(method)
            self.assertEqual(self.server.calls.count(method), 1)
            self.assertEqual(self.server.calls[index-1:index+2], [users.STATISTICS, method, users.STATISTICS])

    def test_expected_state_and_duplicate_name_fail_before_writing(self):
        current, = self.call('list')['users']
        self.assertEqual(current['role'], 'admin')
        for code, arguments in (
            ('user_conflict', dict(operation='update', user_id=ACCOUNT, name='New',
                                   expected=dict(current, rights='32773'))),
            ('user_exists', dict(operation='create', name='oRIGINAL', password_env='CRS_USER_NEW')),
        ):
            with self.subTest(code=code), self.assertRaises(cli.CLIError) as failed:
                self.call('apply', execute=True, **arguments)
            self.assertEqual(failed.exception.code, code)
        self.assertFalse(set(self.server.calls) & set(users.MUTATIONS.values()))

    def test_update_confirms_retained_password_without_retry(self):
        method = users.MUTATIONS['update']
        for observed, change in ((password_digest('different'), dict(name='New')),
                                 (None, dict(role='developer')), (OLD_DIGEST.upper(), dict(name='New'))):
            with self.subTest(change=change, matches=observed == OLD_DIGEST.upper()):
                self.server.accounts[ACCOUNT] = dict(name='Original', rights='65535', deleted=False, password=OLD_DIGEST)
                self.server.calls.clear()
                before, = self.call('list')['users']

                def readback(node, identifier, row):
                    if method in self.server.calls:
                        row = dict(row, password=observed)
                    FixtureServer.user_record(node, identifier, row)

                with mock.patch.object(self.server, 'user_record', side_effect=readback):
                    params = dict(operation='update', user_id=ACCOUNT, expected=before, execute=True, **change)
                    if observed == OLD_DIGEST.upper():
                        result = self.call('apply', **params)
                        self.assertFalse(result['password_changed'])
                        output = json.dumps(result)
                    else:
                        with self.assertRaises(cli.CLIError) as failed:
                            self.call('apply', **params)
                        self.assertEqual(failed.exception.code, 'outcome_unknown')
                        output = str(failed.exception)
                self.assertEqual(self.server.calls.count(method), 1)
                self.assertNotIn(OLD_DIGEST.lower(), output.lower())
                if observed:
                    self.assertNotIn(observed.lower(), output.lower())

    def test_timeout_and_wrong_readback_never_retry_or_leak_data(self):
        method = users.MUTATIONS['create']
        for transport_failure in (False, True):
            self.server.calls.clear()
            self.server.change_readback = not transport_failure
            self.server.fail_method = method if transport_failure else None
            with self.subTest(transport_failure=transport_failure), self.assertRaises(cli.CLIError) as failed:
                self.call('apply', operation='create', name=str(transport_failure), role='developer',
                          password_env='CRS_USER_NEW', execute=True)
            self.assertEqual(failed.exception.code, 'outcome_unknown')
            self.assertEqual(self.server.calls.count(method), 1)
            for secret in ('PRIVATE', self.password, password_digest(self.password)):
                self.assertNotIn(secret, str(failed.exception))


if __name__ == '__main__':
    unittest.main()
