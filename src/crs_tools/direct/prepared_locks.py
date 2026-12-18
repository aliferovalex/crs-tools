"""Repository capture review and execution for a direct preparation."""

from http.client import HTTPException
from uuid import UUID
from xml.etree.ElementTree import ParseError

from crs_tools.changes.commit_inspection import SOURCE_FIELDS
from crs_tools.changes.direct_packet_graph import description
from crs_tools.runtime.platform_profiles import version_parts
from crs_tools.repository.repository_commit_rpc import revise
from crs_tools.changes.repository_locks import owns_capture


READ_ERRORS = (ValueError, OSError, HTTPException, ParseError)


def verify_captures(states, captures, user, *, require_prior_date=True):
    for entry in captures:
        oid = entry['id']
        state = states.get(oid)
        if not owns_capture(state, user):
            raise ValueError('Не подтверждён собственный захват: ' + oid)
        if state['version'] != entry['version']:
            raise ValueError('Версия захваченного объекта изменилась: ' + oid)
        if not entry['date'] and (entry['new'] or require_prior_date):
            raise ValueError('Не подтверждена метка захвата: ' + oid)
        if entry['date'] and not owns_capture(state, user, entry['date']):
            raise ValueError('Захват был заменён: ' + oid)


def verify_release(state, entry, user):
    if not entry['date'] or not owns_capture(state, user, entry['date']):
        raise ValueError('Не подтверждён прежний владелец или метка захвата: ' + entry['id'])


def acquire(repository, snapshot, objects, user, save):
    if snapshot['state'] != 'Подготовка':
        raise ValueError('Подготовка захватов уже завершена.')
    existing = {row['id']: row for row in snapshot['captures']}
    version = snapshot['version']
    sources = {}
    for value in objects:
        obj = description(value, operation='capture')
        oid = str(UUID(obj['id']))
        sources[oid] = dict(obj, id=oid)
    if not sources:
        return
    if version is not None:
        repository.check_version(version)
    current, states = repository.described_state(set(sources), allow_missing=True, full_statistics=True)
    for oid, source in sources.items():
        state = states.get(oid)
        if oid not in current or any(source[key] != current[oid][key] for key in SOURCE_FIELDS):
            raise ValueError('Объект изменился перед захватом: ' + oid)
        if state['captured']:
            if not owns_capture(state, user):
                raise ValueError('Объект захвачен другим пользователем: ' + oid)
            if not state['date_token'][1:]:
                raise ValueError('Не подтверждена метка захвата: ' + oid)
    verify_captures(states, (existing[oid] for oid in sources if oid in existing), user)

    for oid, source in sources.items():
        if oid in existing:
            continue
        state = states[oid]
        new = not state['captured']
        if not new and repository.capture_state(oid) != state:
            raise ValueError('Состояние объекта изменилось перед захватом: ' + oid)
        date = '' if new else state['date_token'][1:]
        entry = dict(id=oid, new=new, date=date, version=source['version'])
        snapshot['captures'].append(entry)
        if new:
            snapshot['order'].append(oid)
        save()
        if new:
            try:
                if version is not None:
                    repository.check_version(version)
                if repository.capture_state(oid) != state:
                    raise ValueError('Состояние объекта изменилось перед захватом: ' + oid)
            except READ_ERRORS:
                snapshot['captures'].pop()
                snapshot['order'].pop()
                save()
                raise
            revise(repository, source, capture=True)
            after = repository.capture_state(oid)
            if not owns_capture(after, user) or not after['date_token'][1:] or after['version'] != source['version']:
                raise ValueError('Сервер не подтвердил новый захват: ' + oid)
            entry['date'] = after['date_token'][1:]
            save()


def record_created(snapshot, descriptions, states, user, save):
    existing = {row['id'] for row in snapshot['captures']}
    for expected in snapshot['created']:
        oid = expected['id']
        state, descriptor = states.get(oid), descriptions.get(oid)
        if (oid in existing or not owns_capture(state, user) or not state['date_token'][1:]
                or descriptor is None or descriptor['version'] != state['version']
                or descriptor['local'][:32].lower() != expected['local'][:32].lower()):
            continue
        entry = dict(id=oid, new=True, date=state['date_token'][1:], version=state['version'])
        snapshot['captures'].append(entry)
        snapshot['order'].append(oid)
        save()


def release(repository, snapshot, user, save, *, created):
    entries = {row['id']: row for row in snapshot['captures']}
    result = dict(released=[], retained=[], errors=[])

    def retain(oid, error):
        result['retained'].append(oid)
        result['errors'].append(str(error))

    if created:
        candidates = [row['id'] for row in snapshot['created'] if row['id'] not in entries]
        try:
            states = repository.capture_states(set(candidates)) if candidates else {}
        except READ_ERRORS as error:
            for oid in candidates:
                retain(oid, error)
        else:
            for oid in candidates:
                if owns_capture(states.get(oid), user):
                    retain(oid, 'В журнале нет подтверждённой метки захвата созданного объекта: ' + oid)
    for oid in reversed(snapshot['order']):
        entry = entries[oid]
        if not entry['new']:
            continue
        try:
            current = repository.capture_state(oid)
            if current is not None and current['captured']:
                verify_release(current, entry, user)
                version = repository.session.version()
                fresh = repository.descriptions({oid})[oid]
                repository.check_version(version)
        except READ_ERRORS as error:
            retain(oid, error)
            continue
        if current is not None and current['captured']:
            save()
            try:
                # The durable intent precedes the final observed capture token.
                last = repository.capture_state(oid, capture_version=True)
                if (not owns_capture(last, user, entry['date'])
                        or version_parts(repository.session.platform)[:3] > (8, 5, 1)
                        and last['version'] != fresh['version']):
                    raise ValueError('Захват изменился перед снятием: ' + oid)
                revise(repository, fresh, capture=False, version=last['version'])
                after = repository.capture_state(oid)
                if after is None or after['captured']:
                    raise ValueError('Сервер не подтвердил снятие захвата: ' + oid)
            except READ_ERRORS as error:
                retain(oid, error)
                continue
        entry['new'] = False
        save()
        result['released'].append(oid)
    return result
