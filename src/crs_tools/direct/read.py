"""Read-only operations of the direct OneScript client."""

import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from crs_tools.changes.direct_packet_graph import ROOT_CLASS, description
from crs_tools.repository.external_data import extract_many, version_index
from crs_tools.formats.native_metadata import ZERO, val
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository import repository_metadata
from crs_tools.repository.repository_objects import RepositoryObjects, encoded_snapshot


def _object_ids(values):
    if not isinstance(values, list):
        raise ValueError('Нужен массив UUID объектов.')
    object_ids = {str(UUID(value)) for value in values}
    if ZERO in object_ids or len(object_ids) != len(values):
        raise ValueError('Нулевой или повторный UUID объекта.')
    return object_ids


def _snapshot_fields(index,obj):
    oid=str(UUID(obj['id']))
    _,meta,body,_=next(index.select({oid}))
    raw=index.payloads[meta]
    fields=repository_metadata.documents(raw,oid)[0]
    if (val(fields[2]).lower()!=obj['class_id'].lower()
            or int(val(fields[5]))!=obj['version'] or int(val(fields[6]))!=obj['own_version']):
        raise ValueError('Снимок не соответствует классу или версии запрошенного объекта.')
    payload=index.payloads[body]
    if not payload:
        raise ValueError('Пустое содержимое объекта в пакете снимков.')
    return dict(metadata=raw.decode('utf-8-sig'),data=base64.b64encode(payload).decode('ascii'))


def snapshot_fields(raw, obj):
    return _snapshot_fields(version_index(raw),obj)


def _current_descriptor(repository, obj):
    obj = description(obj, operation='read')
    oid = str(UUID(obj['id']))
    obj = dict(obj, id=oid)
    state = repository._statistics({oid}, full=False, allow_all_zero_versions=True).get(oid)
    if state is None:
        raise ValueError('Объект не найден в хранилище.')
    if state['version'] != obj['version']:
        raise ValueError('Описание объекта устарело. Получите описание его последней версии.')
    return obj


def _current_snapshot(repository, data):
    obj = _current_descriptor(repository, data['object'])
    version = repository.session.version()
    streams = [(row['name'], row['version']) for row in data.get('streams', [])]
    index = repository._receive_snapshots(repository.work / 'snapshot.bin', [(obj, streams)], version)
    fields = _snapshot_fields(index,obj)
    return dict(fields, snapshot=encoded_snapshot(index), version=version)


def run(data):
    mode = data['mode']
    if mode == 'read-snapshot-fields':
        return snapshot_fields(base64.b64decode(data['snapshot'], validate=True), data['object'])
    if mode == 'read-descriptions':
        ids = _object_ids(data['ids'])
        additional = _object_ids(data.get('additional', []))
        allow_missing = data['allow_missing']
        if type(allow_missing) is not bool:
            raise ValueError('Нужен булев признак отсутствующих объектов.')
        if ids & additional:
            raise ValueError('Повторный UUID в области проверки.')
        if not (ids or additional):
            return dict(descriptions=[], states=[])
    if mode == 'read-states':
        ids = None if data.get('ids') is None else _object_ids(data['ids'])
        if ids == set():
            return dict(states=[])

    args = data['connection']
    if args['digest'] is None:
        raise ValueError('Для работы с объектами сначала подключитесь к хранилищу.')
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    session.bind_id = str(UUID(data['bind_id']))
    if mode == 'read-version':
        return dict(version=session.version())

    with TemporaryDirectory(prefix='crs-read-') as folder:
        repository = RepositoryObjects(session, folder)
        if mode == 'read-version-file':
            path = Path(data['path'])
            if path.exists():
                raise ValueError('Нужен путь нового файла версии.')
            return repository.download_version(session.version(), path)
        if mode == 'read-snapshot':
            return _current_snapshot(repository, data)
        if mode == 'read-metadata-classes':
            from crs_tools.metadata.metadata_classes import catalog

            obj = data['object']
            if str(UUID(obj['class_id'])) != ROOT_CLASS:
                raise ValueError('Каталог классов читается из корня конфигурации.')
            snapshot = _current_snapshot(repository, data)
            return catalog(dict(object_id=obj['id'], platform=session.platform,
                                repository_version=snapshot['version'], snapshot=snapshot['snapshot']))
        if mode == 'read-external':
            obj = _current_descriptor(repository, data['object'])
            version = session.version()
            index = repository.read_snapshot(obj, version, with_streams=True)
            result = extract_many(index, {obj['id']})[obj['id']]
            repository.check_version(version)
            return result
        if mode == 'read-repository-id':
            return dict(id=repository.repository_id())
        if mode == 'read-description':
            oid, = _object_ids([data['id']])
            return dict(description=repository.descriptions({oid})[oid])
        if mode == 'read-state':
            oid = str(UUID(data['id']))
            found = repository._statistics({oid}, full=False, allow_all_zero_versions=True)
            return dict(states=list(found.values()))
        if mode == 'read-states':
            found = repository._statistics(ids, full=True, allow_all_zero_versions=True)
            return dict(states=list(found.values()))
        version = session.version()
        descriptions, states = repository.described_state(ids, allow_missing=allow_missing,
            additional_ids=additional, full_statistics=True, allow_additional_version_zero=True)
        repository.check_version(version)
        return dict(descriptions=list(descriptions.values()), states=list(states.values()))
