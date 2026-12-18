import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from xml.etree import ElementTree as ET

from test_agent_users import ACCOUNT, DEPOT_INFO, FixtureServer, OLD_DIGEST, Q, cli, users
from crs_tools.repository.repository_connection import password_digest


EXISTING = '22222222-2222-4222-8222-222222222222'
DELETED = '33333333-3333-4333-8333-333333333333'
SECOND = '44444444-4444-4444-8444-444444444444'
ADD = users.MUTATIONS['create']


class CopyUsersTests(unittest.TestCase):
    def setUp(self):
        self.source = FixtureServer()
        self.target = FixtureServer()
        self.source.accounts[EXISTING] = dict(name='Already there', rights='1', deleted=False, password=OLD_DIGEST)
        self.source.accounts[DELETED] = dict(name='Deleted', rights='0', deleted=True, password=OLD_DIGEST)
        self.target.accounts = {EXISTING: dict(name='ALREADY THERE', rights='0', deleted=True, password='a'*32)}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config_path = Path(folder.name) / 'config.json'
        config = dict(schema=1, repositories={
            name: dict(url=f'tcp://localhost:1542/{name}', platform='8.5.1.1529',
                       username=f'{name} admin', password_env=f'CRS_{name.upper()}')
            for name in ('source', 'target')})
        self.config_path.write_text(json.dumps(config), encoding='utf-8')
        self.password = 'synthetic admin password'
        self.target_reads = 0
        self.change_on_read = None
        self.create_attempts = []
        self.fail_on_attempt = None
        self.corrupt_readback = False

        def receive(url, method, body, *args, **kwargs):
            server = self.source if url.endswith('/source') else self.target
            if server is self.target and method == users.STATISTICS:
                self.target_reads += 1
                if self.target_reads == self.change_on_read:
                    self.target.accounts[EXISTING]['rights'] = '5'
            if method == ADD:
                self.assertIs(server, self.target)
                user = ET.fromstring(body).find(Q+'params/'+Q+'user')
                identifier = user.find(Q+'id').get('value')
                self.create_attempts.append(identifier)
                if len(self.create_attempts) == self.fail_on_attempt:
                    raise TimeoutError('PRIVATE server details')
                server.receive(url, method, body, *args, **kwargs)
                if self.corrupt_readback:
                    self.target.accounts[identifier]['password'] = password_digest('wrong password')
                return
            server.receive(url, method, body, *args, **kwargs)

        environment = mock.patch.dict(os.environ, CRS_SOURCE=self.password, CRS_TARGET=self.password)
        transport = mock.patch('crs_tools.repository.repository_connection.receive_rpc', side_effect=receive)
        child = mock.patch('subprocess.Popen', side_effect=AssertionError('User copy must not start a child process'))
        for patch in (environment, transport, child):
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, operation, **params):
        request = cli.validate(dict(schema=1, action='users.copy.'+operation, profile='target',
                                    params=dict(source_profile='source', **params)))
        config = cli.configuration(self.config_path, 'target', request['action'], request['params'])
        return cli.backend(request, config)

    def apply(self, plan):
        return self.call('apply', approved_plan_sha256=plan['plan_sha256'], execute=True)

    def test_preview_and_copy_preserve_passwords_and_raw_rights_without_a_child(self):
        blank_digest = password_digest('')
        self.source.accounts[SECOND] = dict(name='Second', rights='123', deleted=False, password=blank_digest)
        self.target.accounts[DELETED] = dict(name='Deleted', rights='5', deleted=False, password='b'*32)
        original_target = dict(self.target.accounts)
        plan = self.call('plan')
        self.assertEqual(self.source.calls, [DEPOT_INFO, users.STATISTICS])
        self.assertEqual(self.target.calls, [DEPOT_INFO, users.STATISTICS])
        self.assertEqual([row['name'] for row in plan['plan']['to_copy']], ['Original', 'Second'])
        self.assertTrue(plan['plan']['skipped_existing'][0]['target']['deleted'])
        self.assertEqual(plan['plan']['skipped_deleted'], 1)

        result = self.apply(plan)
        self.assertTrue(result['executed'])
        first, second = result['copied']
        self.assertNotEqual(first['id'], ACCOUNT)
        self.assertNotEqual(second['id'], SECOND)
        self.assertEqual((first['rights'], second['rights']), ('65535', '123'))
        self.assertEqual(self.target.accounts[first['id']]['password'], OLD_DIGEST)
        self.assertEqual(self.target.accounts[second['id']]['password'], blank_digest)
        self.assertEqual(len(self.create_attempts), 2)
        self.assertEqual({oid: self.target.accounts[oid] for oid in original_target}, original_target)
        for value in (OLD_DIGEST, blank_digest, self.password, self.target.accounts[EXISTING]['password']):
            self.assertNotIn(value, json.dumps([plan, result]))

    def test_stale_review_and_change_before_first_write_prevent_copy(self):
        plan = self.call('plan')
        self.source.accounts[ACCOUNT]['rights'] = '5'
        with self.assertRaises(cli.CLIError) as stale:
            self.apply(plan)
        self.assertEqual(stale.exception.code, 'conflict')
        plan = self.call('plan')
        self.change_on_read = self.target_reads + 2
        with self.assertRaises(cli.CLIError) as late:
            self.apply(plan)
        self.assertEqual(late.exception.code, 'conflict')
        self.assertEqual(self.create_attempts, [])

    def test_unsupported_password_in_any_candidate_blocks_the_whole_batch(self):
        self.source.accounts[SECOND] = dict(name='Second', rights='1', deleted=False, password='not an available digest')
        plan = self.call('plan')
        with self.assertRaises(cli.CLIError) as error:
            self.apply(plan)
        self.assertEqual(error.exception.code, 'password_unavailable')
        self.assertNotIn('not an available digest', str(error.exception))
        self.assertEqual(self.create_attempts, [])

    def test_password_change_does_not_expose_a_fingerprint_in_the_plan(self):
        reviewed = self.call('plan')
        current_digest = password_digest('rotated password')
        self.source.accounts[ACCOUNT]['password'] = current_digest
        self.assertEqual(self.call('plan'), reviewed)
        result = self.apply(reviewed)
        self.assertEqual(self.target.accounts[result['copied'][0]['id']]['password'], current_digest)

    def test_partial_failure_is_sanitized_and_does_not_repeat_writes(self):
        self.source.accounts[SECOND] = dict(name='Second', rights='1', deleted=False, password=OLD_DIGEST)
        plan = self.call('plan')
        self.fail_on_attempt = 2
        with self.assertRaises(cli.CLIError) as error:
            self.apply(plan)
        self.assertEqual(error.exception.code, 'outcome_unknown')
        self.assertNotIn('PRIVATE', str(error.exception))
        self.assertEqual(len(self.create_attempts), 2)
        with self.assertRaises(cli.CLIError) as stale:
            self.apply(plan)
        self.assertEqual(stale.exception.code, 'conflict')
        fresh = self.call('plan')
        self.assertEqual([row['name'] for row in fresh['plan']['to_copy']], ['Second'])
        self.assertEqual([row['name'] for row in self.apply(fresh)['copied']], ['Second'])
        no_op = self.apply(self.call('plan'))
        self.assertFalse(no_op['executed'])
        self.assertEqual(no_op['copied'], [])
        self.assertEqual(len(self.create_attempts), 3)

    def test_readback_rejects_an_account_with_the_wrong_password(self):
        self.corrupt_readback = True
        with self.assertRaises(cli.CLIError) as error:
            self.apply(self.call('plan'))
        self.assertEqual(error.exception.code, 'outcome_unknown')
        self.assertEqual(len(self.create_attempts), 1)


if __name__ == '__main__':
    unittest.main()
