"""Single-object lock operations shared by callers of the Python protocol."""

from tempfile import TemporaryDirectory
from uuid import UUID

from crs_tools.repository import repository_user_rpc
from crs_tools.changes.direct_packet_graph import description
from crs_tools.runtime.platform_profiles import version_parts
from crs_tools.repository.repository_commit_rpc import revise
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository.repository_objects import RepositoryObjects


def owns_capture(state, user, date=None):
    return (state is not None and state['captured'] and state['user'].lower() == user
            and (date is None or state['date_token'] == '@' + date))


def change_lock(repository, descriptor, *, capture):
    descriptor = description(descriptor, operation='capture' if capture else 'release')
    oid = str(UUID(descriptor['id']))
    descriptor = dict(descriptor, id=oid)
    user = repository_user_rpc.current_user(repository.session)[0] if capture else None
    state = repository.capture_state(oid)
    if state is None:
        raise ValueError('Объект не найден в хранилище.')
    if state['version'] != descriptor['version']:
        raise ValueError('Описание объекта устарело. Получите описание его последней версии.')

    version = None
    if not capture:
        if not state['captured']:
            return True
        user = repository_user_rpc.current_user(repository.session)[0]
        if not owns_capture(state, user):
            raise ValueError('Нельзя отменить захват объекта другим пользователем.')
        if version_parts(repository.session.platform)[:3] <= (8, 5, 1):
            locked = repository.capture_state(oid, capture_version=True)
            if not owns_capture(locked, user):
                raise ValueError('Собственный захват изменился перед отменой.')
            version = locked['version']

    revise(repository, descriptor, capture=capture, version=version)
    after = repository.capture_state(oid)
    if capture and not owns_capture(after, user):
        raise ValueError('Сервер не подтвердил захват объекта текущим пользователем.')
    if not capture and (after is None or after['captured']):
        raise ValueError('Сервер не подтвердил отмену захвата объекта.')
    return True


def run(data):
    args = data['connection']
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    session.bind_id = str(UUID(data['bind_id']))
    with TemporaryDirectory(prefix='crs-lock-') as folder:
        return dict(confirmed=change_lock(RepositoryObjects(session, folder), data['object'],
                                          capture=data['mode'] == 'lock-capture'))
