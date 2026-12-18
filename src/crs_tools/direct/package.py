"""Adapters from the direct OneScript package to the Python repository protocol."""

import base64
from pathlib import Path
import tempfile

from crs_tools.repository import file_exchange
from crs_tools.formats.native_metadata import ZERO
from crs_tools.runtime.platform_profiles import version_parts
from crs_tools.repository.repository_admin import ADMIN_OPEN, ADMIN_CREATE, admin_params
from crs_tools.repository.repository_commit_rpc import COMMIT, commit_params, label_params, revise_params
from crs_tools.repository.repository_connection import _request
from crs_tools.repository.repository_objects import _element, _snapshot_request, _value
from crs_tools.changes import direct_packet_graph as graph
from crs_tools.runtime import resource_limits as limits


STATS = 'DevDepot_devObjectsStatistic'
REVISE = 'DevDepot_reviseDevObjects'
UPDATE = 'DevDepot_updateObjects'
LABEL = 'DevDepot_createVersionLabel'
HISTORY = 'DevDepot_devDepotVersions'
USER_ADD = 'UserManager_addUser'
USER_CHANGE = 'UserManager_changeUser'
NO_PARAMS = {'DevDepot_latestVerID', 'DevDepot_depotInfo'}


def request_params(root, method, fields, data):
    if method in NO_PARAMS:
        return
    if method == 'DevDepot_versionObjects':
        _value(root, 'verNum', fields['НомерВерсии'])
    elif method == 'DevDepot_devObjectsVersionEx':
        _value(root, 'verNum', -1)
    elif method == 'DevDepot_updateInfo':
        _value(root, 'verID', ZERO)
    elif method == REVISE:
        capture = fields['Захватить']
        obj = graph.description(data['object'], operation='capture' if capture else 'release')
        revise_params(root, obj, capture, fields.get('НомерВерсииЗахвата'))
    elif method == UPDATE:
        streams = [(row['name'], row['version']) for row in fields.get('ВнешниеПотоки', [])]
        _snapshot_request(root, [(graph.description(data['object']), streams)], fields['ВерсияХранилища'])
    elif method == COMMIT:
        packet = data['packet']
        removed = {}
        if packet['group'] or packet['operation'] == 'Удаление':
            removed = {row['id']: row for row in packet['removed']}
        commit_params(root, dict(packet, descriptions=packet['changes'], removed_ids=list(removed)), removed,
                      fields.get('КодВерсии', packet['code']), fields['Комментарий'],
                      features_override=graph.features(packet))
    elif method == STATS:
        group = _element(root, 'objRefs')
        user_list = data.get('user_list', False)
        if not user_list and not fields.get('ПолнаяСтатистика', False):
            legacy = version_parts(fields['ВерсияПлатформы'])[:3] <= (8, 5, 1)
            if not legacy or fields.get('ВыборкаВерсииЗахвата', False):
                _value(group, 'value', fields['ИдентификаторОбъекта'])
        _value(root, 'removed', 'true' if user_list else 'false')
    elif method in (ADMIN_OPEN, ADMIN_CREATE):
        admin_params(root, method, fields)
    elif method == HISTORY:
        from crs_tools.changes.native_history import version_filter
        version_filter(root, fields.get('НомерВерсии', -1), only_labels=fields.get('ТолькоМетки', False))
    elif method == LABEL:
        label_params(root, fields['НомерВерсии'], fields['ИмяМетки'], fields['КомментарийМетки'])
    elif method in (USER_ADD, USER_CHANGE):
        user = _element(root, 'user')
        _value(user, 'id', fields['ИдентификаторОперации' if method == USER_ADD else 'ИдентификаторПользователя'])
        _value(user, 'name', fields['ИмяПользователя'])
        _value(user, 'password', fields['ХешНовогоПароля' if method == USER_ADD else 'ХешПароля'])
        _value(user, 'rights', fields['Роль'])
    elif method == 'UserManager_depotUserByName':
        _value(root, 'name', fields['ИмяПользователя'])
    elif method in ('UserManager_removeUser', 'UserManager_resurrectUser'):
        _value(root, 'id', fields['ИдентификаторПользователя'])
    else:
        raise ValueError('Unknown direct package RPC')


def build_request(data):
    method, fields = data['method'], data['fields']
    if method in (ADMIN_OPEN, ADMIN_CREATE):
        username = password = bind_id = None
    else:
        username = fields['ПользовательХранилища']
        password = fields.get('ХешПользователяХранилища', fields.get('ХешПароляПользователя'))
        bind_id = None if method == HISTORY or data.get('no_bind') else fields.get('ИдентификаторПодключения')
    return _request(method, fields['ИмяХранилища'], fields['ВерсияПлатформы'],
                    username, password, bind_id, lambda root: request_params(root, method, fields, data))


def write_commit_xml(xml, packet_path, output_path):
    start, marker, end = xml.partition(b'<crs:data />')
    if not marker:
        raise ValueError('Missing commit payload element')
    with Path(packet_path).open('rb') as packet:
        size = packet.seek(0, 2)
        if not 0 < size <= limits.get('packet_bytes'):
            raise ValueError('Invalid commit packet size')
        packet.seek(0)
        with Path(output_path).open('wb') as output:
            output.write(start + b'<crs:data>')
            for block in iter(lambda: packet.read(65535), b''):
                output.write(base64.b64encode(block))
            output.write(b'</crs:data>' + end)


def typed_response(data):
    from xml.etree import ElementTree as ET
    from crs_tools.repository.repository_commit_rpc import _response_result, check_revise_reply
    from crs_tools.repository.repository_objects import checked_root
    from crs_tools.changes.native_history import parse_objects

    mode, xml = data['mode'], data['xml']
    if '<!DOCTYPE' in xml or '<!ENTITY' in xml:
        raise ValueError('Unexpected DTD in repository response')
    root = checked_root(ET.fromstring(xml))
    namespace = '{'+file_exchange.NS+'}'
    if any(not node.tag.startswith(namespace) for node in root.iter()):
        raise ValueError('Invalid repository XML namespace')
    if mode == 'commit-response':
        _response_result(root, allow_code_six=True)
    elif mode == 'capture-response':
        check_revise_reply(root, graph.guid(data['object_id']))
    elif mode == 'version-response':
        nodes = root.findall('.//'+namespace+'verID')
        if len(nodes) != 1:
            raise ValueError('Missing or duplicate repository version')
        return dict(version=graph.guid(nodes[0].get('value', '')))
    elif mode == 'description-response':
        oid = graph.guid(data['object_id'])
        rows = [row for row in parse_objects(root) if row['id'] == oid]
        if len(rows) != 1:
            raise ValueError('Описание объекта отсутствует или повторяется в ответе сервера.')
        row = graph.description(rows[0], operation='read')
        if row['version'] != data['version']:
            raise ValueError('Номер версии в описании объекта не совпадает с состоянием хранилища.')
        return dict(description=row)
    elif mode == 'user-response':
        info = root.findall(f'{namespace}user/{namespace}info')
        if len(info) != 1:
            raise ValueError('Missing or duplicate repository user information')
        fields = {}
        names = {'id': 'Идентификатор', 'name': 'Имя', 'password': 'ХешПароля', 'rights': 'Права'}
        for node in info[0]:
            key = names.get(node.tag.removeprefix(namespace))
            if key is not None:
                if key in fields or 'value' not in node.attrib:
                    raise ValueError('Invalid repository user field')
                fields[key] = node.attrib['value']
        return fields
    return {}


def run(data):
    mode = data['mode']
    if mode in ('admin-version', 'admin-exists', 'admin-create', 'admin-version-text', 'admin-password-digest'):
        from crs_tools.repository import repository_admin
        return repository_admin.run(data)
    if mode in ('lock-capture', 'lock-release'):
        from crs_tools.changes import repository_locks
        return repository_locks.run(data)
    if mode in ('user-list', 'user-find', 'user-create', 'user-update', 'user-delete', 'user-restore'):
        from crs_tools.repository.repository_user_rpc import run as run_user_operation
        return run_user_operation(data)
    if mode in ('read-description', 'read-descriptions', 'read-state', 'read-states',
                'read-version', 'read-repository-id', 'read-version-file',
                'read-snapshot', 'read-snapshot-fields', 'read-external', 'read-metadata-classes'):
        from crs_tools.direct.read import run as run_read
        return run_read(data)
    if mode == 'connect':
        from crs_tools.repository.repository_connection import direct_connection
        return direct_connection(data)
    if mode.startswith('preparation-'):
        from crs_tools.direct.preparation import run as run_preparation
        return run_preparation(data)
    if mode.startswith('workspace-'):
        from crs_tools.direct.workspace import run as run_workspace
        return run_workspace(data)
    if mode.startswith('history-'):
        from crs_tools.build import repository_history
        return repository_history.run(data)
    if mode in ('commit-response', 'capture-response', 'version-response', 'description-response',
                'validate-description-response', 'user-response'):
        return typed_response(data)
    if mode == 'import-packet':
        from crs_tools.changes.direct_packet_import import import_packet
        return import_packet(data)
    if mode in ('commit-execute', 'commit-version-code'):
        from crs_tools.direct import commit as direct_commit
        return direct_commit.run(data)
    if mode == 'validate-object-description':
        graph.description(data['object'], operation=data['operation'])
        return {}
    if mode == 'validate-graph':
        from crs_tools.changes.commit_artifacts import check_packet_envelope
        code = check_packet_envelope(data['envelope'])['error_code']
        if code:
            raise ValueError({'invalid_packet': 'Некорректный бинарный пакет помещения.',
                              'invalid_version': 'Некорректная версия хранилища в пакете помещения.',
                              'unsupported_platform': 'Платформа не поддерживает операцию пакета.'}[code])
        if 'basis' in data:
            graph.source_versions(data['basis'])
        return graph.validate(data['packet'])
    if mode == 'graph-policy':
        return dict(policy=graph.policy(data['operation'], data['kind']))
    if mode == 'graph-parent-allowed':
        return dict(allowed=graph.parent_allowed(data['parents'], data['class_id']))
    if mode == 'graph-configuration':
        return graph.configuration_inputs(data['result'], data['snapshots'])
    if mode == 'graph-group':
        graph.group_members(data['parts'], data['result'])
        return {}
    if mode == 'graph-features':
        return dict(features=graph.features(data['packet']))
    if mode == 'validate-graph-externals':
        graph.validate_streams(data['packet'], require_new=data['require_new'])
        return {}
    if mode != 'request':
        raise ValueError('Unknown direct package operation')
    xml = build_request(data)
    if 'url' in data:
        with tempfile.TemporaryDirectory(prefix='crs-direct-request-') as folder:
            request = Path(folder) / 'request.xml'
            if data['method'] == COMMIT:
                write_commit_xml(xml, data['packet_file'], request)
            else:
                request.write_bytes(xml)
            return file_exchange.run(dict(mode='exchange', url=data['url'], request_file=request,
                                          output_file=data['output_file']))
    if data['method'] == COMMIT:
        write_commit_xml(xml, data['packet_file'], data['output_file'])
        return {}
    return dict(xml=xml.replace(b' />', b'/>').decode('utf-8'))
