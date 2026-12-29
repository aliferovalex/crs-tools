"""Shared native RPCs for repository user records."""

from uuid import UUID, uuid4
from xml.etree import ElementTree as ET
from xml.parsers import expat

from crs_tools.repository.file_exchange import NS, RepositoryHTTPError
from crs_tools.repository.repository_connection import RepositorySession, password_digest


ROLES = {'read_only': '0', 'developer': '1', 'developer_extended': '5', 'admin': '32773'}
ROLE_BY_RIGHTS = {value: key for key, value in ROLES.items()}
ROLE_BY_RIGHTS['65535'] = 'admin'
STATISTICS = 'DevDepot_devObjectsStatistic'
MUTATIONS = {
    'create': 'UserManager_addUser',
    'update': 'UserManager_changeUser',
    'delete': 'UserManager_removeUser',
    'restore': 'UserManager_resurrectUser',
}
FIND_USER = 'UserManager_depotUserByName'


class UserRequestRejected(ValueError):
    pass


def _reply(session, method, build_params, *, include_online=False, identity_only=False, names_only=False):
    reading_users = method == STATISTICS
    finding_user = method == FIND_USER
    parser = expat.ParserCreate(namespace_separator='|')
    stack = []
    users = {}
    row = {}
    user_maps = 0
    has_exception = False
    exception_depth = None

    required = {'id', 'rights', 'removed'}
    if not identity_only:
        required.add('name')

    def read_row():
        if not required <= row.keys():
            raise ValueError('Incomplete repository user')
        identity = UUID(row['id'])
        identifier = str(identity)
        rights = row['rights']
        deleted, online = row['removed'], row.get('online', 'false')
        if (reading_users and identifier != str(UUID(row.get('first', ''))) or identifier in users or
                not rights.isascii() or not rights.isdecimal() or int(rights) > 2**32-1 or
                deleted not in ('true', 'false', '1', '0') or online not in ('true', 'false', '1', '0')):
            raise ValueError('Invalid repository user')
        if identity_only:
            if deleted in ('true', '1') or identity.int == 0:
                raise ValueError('Invalid or removed repository user')
            users[identifier] = (identifier, int(rights))
            return
        public = dict(id=identifier, name=row['name'], role=ROLE_BY_RIGHTS.get(rights, 'unknown'),
                      rights=rights, deleted=deleted in ('true', '1'))
        if include_online:
            public['online'] = online in ('true', '1')
        users[identifier] = (public, row.get('password'))

    def start(tag, attrs):
        nonlocal row, user_maps, has_exception, exception_depth
        namespace, _, name = tag.rpartition('|')
        if namespace != NS or len(stack) >= 64:
            raise ValueError('Invalid repository user response')
        stack.append(name)
        if len(stack) == 1:
            if name not in ('call_return', 'call_exception'):
                raise ValueError('Invalid repository response root')
            has_exception = name == 'call_exception'
        if stack == ['call_return', 'ok'] and attrs.get('value') not in ('true', '1'):
            has_exception = True
        if exception_depth is None and name in ('exc', 'exception'):
            exception_depth = len(stack)
        if reading_users and stack[:2] == ['call_return', 'users']:
            branch = stack[2:]
            if not branch:
                user_maps += 1
                if user_maps > 1:
                    raise ValueError('Duplicate repository user map')
                return
            entry = ['value', 'second']
            if branch == ['value']:
                row = {}
            field = branch == ['value', 'first'] or branch[:-1] in (entry, entry + ['info'])
        elif finding_user and stack[:2] == ['call_return', 'user']:
            if len(stack) == 2:
                if users:
                    raise ValueError('Duplicate repository user')
                row = {}
            if identity_only:
                if stack[2:] == ['info']:
                    if 'info' in row:
                        raise ValueError('Duplicate repository user info')
                    row['info'] = True
                if name not in required:
                    return
                if stack[2:-1] != ([] if name == 'removed' else ['info']):
                    raise ValueError('Invalid repository identity field')
            field = stack[2:-1] in ([], ['info'])
        else:
            return
        if field and name in ('first', 'id', 'name', 'rights', 'password', 'removed', 'online'):
            if name in row or 'value' not in attrs:
                raise ValueError('Invalid repository user field')
            row[name] = None if names_only and name == 'password' else attrs['value']

    def end(_tag):
        nonlocal exception_depth
        if (reading_users and stack == ['call_return', 'users', 'value'] or
                finding_user and stack == ['call_return', 'user']):
            read_row()
        if exception_depth == len(stack):
            exception_depth = None
        stack.pop()

    def text(value):
        nonlocal has_exception
        if exception_depth is not None and value.strip():
            has_exception = True

    def reject_doctype(*_):
        raise ValueError('Unexpected DTD in repository response')

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        session.receive(method, lambda chunk: parser.Parse(chunk, False), build_params)
        parser.Parse(b'', True)
    except expat.ExpatError:
        raise ValueError('Malformed repository response XML') from None
    if has_exception:
        raise UserRequestRejected('Сервер отклонил запрос пользователей.')
    if reading_users and user_maps != 1:
        raise ValueError('Repository omitted the user map')
    return users


def _statistics(session, *, include_online=False, author_root=None, names_only=False):
    def params(root):
        refs = ET.SubElement(root, 'crs:objRefs')
        if author_root is not None:
            ET.SubElement(refs, 'crs:value', value=author_root)
        ET.SubElement(root, 'crs:removed', value='true')
    return _reply(session, STATISTICS, params, include_online=include_online, names_only=names_only)


def read_users(session, *, include_online=False):
    return _statistics(session, include_online=include_online)


def scoped_authors(session):
    return session.platform == '8.3.27.1936'


def author_names(session, *, component=None, required=(), login=None):
    """Resolve historical names only. The root filter is not a general statistics filter."""
    root = None
    if scoped_authors(session):
        ids = getattr(session, 'depot_info_ids', None)
        if isinstance(ids, dict) and ids:
            depot = UUID(ids['depotID'] or '') if 'depotID' in ids else None
            advertised = UUID(ids['rootID'] or '') if 'rootID' in ids else None
            if component is not None and (
                    (depot and str(depot) != component[0]) or
                    (advertised and component[1] and str(advertised) != component[1])):
                raise ValueError('Repository identity changed during author lookup')
            if depot and depot.int and advertised and advertised.int:
                root = str(advertised)
        if component is not None and component[1]:
            root = component[1]

    def names(oid):
        rows = _statistics(session, author_root=oid, names_only=True)
        return {uid: record['name'] for uid, (record, _) in rows.items()}

    if root:
        selected = names(root)
        if (all(selected.get(uid) for uid in required)
                and (login is None or any(n.casefold() == login.casefold() for n in selected.values()))):
            return selected
    return names(None)


def _lookup(session, name, *, identity_only):
    def params(root):
        ET.SubElement(root, 'crs:name', value=name)
    rows = _reply(session, FIND_USER, params, include_online=True, identity_only=identity_only)
    return next(iter(rows.values()), None)


def find_user(session, name):
    return _lookup(session, name, identity_only=False)


def current_user(session):
    """Read the session actor without retaining credentials or requesting the user map."""
    actor = _lookup(session, session.username, identity_only=True)
    if actor is None:
        raise ValueError('Unknown commit user')
    return actor


def write_user(session, operation, identifier, after, digest=None):
    def build(root):
        if operation in ('delete', 'restore'):
            ET.SubElement(root, 'crs:id', value=identifier)
            return
        user = ET.SubElement(root, 'crs:user')
        ET.SubElement(user, 'crs:id', value=identifier)
        ET.SubElement(user, 'crs:name', value=after['name'])
        ET.SubElement(user, 'crs:password', value=digest)
        ET.SubElement(user, 'crs:rights', value=after['rights'])

    _reply(session, MUTATIONS[operation], build)


def _onescript_fields(record):
    user, digest = record
    return dict(user, digest=digest)


def run(data):
    args = data['connection']
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    mode = data['mode']
    if mode == 'user-list':
        try:
            rows = read_users(session, include_online=True)
        except UserRequestRejected as error:
            return dict(users=[], diagnostic=str(error))
        return dict(users=[_onescript_fields(row) for row in rows.values()], diagnostic='')
    if mode == 'user-find':
        try:
            row = find_user(session, data['name'])
        except (RepositoryHTTPError, UserRequestRejected) as error:
            return dict(user=None, diagnostic=str(error))
        return dict(user=None if row is None else _onescript_fields(row), diagnostic='')

    operation = mode.removeprefix('user-')
    if operation in ('delete', 'restore'):
        write_user(session, operation, str(UUID(data['id'])), None)
    else:
        identifier = str(uuid4()) if operation == 'create' else str(UUID(data['id']))
        password = data.get('password')
        digest = data.get('previous_digest') if password is None else password_digest(password)
        if not isinstance(digest, str):
            raise ValueError('Не указан пароль или действующий хеш пользователя.')
        write_user(session, operation, identifier, data, digest)
    return {}
