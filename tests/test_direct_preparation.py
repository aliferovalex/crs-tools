import copy
from pathlib import Path
from unittest import TestCase, mock

from test_commit_executor import ITEM, NEW, PARENT, REPO, USER
from crs_tools.direct import preparation as direct_preparation
from crs_tools.cache import repository_cache
from crs_tools.repository import repository_user_rpc
from crs_tools.changes import preparation_journal


class DirectPreparationTests(TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.packet = self.work / 'packet.bin'
        self.packet.write_bytes(b'prepared configuration')
        self.repo = mock.Mock()
        self.repo.session.platform = '8.5.1.1529'
        self.repo.session.bind_id = PARENT
        self.repo.repository_id.return_value = REPO
        self.snapshot = dict(state='Готово', version=REPO, connection=PARENT, created=[], recovery=None,
                             captures=[dict(id=ITEM, version=7, new=True, date='confirmed')], order=[ITEM])
        self.owner = dict(pid=500, born=10)
        state = dict(repository_id=REPO, platform='8.5.1.1529', root_id=PARENT, repository_version=REPO)
        patches = (
            mock.patch.object(preparation_journal, 'process_identity', return_value=self.owner),
            mock.patch.object(repository_cache.Cache, 'load', return_value=(state, {}, None)),
            mock.patch.object(repository_user_rpc, 'current_user', return_value=(USER, 3)),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def prepare(self):
        journal = preparation_journal.run(load_state=repository_cache.preparation_state, request=dict(mode='create', cache_directory=str(self.work), user_id=USER,
                                               snapshot=copy.deepcopy(self.snapshot)))
        import base64

        record = preparation_journal.run(load_state=repository_cache.preparation_state, request=dict(mode='save', directory=journal['directory'],
            revision=journal['revision'], snapshot=self.snapshot, packet=base64.b64encode(self.packet.read_bytes()).decode()))
        return dict(mode='preparation-commit', journal=dict(directory=record['directory'], revision=record['revision']),
                    user_id=USER, packet_file=str(self.packet), packet={}, comment='', defer=True, restored=False)

    def test_preflight_failure_and_lost_write_get_different_durable_phases(self):
        data = self.prepare()
        folder = Path(data['journal']['directory'])

        def lost(*_, before_send, packet_sha256, **__):
            self.assertEqual(preparation_journal.read(folder)['snapshot']['state'], 'Готово')
            self.assertEqual(packet_sha256, direct_preparation.file_digest(self.packet))
            before_send()
            self.assertEqual(preparation_journal.read(folder)['snapshot']['state'], 'Отправка')
            raise OSError('lost response')

        with mock.patch.object(direct_preparation.direct_commit, 'execute', side_effect=ValueError('preflight conflict')):
            rejected = direct_preparation.perform(self.repo, data)
        self.assertEqual(rejected['snapshot']['state'], 'Готово')
        self.assertEqual(rejected['error'], 'preflight conflict')

        with mock.patch.object(direct_preparation.direct_commit, 'execute', side_effect=lost) as send:
            uncertain = direct_preparation.perform(self.repo, data)
            self.assertEqual(uncertain['snapshot']['state'], 'ИсходНеизвестен')
            self.assertEqual(uncertain['snapshot']['captures'][0]['date_token'], '@confirmed')
            again = direct_preparation.perform(self.repo, dict(data, journal=uncertain['journal']))
            send.assert_called_once()
        self.assertIn('повторная отправка запрещена', again['error'])

    def test_recovery_confirms_receipt_without_sending_the_packet_again(self):
        self.snapshot['state'] = 'ИсходНеизвестен'
        self.snapshot['recovery'] = dict(cache_directory=str(self.work), receipt_id='reference')
        data = self.prepare()
        del data['packet_file']
        data.update(mode='preparation-confirm', restored=True)
        cleanup = dict(errors=[], released=[ITEM], retained=[])
        with mock.patch.object(direct_preparation.direct_workspace, 'advance', return_value=dict(updated=True)) as advance, \
                mock.patch.object(direct_preparation, 'release', return_value=cleanup) as release, \
                mock.patch.object(direct_preparation.direct_commit, 'execute') as send:
            result = direct_preparation.perform(self.repo, data)
        self.assertEqual(result['snapshot']['state'], 'Помещено')
        self.assertTrue(result['basis']['updated'])
        advance.assert_called_once_with(self.repo, dict(context=self.snapshot['recovery'],
                                                       packet_sha256=direct_preparation.file_digest(self.packet)))
        release.assert_called_once()
        send.assert_not_called()

    def install_data(self):
        self.snapshot['state'] = 'Подготовка'
        record = preparation_journal.run(load_state=repository_cache.preparation_state, request=dict(mode='create', cache_directory=str(self.work), user_id=USER,
                                              snapshot=self.snapshot))
        self.repo.session.version.return_value = REPO
        self.repo.capture_states.return_value = {
            ITEM: dict(captured=True, user=USER, date_token='@confirmed', version=7),
        }
        return dict(mode='preparation-install', user_id=USER, restored=False, journal=record,
                    packet=dict(repository_version=REPO, sources=[dict(id=ITEM)],
                                created=[dict(id=NEW, local='a' * 40)]),
                    packet_file=str(self.packet), recovery=dict(receipt_id='reference'))

    def test_install_checks_capture_before_publishing_packet_and_ready_state(self):
        data = self.install_data()
        folder = Path(data['journal']['directory'])
        validate = mock.patch.object(direct_preparation.direct_commit, 'validate_input')
        execute = mock.patch.object(direct_preparation.direct_commit, 'execute')
        with validate, execute as send:
            self.repo.capture_states.return_value[ITEM]['date_token'] = '@replacement'
            rejected = direct_preparation.perform(self.repo, data)
            self.assertIn('Захват был заменён', rejected['error'])
            self.assertEqual(rejected['snapshot']['state'], 'Подготовка')
            self.assertFalse((folder / 'packet.bin').exists())

            self.repo.capture_states.return_value[ITEM]['date_token'] = '@confirmed'
            result = direct_preparation.perform(self.repo, data)
            send.assert_not_called()
        self.assertEqual(result['error'], '')
        self.assertEqual(result['snapshot']['state'], 'Готово')
        self.assertEqual(result['snapshot']['created'], data['packet']['created'])
        self.assertEqual(result['snapshot']['recovery'], data['recovery'])
        record = preparation_journal.read(folder)
        self.assertEqual(record['packet_sha256'], preparation_journal.limits.file_digest(self.packet))
        self.assertEqual(record['snapshot']['state'], 'Готово')

    def test_install_without_packet_finishes_without_needing_any_captures(self):
        data = self.install_data()
        del data['packet']
        result = direct_preparation.perform(self.repo, data)
        self.assertEqual(result['snapshot']['state'], 'НетИзменений')
        self.repo.capture_states.assert_not_called()
        self.assertFalse((Path(result['journal']['directory']) / 'packet.bin').exists())

    def test_failed_state_publication_can_retry_install_with_a_different_file(self):
        data = self.install_data()
        folder = Path(data['journal']['directory'])
        with mock.patch.object(direct_preparation.direct_commit, 'validate_input'):
            with mock.patch.object(preparation_journal, 'write', side_effect=OSError('state write failed')):
                failed = direct_preparation.perform(self.repo, data)
            self.assertEqual(failed['snapshot']['state'], 'Подготовка')
            self.assertEqual(failed['error'], 'state write failed')
            self.assertNotIn('packet_sha256', preparation_journal.read(folder))

            self.packet.write_bytes(b'changed preparation')
            retried = direct_preparation.perform(self.repo, data)
        self.assertEqual(retried['snapshot']['state'], 'Готово')
        self.assertEqual((folder / 'packet.bin').read_bytes(), self.packet.read_bytes())
