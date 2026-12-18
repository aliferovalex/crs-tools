"""Journal and lifecycle of a composed operation from the direct client."""

import copy
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zlib import error as DeflateError

from crs_tools.repository import repository_user_rpc
from crs_tools.direct import commit as direct_commit
from crs_tools.changes import direct_packet_graph as graph
from crs_tools.direct import workspace as direct_workspace
from crs_tools.changes import preparation_journal
from crs_tools.direct.prepared_locks import READ_ERRORS, acquire, record_created, release, verify_captures
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository.repository_objects import RepositoryObjects
from crs_tools.runtime.resource_limits import file_digest


OPERATION_ERRORS = READ_ERRORS + (KeyError, IndexError, TypeError, DeflateError)


@contextmanager
def preparation(repository, data, user):
    change = data.get('journal')
    if change is None:
        snapshot = copy.deepcopy(data['snapshot'])
        yield snapshot, lambda **_: None, None
        return

    directory = Path(change['directory']).resolve()
    owner = preparation_journal.process_identity(os.getppid())
    repository_id = repository.repository_id()
    if owner is None or len(directory.name) != 32:
        raise ValueError('Неверный владелец или каталог журнала подготовки.')
    with preparation_journal.locked(directory):
        record = preparation_journal.read(directory)
        binding = record['binding']
        if (directory.parent != Path(record['cache_directory']) / 'preparations'
                or record['owner'] != owner or record['revision'] != change['revision']
                or binding['user_id'] != user or binding['repository_id'] != repository_id
                or binding['platform'] != repository.session.platform):
            raise ValueError('Журнал подготовки изменился или относится к другому подключению.')
        snapshot = copy.deepcopy(record['snapshot'])
        if snapshot['connection'] != repository.session.bind_id:
            raise ValueError('Идентификатор подключения не совпадает с журналом подготовки.')

        def save(*, packet_file=None):
            preparation_journal.validate(snapshot)
            revision = record['revision'] + 1
            updated = dict(record, revision=revision, snapshot=copy.deepcopy(snapshot))
            if packet_file is not None:
                updated['packet_sha256'] = preparation_journal.save_packet_file(directory, record, packet_file)
            preparation_journal.write(directory, updated)
            record.update(updated)

        yield snapshot, save, record


def transition(snapshot, state, save):
    previous = snapshot['state']
    snapshot['state'] = state
    try:
        save()
    except READ_ERRORS:
        snapshot['state'] = previous
        raise


def packet_checksum(data, record):
    if record is None:
        return file_digest(Path(data['packet_file']))
    value = record.get('packet_sha256')
    if not value:
        raise ValueError('В журнале нет сохранённого пакета.')
    return value


def update_basis(repository, snapshot, checksum, *, confirmed):
    context = snapshot['recovery']
    if context is None:
        return dict(updated=False, committed=confirmed, error='У пакета нет контекста обновления основы.')
    try:
        return direct_workspace.advance(repository, dict(context=context, packet_sha256=checksum))
    except OPERATION_ERRORS as error:
        return dict(updated=False, committed=confirmed, error=str(error), receipt_id=context['receipt_id'])


def require_cleanup(result):
    if result['errors']:
        raise ValueError('Помещение подтверждено, но не сняты захваты: ' + ', '.join(result['retained']))


def install(repository, data, snapshot, user, save):
    if data['restored'] or snapshot['state'] != 'Подготовка':
        raise ValueError('Пакет подготовки уже установлен.')
    packet = data.get('packet')
    if packet is None:
        transition(snapshot, 'НетИзменений', save)
        return
    path = Path(data['packet_file'])
    direct_commit.validate_input(repository, packet, path)
    version = graph.guid(packet['repository_version'])
    if snapshot['version'] is not None and graph.guid(snapshot['version']) != version:
        raise ValueError('Версия пакета отличается от версии подготовки.')
    captures = snapshot['captures']
    capture_ids = {row['id'] for row in captures}
    sources = {graph.guid(row['id']) for row in packet['sources']}
    if not sources or not sources <= capture_ids:
        raise ValueError('Не захвачен объект итогового пакета.')
    direct_commit.ensure_version(repository, version)
    verify_captures(repository.capture_states(capture_ids), captures, user)
    direct_commit.ensure_version(repository, version)
    previous = snapshot.copy()
    snapshot.update(created=[dict(id=graph.guid(row['id']), local=row['local']) for row in packet['created']],
                    recovery=data.get('recovery'), state='Готово')
    try:
        save(packet_file=path)
    except OPERATION_ERRORS:
        snapshot.update(previous)
        raise


def commit(repository, data, snapshot, user, save, record, response):
    if data['restored'] or snapshot['state'] != 'Готово':
        raise ValueError('Подготовка не готова к помещению; повторная отправка запрещена.')
    checksum = packet_checksum(data, record)
    observed = {}
    def confirmed(descriptions, states):
        observed.update(descriptions=descriptions, states=states)

    try:
        result = direct_commit.execute(repository, data['packet'], Path(data['packet_file']), data['comment'],
            captures=snapshot['captures'], packet_sha256=checksum,
            before_send=lambda: transition(snapshot, 'Отправка', save), after_confirmation=confirmed)
    except OPERATION_ERRORS:
        if snapshot['state'] == 'Отправка':
            transition(snapshot, 'ИсходНеизвестен', save)
        raise
    response['result'] = result
    transition(snapshot, 'Помещено' if data['defer'] else 'ПомещеноОсноваНеОбновлена', save)
    record_created(snapshot, observed['descriptions'], observed['states'], user, save)
    response['basis'] = update_basis(repository, snapshot, checksum, confirmed=True)
    if not data['defer']:
        if not response['basis']['updated']:
            raise ValueError('Помещение подтверждено, основа не обновлена; захваты сохранены.')
        transition(snapshot, 'Помещено', save)
        require_cleanup(release(repository, snapshot, user, save, created=True))


def confirm(repository, data, snapshot, user, save, record, response):
    phase = snapshot['state']
    if phase not in ('ИсходНеизвестен', 'ПомещеноОсноваНеОбновлена'):
        raise ValueError('Нет неподтверждённого результата помещения или основы.')
    checksum = packet_checksum(data, record)
    response['basis'] = update_basis(repository, snapshot, checksum, confirmed=phase == 'ПомещеноОсноваНеОбновлена')
    if response['basis']['updated']:
        transition(snapshot, 'Помещено', save)
        require_cleanup(release(repository, snapshot, user, save, created=True))


def cancel(repository, snapshot, user, save):
    phase = snapshot['state']
    if phase in ('Отправка', 'ИсходНеизвестен'):
        raise ValueError('Сначала подтвердите результат помещения; захваты сохранены.')
    placed = phase in ('Помещено', 'ПомещеноОсноваНеОбновлена')
    result = release(repository, snapshot, user, save, created=placed)
    if not placed:
        transition(snapshot, 'ЗахватыНеОсвобождены' if result['errors'] else 'Отменено', save)
    return result


def perform(repository, data):
    user, _ = repository_user_rpc.current_user(repository.session)
    if user != str(UUID(data['user_id'])):
        raise ValueError('Текущий пользователь не совпадает с владельцем подготовки.')
    with preparation(repository, data, user) as (snapshot, save, record):
        response = dict(error='', result=None)
        try:
            operation = data['mode']
            if operation == 'preparation-acquire':
                acquire(repository, snapshot, data['objects'], user, save)
            elif operation == 'preparation-install':
                install(repository, data, snapshot, user, save)
            elif operation == 'preparation-verify':
                captures = snapshot['captures']
                verify_captures(repository.capture_states({row['id'] for row in captures}), captures, user)
            elif operation == 'preparation-cancel':
                response['result'] = cancel(repository, snapshot, user, save)
            elif operation == 'preparation-finish':
                if not data['defer'] or snapshot['state'] != 'Помещено':
                    raise ValueError('Нет подтверждённого отложенного помещения.')
                response['result'] = release(repository, snapshot, user, save, created=True)
            elif operation == 'preparation-commit':
                commit(repository, data, snapshot, user, save, record, response)
            elif operation == 'preparation-confirm':
                confirm(repository, data, snapshot, user, save, record, response)
            else:
                raise ValueError('Неизвестная операция подготовки.')
        except OPERATION_ERRORS as error:
            response['error'] = str(error)

        if record is not None:
            # The returned revision and snapshot always describe the last successful write.
            snapshot = record['snapshot']
            response['journal'] = dict(directory=str(Path(data['journal']['directory']).resolve()),
                                       revision=record['revision'])
        return dict(response, snapshot=preparation_journal.public_snapshot(snapshot))


def run(data):
    args = data['connection']
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    session.bind_id = str(UUID(data['bind_id']))
    with TemporaryDirectory(prefix='crs-preparation-locks-') as folder:
        return perform(RepositoryObjects(session, folder), data)
