"""Import the supported single-object native commit envelope."""

import base64
import binascii
from pathlib import Path
from xml.etree import ElementTree as ET

from crs_tools.changes.commit_artifacts import check_packet_envelope
from crs_tools.changes.direct_packet_graph import VERSION, guid, require, validate_import_format
from crs_tools.repository.repository_commit_rpc import COMMIT
from crs_tools.repository.repository_objects import Q
from crs_tools.runtime import resource_limits as limits


def element(parent, name):
    nodes = parent.findall(Q + name)
    require(len(nodes) == 1, 'Неверное количество элементов ' + name + ' в пакете помещения.')
    return nodes[0]


def value(parent, name):
    return element(parent, name).get('value', '')


def descriptor(parent):
    identity = element(parent, '_super')
    version = element(parent, 'version')
    return dict(object_id=value(identity, 'id'), class_id=value(identity, 'classID'),
                original=value(version, 'original'), local=value(version, 'local'))


def stream_rows(change, oid, allowed):
    streams = []
    seen = set()
    group = change.findall(Q + 'externals')
    require(len(group) <= 1, 'Повторный раздел внешних потоков.')
    if not group:
        return streams
    for row in group[0]:
        require(row.tag == Q + 'value', 'Некорректное описание внешнего потока помещения.')
        entry = element(row, 'second')
        info = element(entry, '_super')
        name, version = value(info, 'name'), value(info, 'verID')
        action = int(value(entry, 'action'))
        owner, dot, _ = name.partition('.')
        require(value(row, 'first') == name and dot and owner in allowed
                and action in (0, 1) and VERSION.fullmatch(version),
                'Некорректное описание внешнего потока помещения.')
        require(name not in seen, 'Повторный внешний поток помещения.')
        seen.add(name)
        streams.append(dict(object_id=oid, name=name, version=version, action=action))
    return streams


def write_packet(node, path, repository_version):
    require(len(node) == 0, 'Некорректное содержимое data пакета помещения.')
    data = ''.join((node.text or '').split())
    budget = limits.get('packet_bytes')
    require(len(data) <= 4 * ((budget + 2) // 3), 'Некорректный бинарный пакет помещения.')
    size = 0
    header = data[:24]
    with Path(path).open('wb') as raw:
        for offset in range(0, len(data), 65536):
            part = data[offset:offset + 65536]
            require('=' not in part or offset + len(part) == len(data), 'Неверная кодировка пакета помещения.')
            try:
                decoded = base64.b64decode(part, validate=True)
            except binascii.Error:
                raise ValueError('Неверная кодировка пакета помещения.') from None
            size += len(decoded)
            require(size <= budget, 'Некорректный бинарный пакет помещения.')
            raw.write(decoded)
    check = check_packet_envelope(dict(bytes=size, header=header, repository_version=repository_version))
    require(not check['error_code'], 'Некорректный бинарный пакет помещения или UUID версии.')


def import_packet(data):
    owners = data['owners']
    require(isinstance(owners, list) and len(owners) <= 1024,
            'Нужен ограниченный список владельцев встроенных потоков.')
    for owner in owners:
        guid(owner)
    root = ET.fromstring(Path(data['input_file']).read_text(encoding='utf-8-sig'))
    require(root.tag == Q + 'call' and root.get('name') == COMMIT, 'Ожидался запрос DevDepot_commitObjects.')
    params = element(root, 'params')
    require(all(node.tag.startswith(Q) for node in params.iter()), 'Некорректное пространство имен параметров помещения.')
    removed = params.find(Q + 'objectsToRemove')
    require(removed is None or len(removed) == 0, 'Удаление объектов этим методом не поддерживается.')
    code = params.find(Q + 'code')
    require(code is None or not code.get('value', '').strip(), 'Непустой code помещения этим методом не поддерживается.')
    requested_rows = element(params, 'requested').findall(Q + 'value')
    change_rows = element(params, 'changes').findall(Q + 'value')
    require(len(requested_rows) == len(change_rows) == 1, 'Пакет должен содержать помещение ровно одного объекта.')
    oid = value(requested_rows[0], 'first')
    change = element(change_rows[0], 'second')
    requested = element(requested_rows[0], 'second')
    description = descriptor(requested)
    deleted = requested.find(Q + 'removed')
    require(deleted is None or deleted.get('value') == 'false', 'Удаление объектов этим методом не поддерживается.')
    require(description['object_id'] == oid == value(change_rows[0], 'first')
            and description == descriptor(element(change, '_super')),
            'Описания changes и requested не совпадают.')
    features = []
    for row in params.findall(f'{Q}features/{Q}value'):
        entries = element(row, 'second').findall(Q + 'value')
        if entries:
            require(value(row, 'first') == oid, 'Особенности относятся к другому объекту.')
            features.extend(entry.get('value', '') for entry in entries)
    result = dict(description, features=features, externals=stream_rows(change, oid, {*owners, oid}),
                  repository=root.get('alias', ''), platform=root.get('version', ''),
                  repository_version=value(params, 'clientVerID'))
    validate_import_format(result)
    write_packet(element(params, 'data'), data['packet_file'], result['repository_version'])
    return result
