"""One execution of the approved packet, with a durable capture journal."""
from datetime import datetime
from http.client import HTTPException
import os
from pathlib import Path
import re
import time
from uuid import UUID
from xml.etree.ElementTree import ParseError

import commit_artifacts as artifacts
import commit_inspection
import commit_journal
from commit_inspection import IDENTITY
from file_exchange import RepositoryHTTPError
from metadata_identifiers import class_id
from platform_profiles import version_parts
from repository_locks import owns_capture
import repository_commit_rpc as rpc


LOCK_FIELDS = ('captured', 'user_id', 'date_token')
CAPTURE = ('id', *LOCK_FIELDS, 'version')
AUTOMATIC_CAPTURE_SECONDS = 5
OBSERVATION_ERRORS = (ValueError, OSError, HTTPException, ParseError)


class CommitNotVisible(ValueError):
    pass


def _validate_descriptions(packet, sources):
    root = class_id('Configuration')
    language = class_id('Language')
    positioned_languages = {proof['id']: proof['position'] for proof in packet['verification']
                            if 'position' in proof and not proof['streams']}
    for row in [*sources.values(), *packet['descriptions'], *packet['requested']]:
        for field in ('id', *IDENTITY):
            UUID(row[field])
        if (not isinstance(row['name'], str) or type(row['pos']) is not int or row['pos'] < 0
                or row.get('deleted', False) is not False
                or any(not re.fullmatch('[0-9a-f]{40}', row[key]) for key in ('original', 'local'))):
            raise ValueError('Invalid commit descriptor')
    for row in packet['descriptions']:
        if row['id'] in sources:
            source = sources[row['id']]
            language_reordered = (row['class_id'] == language and row['name'] == source['name']
                                  and row['pos'] != source['pos']
                                  and positioned_languages.get(row['id']) == row['pos']
                                  and row['local'] == source['local'])
            if (any(row[key] != source[key] for key in (*IDENTITY, 'original'))
                    or row['local'] == row['original'] and not language_reordered):
                raise ValueError('Commit descriptor boundary differs from the source')
        elif row['class_id'] == root or row['original'] != row['local']:
            raise ValueError('Invalid new commit descriptor')
    if any(sources[oid]['class_id'] == root for oid in packet['removed_ids']):
        raise ValueError('Cannot remove the configuration root')


class Execution:
    def __init__(self, repository, params, config):
        self.repo = repository
        self.params = params
        self.config = config
        self.plan = artifacts.read_plan(params, config, verify_inputs=False)
        if not self.plan['ready']:
            raise ValueError('Approved plan is not ready')
        self.directory = self.plan['prepared_directory']
        self.checksum = self.plan['prepared_sha256']
        self.data = artifacts.verify_plan_inputs(self.plan)
        self.packet = self.data['packet']
        self.sources = {row['id']: row for row in self.data['sources']}
        _validate_descriptions(self.packet, self.sources)
        self.operation = Path(self.plan['operation_directory'])
        self.approved = params['plan_sha256']
        attempt = artifacts.unseal(self.operation / 'attempt.json')
        if attempt['plan_sha256'] != self.approved or attempt['packet_sha256'] != self.data['packet_sha256']:
            raise ValueError('Commit attempt differs from approval')
        self.label = dict(self.plan['label'])
        self.result = dict(committed=False, outcome_unknown=False, readback_verified=False, version=None,
                           phase='preflight_failed', operation_directory=str(self.operation), label=self.label,
                           baseline_updated=None, capture_cleanup=None, fully_completed=False)
        self.log = None
        self.captures = {}
        self.order = []
        self.user_id = self.plan['target']['user_id']
        self.old_version = self.packet['repository_version']
        self.legacy_capture_version = version_parts(self.repo.session.platform)[:3] <= (8, 5, 1)

    def save(self, state, capture=None, *, ordered=False, intent=None):
        if self.log is not None:
            self.log.append(state,capture,ordered=ordered,intent=intent)
            return
        snapshot = dict(state=state,captures=[],order=[],
                        created=[dict(id=row['id'], local=row['local']) for row in self.packet['descriptions']
                                 if row['id'] not in self.sources], connection=self.repo.session.bind_id,
                        directory=self.directory, baseline=self.directory, version=self.old_version,
                        recovery=self.data.get('baseline_update'))
        self.log = commit_journal.EventWriter(self.operation,self.approved,os.getpid(),snapshot)

    def _same_capture(self, expected, state):
        return (state is not None
                and (self.legacy_capture_version or state['version'] == expected['version'])
                and all(expected[key] == value for key, value in zip(
                    LOCK_FIELDS, (state['captured'], state['user'].lower(), state['date_token']))))

    def _owned(self, state, date):
        return owns_capture(state, self.user_id, date)

    def _preflight(self):
        now = commit_inspection.inspect(lambda: self.repo,
            dict(prepared_directory=self.directory, prepared_sha256=self.checksum), self.config, self.repo.work)
        approved = self.plan['captures']
        if (not now['ready'] or now['user_id'] != self.user_id or
                now['configuration_version'] != self.plan['configuration_version'] or len(approved) != len(now['captures'])
                or any(any(a[key] != b[key] for key in CAPTURE) for a, b in zip(approved, now['captures']))
                or [row['id'] for row in approved] != list(self.sources)):
            raise ValueError('Commit preflight changed after approval')
        return approved

    def _capture(self, approved):
        self.result['phase'] = 'capturing'
        self.save('Подготовка')
        for expected in approved:
            oid = expected['id']
            state = self.repo.capture_state(oid, capture_version=True)
            if not self._same_capture(expected, state):
                raise ValueError('Capture state changed before acquisition')
            # An addressed legacy counter describes the lock. The approved
            # content descriptor stays valid while the repository head agrees.
            self.repo.check_version(self.old_version)
            new = not state['captured']
            entry = dict(id=oid, new=new, date='' if new else state['date_token'][1:], version=expected['version'])
            self.captures[oid] = entry
            if new:
                self.order.append(oid)
            self.save('Подготовка',entry,ordered=new,intent='capture' if new else None)
            if new:
                rpc.revise(self.repo, self.sources[oid], capture=True)
                state = self.repo.capture_state(oid, capture_version=True)
                if (state is None or not state['captured'] or state['user'].lower() != self.user_id
                        or not state['date_token'][1:]
                        or not self.legacy_capture_version and state['version'] != entry['version']):
                    raise ValueError('Repository did not confirm the capture')
                entry['date'] = state['date_token'][1:]
                self.save('Подготовка',entry)
        ids = set(self.sources)
        descriptions, states = self.repo.described_state(ids, allow_missing=False,
                        additional_ids=self.packet['new_ids'], full_statistics=True)
        for oid, source in self.sources.items():
            state = states[oid]
            if (not self._owned(state, self.captures[oid]['date']) or
                    any(source[key] != descriptions[oid][key] for key in commit_inspection.SOURCE_FIELDS)):
                raise ValueError('Source or capture changed before sending')
        if states.keys() != ids:
            raise ValueError('A new object UUID already exists')
        self.repo.check_version(self.old_version)
        self.save('Готово')

    def _confirmed(self):
        version = self.repo.session.version()
        if version == self.old_version:
            raise CommitNotVisible('Repository did not advance after the write')
        expected = set(self.packet['changed_ids'] + self.packet['new_ids'])
        current, states = self.repo.described_state(expected, allow_missing=True,
                             additional_ids=self.packet['removed_ids'], full_statistics=True)
        observed = commit_inspection.target_state(self.packet, self.sources, version, current, states)
        if not observed['descriptors_match']:
            raise ValueError('Repository did not confirm the approved descriptors and removals')
        self.repo.check_version(version)
        return version, observed['version'], current

    def _confirm_lost_reply(self):
        for attempt in range(2):
            try:
                version, number, current = self._confirmed()
                history = commit_inspection.verify_commit_history(self.repo, self.plan, self.packet, number)
                return version, number, current, history
            except (OSError, HTTPException, CommitNotVisible, RepositoryHTTPError) as error:
                if attempt or isinstance(error, RepositoryHTTPError) and error.status not in (502, 503, 504):
                    raise
                time.sleep(min(2, self.repo.session.check_deadline()))

    def _release_context(self, ids):
        if ids and not self.log.failed:
            try:
                version = self.repo.session.version()
                descriptions, states = self.repo.described_state(ids, allow_missing=True, full_statistics=True)
                self.repo.check_version(version)
                return version, descriptions, states
            except (ValueError, OSError, HTTPException, ParseError):
                # Cleanup of other objects is still possible after a failed
                # group read. A fallback only retries reading the description.
                pass
        return None, {}, {}

    def _recovered_capture(self, oid, found, history):
        date = found['date_token'][1:]
        created = datetime.fromisoformat(history['date'].removesuffix('Z'))
        acquired = datetime.fromisoformat(date.removesuffix('Z'))
        if not 0 <= (acquired-created).total_seconds() <= AUTOMATIC_CAPTURE_SECONDS:
            return False
        locked = self.repo.capture_state(oid, capture_version=True)
        expected = 1 if self.legacy_capture_version else history['number']
        return self._owned(locked, date) and locked['version'] == expected

    def _release(self, state, current=None, *, verified_version=None, pending=(), history=None):
        released, retained = [], []
        created = self.packet['new_ids'] if current is not None else []
        removed = set(self.packet['removed_ids']) if current is not None else set()
        group_version, descriptions, states = self._release_context(set(self.order) | set(created))
        if current is not None:
            for oid in created:
                if oid in self.captures:
                    continue
                if self.log.failed:
                    retained.append(oid)
                    continue
                try:
                    found = states.get(oid) if group_version is not None else self.repo.capture_state(oid)
                    if found is None:
                        raise ValueError('Cannot confirm the capture state of a created object')
                    if found['captured'] and found['user'].lower() == self.user_id:
                        if verified_version is not None and (history is None or group_version != verified_version
                                or not self._recovered_capture(oid, found, history)):
                            retained.append(oid)
                            continue
                        if found['version'] != current[oid]['version'] or not found['date_token'][1:]:
                            raise ValueError('Cannot confirm the automatic capture')
                        self.captures[oid] = dict(id=oid, new=True, date=found['date_token'][1:], version=found['version'])
                        self.order.append(oid)
                        self.save(state,self.captures[oid],ordered=True)
                except Exception:
                    retained.append(oid)
        for oid in reversed(self.order):
            entry = self.captures[oid]
            if self.log.failed:
                retained.append(oid)
                continue
            try:
                found = self.repo.capture_state(oid, capture_version=True)
                if found is None and oid not in removed:
                    raise ValueError('Cannot confirm that the capture is gone')
                if found and found['captured']:
                    if oid in pending:
                        raise ValueError('Previous capture write is still unconfirmed')
                    if not entry['date'] or not self._owned(found, entry['date']):
                        raise ValueError('Capture token changed or acquisition was not confirmed')
                    version = self.repo.session.version()
                    if verified_version is not None and version != verified_version:
                        raise ValueError('Repository advanced after cleanup readback')
                    description = descriptions.get(oid) if version == group_version else None
                    if description is None:
                        fresh, _ = self.repo.described_state({oid}, allow_missing=False, full_statistics=True)
                        description = fresh[oid]
                    self.save(state,entry,intent='release')
                    check = self.repo.capture_state(oid, capture_version=True)
                    if (not self._owned(check, entry['date'])
                            or history is not None and oid in created and self.legacy_capture_version
                            and check['version'] != 1
                            or not self.legacy_capture_version and description['version'] != check['version']):
                        raise ValueError('Capture changed before release')
                    self.repo.check_version(version)
                    rpc.revise(self.repo, description, capture=False, version=check['version'])
                    after = self.repo.capture_state(oid, capture_version=True)
                    if after is None or after['captured']:
                        raise ValueError('Repository did not confirm release')
                entry['new'] = False
                self.save(state,entry)
                released.append(oid)
            except Exception:
                retained.append(oid)
        return dict(released=released, retained=list(dict.fromkeys(retained)))

    def cleanup(self):
        number=artifacts.cleanup_version(self.operation)
        data=artifacts.unseal(self.operation/'journal.json')
        self.log,snapshot,send_recorded=commit_journal.EventWriter.resume(self.operation,data,self.approved)
        phases={'Помещено'} if number is not None else {'Отправка','ИсходНеизвестен','Помещено'}
        if (not send_recorded or snapshot['state'] not in phases or snapshot['directory']!=self.directory
                or snapshot['version']!=self.old_version):
            raise ValueError('Capture cleanup requires a journal for this confirmed commit')
        self.captures={entry['id']:entry for entry in snapshot['captures']}
        if self.captures.keys()-(self.sources.keys()|set(self.packet['new_ids'])):
            raise ValueError('Capture journal includes an object outside the approved plan')
        self.order=[oid for oid in snapshot['order'] if self.captures[oid]['new']]
        user,rights=commit_inspection._user(self.repo)
        if user!=self.user_id or rights==0 or self.repo.repository_id()!=self.plan['target']['repository_id']:
            raise ValueError('Capture cleanup repository, user or rights changed')
        version,observed,current=self._confirmed()
        history = None
        if number is None:
            history = commit_inspection.verify_commit_history(self.repo, self.plan, self.packet, observed)
        elif number!=observed:
            raise ValueError('Capture cleanup observed a different commit version')
        cleanup = self._verify_and_release(version, observed, current, history=history,
                                           pending=snapshot['pending'], resumed=True)
        result = dict(version=observed, readback_verified=True, capture_cleanup=cleanup)
        if self.label['status']=='planned':
            if not cleanup['retained']:
                try:
                    self._label(observed, resumed=True)
                except OBSERVATION_ERRORS:
                    pass
            result['label'] = self.label
        return result

    def _verify_and_release(self, version, number, current, *, history=None, pending=(), resumed=False):
        def confirm():
            self.result.update(committed=True, version=number, phase='verifying')
            self.save('Помещено')

        fresh = history is None and not resumed
        if fresh:
            confirm()
        commit_inspection.verify_native_readback(self.repo, self.packet, version, current)
        if not fresh:
            confirm()
        self.result.update(readback_verified=True, phase='cleanup')
        cleanup = self._release('Помещено', current, verified_version=None if fresh else version,
                                pending=pending, history=history)
        self.result['capture_cleanup'] = cleanup
        return cleanup

    def _label(self, version, *, resumed=False):
        self.result['phase'] = 'label'
        self.label['status'] = 'outcome_unknown'
        request = dict(mode='label_begin', plan_file=self.params['plan_file'], plan_sha256=self.approved, version=version)

        def observed():
            rows = list(commit_inspection._versions(self.repo, version, only_labels=False))
            if len(rows) != 1 or rows[0][1] != self.plan['comment']:
                raise ValueError('History does not confirm the commit for this label')
            return rows[0][2]

        name, comment = self.label['name'], self.label['comment']
        rows = observed()
        if not rows:
            artifacts.label_action(request, owner_pid=os.getpid(), resumed=resumed)
            rpc.write_label(self.repo, version, name, comment)
            rows = observed()
        if len(rows) != 1 or rows[0]['name'] != name or rows[0]['comment'] != comment:
            raise ValueError('Repository did not confirm the approved label')
        artifacts.label_action(dict(request, mode='label_verified', label=rows[0]), owner_pid=os.getpid(),
                               resumed=resumed)
        self.label.update(status='verified', observed=rows[0])

    def _advance(self):
        import agent_preparation
        import repository_baseline
        settings = self.data['baseline_update']
        _, state, _ = agent_preparation.refresh_cache(self.repo, dict(self.config, cache_directory=settings['cache_directory']))
        result = repository_baseline.advance(dict(settings, generation=state['generation']),
                                             packet_sha256=self.data['packet_sha256'])
        self.result['baseline_updated'] = result['updated']
        if not result['updated']:
            raise ValueError('Baseline did not advance')

    def run(self):
        try:
            approved = self._preflight()
            self.result['phase'] = 'staging'
            packet_path = Path(self.directory) / 'packet.bin'
            with rpc.prepare_request(self.repo, self.packet, self.sources, packet_path, self.data['packet_sha256'],
                                     self.plan['configuration_version'], self.plan['comment']) as request:
                self._capture(approved)
                self.save('Отправка')
                self.result['phase'] = 'sending'
                try:
                    rpc.send(self.repo, request)
                except OBSERVATION_ERRORS:
                    self.save('ИсходНеизвестен')
                    self.result['phase'] = 'recovering'
            if self.result['phase']=='recovering':
                version, number, current, history = self._confirm_lost_reply()
            else:
                version, number, current = self._confirmed()
                history = None
            cleanup = self._verify_and_release(version, number, current, history=history)
            if cleanup['retained']:
                raise ValueError('Capture cleanup incomplete')
            if self.label['status'] == 'planned':
                self._label(number)
            if self.data.get('baseline_update'):
                self.result.update(phase='baseline_update', baseline_updated=False)
                self._advance()
            self.result.update(phase='completed', fully_completed=self.label['status'] in ('verified', 'not_requested'))
            if 'partial_basis' in self.data:
                self.result.update(phase='baseline_refresh_required', fully_completed=False, baseline_updated=False)
        except Exception as error:
            phase = self.result['phase']
            self.result['failure_code'] = phase + '_failed'
            if isinstance(error,commit_inspection.NativeReadbackMismatch):
                self.result['native_readback'] = error.details()
            elif isinstance(error, artifacts.PacketContentMismatch):
                self.result['packet_preflight'] = error.details
            try:
                if phase in ('sending', 'recovering'):
                    self.result.update(committed=None, outcome_unknown=True, phase='outcome_unknown')
                    if phase=='sending':
                        self.save('ИсходНеизвестен')
                elif not self.result['committed'] and self.log is not None:
                    cleanup = self._release('Подготовка')
                    self.result['capture_cleanup'] = cleanup
                    self.save('ЗахватыНеОсвобождены' if cleanup['retained'] else 'Отменено')
            except (OSError,ValueError):
                self.result['journal_error'] = 'Cannot record the commit outcome in the local journal'
            if self.log is not None and self.log.failed:
                self.result['journal_error'] = 'Cannot record the commit outcome in the local journal'
        return self.result


def execute(repository, params, config):
    return Execution(repository, params, config).run()


def cleanup(repository, params, config):
    return Execution(repository, params, config).cleanup()
