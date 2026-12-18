"""Repository creation and unauthenticated server discovery."""

import re
from pathlib import Path
from tempfile import TemporaryFile
from xml.etree import ElementTree as ET

from crs_tools.repository.file_exchange import receive_rpc
from crs_tools.repository.repository_connection import _request, password_digest
from crs_tools.repository.repository_objects import Q, _element, _value, checked_root


ADMIN_OPEN = 'DevDepotAdmin_openDevDepot'
ADMIN_CREATE = 'DevDepotAdmin_createDevDepot'
TEMPLATE = Path(__file__).resolve().parents[2] / 'Макеты' / 'createDepot.txt'
SERVER_VERSION = re.compile(r'(?:версия|version).*?([1-9]\.\d\.\d{1,3}\.\d{1,5})', re.IGNORECASE)


def admin_params(root, method, fields):
    _value(root, 'alias', fields['ИмяХранилища'])
    if method == ADMIN_OPEN:
        _value(root, 'convert', 'false')
        return
    _value(root, 'rootID', 'c9dd0f2c-4ed0-484a-baad-56494aa67301')
    _value(root, 'adminName', fields['ИмяПользователя'])
    _value(root, 'adminPassword', fields['ХешПароляПользователя'])
    _value(root, 'code', '')
    _element(root, 'features')
    _element(_element(root, 'snapshots'), 'data').text = fields['ШаблонКонфигурации']
    _value(root, 'hashedVersionID', 'false')


def _exchange(url, method, alias, platform, fields, timeout):
    request = _request(method, alias, platform, None, None, None,
                       lambda root: admin_params(root, method, dict(fields, ИмяХранилища=alias)))
    with TemporaryFile() as response:
        receive_rpc(url, method, request, response.write, timeout=timeout)
        response.seek(0)
        root = ET.parse(response).getroot()
    if root.tag not in (Q + 'call_return', Q + 'call_exception'):
        raise ValueError('Некорректный ответ сервера хранилища.')
    return root


def version_from_error(message):
    match = SERVER_VERSION.search(message)
    return match.group(1) if match is not None else None


def server_version(url, *, timeout=60):
    root = _exchange(url, ADMIN_OPEN, 'getVersion', '0.0.0.0', {}, timeout)
    try:
        checked_root(root)
    except ValueError as rejected:
        version = version_from_error(str(rejected))
        if version is None:
            raise
        return version
    return '0.0.0.0'


def repository_exists(url, alias, platform, *, timeout=60):
    root = _exchange(url, ADMIN_OPEN, alias, platform, {}, timeout)
    try:
        checked_root(root)
    except ValueError as rejected:
        return dict(exists=False, diagnostic=str(rejected))
    return dict(exists=True, diagnostic='')


def create_repository(url, alias, platform, username, password, *, timeout=60):
    fields = dict(ИмяПользователя=username, ХешПароляПользователя=password_digest(password),
                  ШаблонКонфигурации=TEMPLATE.read_text(encoding='ascii'))
    checked_root(_exchange(url, ADMIN_CREATE, alias, platform, fields, timeout))
    return alias


def run(data):
    if data['mode'] == 'admin-version-text':
        return dict(version=version_from_error(data['message']))
    if data['mode'] == 'admin-password-digest':
        return dict(digest=password_digest(data['password']))
    url = data['url']
    if data['mode'] == 'admin-version':
        return dict(version=server_version(url))
    alias, platform = data['alias'], data['platform']
    if data['mode'] == 'admin-exists':
        return repository_exists(url, alias, platform)
    return dict(alias=create_repository(url, alias, platform, data['username'], data['password']))
