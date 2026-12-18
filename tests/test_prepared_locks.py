import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from test_commit_executor import ITEM, NEW, PARENT, REPO, USER, ZERO, row
from crs_tools.direct import prepared_locks
from crs_tools.direct import preparation as direct_preparation
from crs_tools.repository import repository_user_rpc


class PreparedLocksTests(TestCase):
    def setUp(self):
        self.repo = mock.Mock()
        self.repo.session.platform = '8.5.1.1529'
        self.repo.session.version.return_value = REPO
        self.snapshot = dict(state='Подготовка', captures=[], order=[], created=[], version=REPO)
        self.items = {oid: dict(row(oid, 'Constant', name, PARENT), own_version=7, deleted=False)
                      for oid, name in ((ITEM, 'Item'), (NEW, 'New'))}
        self.states = {oid: dict(captured=False, version=7, user=ZERO, date_token='@')
                       for oid in self.items}
        self.saves = []
        self.repo.described_state.side_effect = lambda ids, **_: (
            {oid: self.items[oid] for oid in ids}, {oid: dict(self.states[oid]) for oid in ids})
        self.repo.capture_state.side_effect = lambda oid, **_: dict(self.states[oid])
        self.repo.descriptions.side_effect = lambda ids: {oid: self.items[oid] for oid in ids}

    def save(self):
        self.saves.append(copy.deepcopy(self.snapshot))

    def capture(self, _, desc, *, capture):
        self.assertTrue(capture)
        self.assertEqual(self.saves[-1]['captures'][-1]['id'], desc['id'])
        self.assertEqual(self.saves[-1]['captures'][-1]['date'], '')
        self.states[desc['id']].update(captured=True, user=USER, date_token='@confirmed')

    def test_existing_capture_is_excluded_from_release_order(self):
        self.states[NEW].update(captured=True, user=USER, date_token='@previous')
        with mock.patch.object(prepared_locks, 'revise', side_effect=self.capture) as revise:
            prepared_locks.acquire(self.repo, self.snapshot, list(self.items.values()), USER, self.save)
        revise.assert_called_once()
        self.assertEqual(self.snapshot['order'], [ITEM])
        checked = {r['id']: (r['new'], r['date']) for r in self.snapshot['captures']}
        self.assertEqual(checked, {ITEM: (True, 'confirmed'), NEW: (False, 'previous')})

    def test_other_owner_blocks_the_group_before_first_mutation(self):
        self.states[NEW].update(captured=True, user=PARENT, date_token='@foreign')
        with mock.patch.object(prepared_locks, 'revise') as revise:
            with self.assertRaisesRegex(ValueError, 'другим пользователем'):
                prepared_locks.acquire(self.repo, self.snapshot, list(self.items.values()), USER, self.save)
        revise.assert_not_called()
        self.assertEqual(self.saves, [])

    def test_same_user_capture_during_journal_write_is_never_claimed(self):
        def replace_in_journal_gap():
            self.save()
            self.states[ITEM].update(captured=True, user=USER, date_token='@external')

        with mock.patch.object(prepared_locks, 'revise') as revise:
            with self.assertRaisesRegex(ValueError, 'изменилось перед захватом'):
                prepared_locks.acquire(self.repo, self.snapshot, [self.items[ITEM]], USER, replace_in_journal_gap)
        revise.assert_not_called()
        self.assertEqual(self.snapshot['order'], [])
        self.assertEqual(self.snapshot['captures'], [])

    def test_missing_acknowledgement_never_adopts_an_observed_lock(self):
        def lost(*args, **kwargs):
            self.capture(*args, **kwargs)
            raise OSError('capture response lost')

        with mock.patch.object(prepared_locks, 'revise', side_effect=lost) as revise:
            with self.assertRaisesRegex(OSError, 'capture response lost'):
                prepared_locks.acquire(self.repo, self.snapshot, [self.items[ITEM]], USER, self.save)
            failed = prepared_locks.release(self.repo, self.snapshot, USER, self.save, created=False)
        revise.assert_called_once()
        self.assertEqual(self.snapshot['captures'][0]['date'], '')
        self.assertEqual(failed['retained'], [ITEM])
        self.assertTrue(self.states[ITEM]['captured'])

    def test_lost_reply_keeps_unconfirmed_attempt_in_durable_journal(self):
        from crs_tools.cache import repository_cache
        journal = direct_preparation.preparation_journal
        owner = dict(pid=111, born=2)
        self.repo.repository_id.return_value = REPO
        self.repo.session.bind_id = PARENT

        def lost(_, descriptor, *, capture):
            self.assertTrue(capture)
            oid = descriptor['id']
            stored = journal.read(Path(created['directory']))
            self.assertEqual(stored['snapshot']['captures'],
                             [dict(id=oid, new=True, date='', version=7)])
            self.states[oid].update(captured=True, user=USER, date_token='@ambiguous')
            raise OSError('capture response lost')

        with TemporaryDirectory() as work, \
                mock.patch.object(journal, 'process_identity', return_value=owner), \
                mock.patch.object(repository_cache.Cache, 'load', return_value=(
                    dict(repository_id=REPO, root_id=PARENT, platform='8.5.1.1529', repository_version=REPO),
                    {}, Path(work) / 'base.cf')), \
                mock.patch.object(repository_user_rpc, 'current_user', return_value=(USER, 3)), \
                mock.patch.object(prepared_locks, 'revise', side_effect=lost) as revise:
            self.snapshot.update(connection=PARENT, recovery=None)
            created = journal.run(load_state=repository_cache.preparation_state, request=dict(mode='create', cache_directory=work, user_id=USER, snapshot=self.snapshot))
            data = dict(mode='preparation-acquire', user_id=USER, objects=[self.items[ITEM]],
                        journal=dict(directory=created['directory'], revision=created['revision']))
            result = direct_preparation.perform(self.repo, data)
            self.assertEqual(result['error'], 'capture response lost')
            self.assertEqual(result['snapshot']['captures'][0]['date_token'], '@')
            stored = journal.read(Path(created['directory']))
            self.assertEqual(stored['snapshot']['captures'],
                             [dict(id=ITEM, new=True, date='', version=7)])
            data.update(mode='preparation-cancel', journal=result['journal'])
            cleanup = direct_preparation.perform(self.repo, data)
            self.assertEqual(cleanup['result']['retained'], [ITEM])
            revise.assert_called_once()

    def test_late_capture_of_a_created_object_requires_the_confirmation_token(self):
        self.snapshot['created'] = [dict(id=NEW, local=self.items[NEW]['local'])]
        self.states[NEW].update(captured=True, user=USER, date_token='@confirmed')
        self.repo.capture_states.side_effect = lambda ids: {oid: dict(self.states[oid]) for oid in ids}
        with mock.patch.object(prepared_locks, 'revise') as revise:
            failed = prepared_locks.release(self.repo, self.snapshot, USER, self.save, created=True)
            self.assertEqual(failed['retained'], [NEW])
            revise.assert_not_called()
            prepared_locks.record_created(self.snapshot, self.items, self.states, USER, self.save)
            self.assertEqual(self.snapshot['captures'][0]['date'], 'confirmed')
            self.states[NEW]['date_token'] = '@replacement'
            failed = prepared_locks.release(self.repo, self.snapshot, USER, self.save, created=True)
            self.assertEqual(failed['retained'], [NEW])
            revise.assert_not_called()

    def test_writes_use_the_late_capture_token_and_legacy_counter(self):
        self.snapshot['captures'] = [dict(id=ITEM, new=True, date='confirmed', version=7)]
        self.snapshot['order'] = [ITEM]
        same = dict(captured=True, version=7, user=USER, date_token='@confirmed')
        replaced = dict(same, date_token='@replacement', version=30)
        self.repo.capture_state.side_effect = [same, replaced]
        with mock.patch.object(prepared_locks, 'revise') as revise:
            failed = prepared_locks.release(self.repo, self.snapshot, USER, self.save, created=False)
            revise.assert_not_called()
            self.assertEqual(failed['retained'], [ITEM])
            self.repo.capture_state.side_effect = [same, dict(same, version=30), self.states[ITEM]]
            completed = prepared_locks.release(self.repo, self.snapshot, USER, self.save, created=False)
            revise.assert_called_once_with(self.repo, self.items[ITEM], capture=False, version=30)
        self.assertEqual(completed['released'], [ITEM])
