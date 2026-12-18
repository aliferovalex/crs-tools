"""Commit a direct-package packet once and verify its version descriptors."""

import base64
from pathlib import Path
import tempfile

from crs_tools.repository import repository_user_rpc
from crs_tools.changes.commit_artifacts import check_packet_envelope
from crs_tools.changes import configuration_version
from crs_tools.changes import direct_packet_graph as graph
from crs_tools.formats.native_metadata import ZERO
from crs_tools.direct.prepared_locks import verify_captures
from crs_tools.repository.repository_commit_rpc import COMMIT, commit_params, send
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.changes.native_history import History
from crs_tools.repository.repository_objects import RepositoryObjects
from crs_tools.runtime import resource_limits as limits


def version_code(repository, packet, path, *, read_current=False):
    resolved = packet['code_resolved']
    graph.require(type(resolved) is bool, 'Не определён источник версии конфигурации пакета.')
    if resolved:
        graph.require(isinstance(packet['code'], str), 'Нужна строковая версия конфигурации.')
        return packet['code']
    for row in packet['changes']:
        if graph.guid(row['class_id']) == graph.ROOT_CLASS:
            return configuration_version.from_packet_file(path, graph.guid(row['id']),
                                                          repository.session.platform, repository.work)
    root = packet['sources'][0]
    seen = set()
    while graph.guid(root['parent_id']) != ZERO:
        oid = graph.guid(root['id'])
        graph.require(oid not in seen and len(seen) < 256, 'Цикл родителей объекта помещения.')
        seen.add(oid)
        parent = graph.guid(root['parent_id'])
        root = repository.descriptions({parent})[parent]
    graph.require(graph.guid(root['class_id']) == graph.ROOT_CLASS, 'Не найден корень конфигурации помещения.')
    expected = graph.guid(packet['repository_version'])
    snapshot = History(repository.session, repository.work).snapshot(
        root, None if read_current else expected, with_streams=False)
    graph.require(expected == snapshot['version'], 'Хранилище изменилось при чтении версии конфигурации.')
    return configuration_version.read(dict(mode='snapshot', object_id=graph.guid(root['id']),
        platform=repository.session.platform, data=snapshot['snapshot'],
        original=root['original'], local=root['local']))['version_code']


def observed_rows(descriptions, states, ids):
    return [dict(id=oid, description=descriptions.get(oid), state=states.get(oid)) for oid in ids]


def ensure_version(repository, version):
    graph.require(repository.session.version() == version, 'Хранилище изменилось после подготовки пакета.')


def validate_input(repository, packet, path):
    graph.require(packet['repository'] == repository.session.alias and packet['platform'] == repository.session.platform,
                  'Пакет подготовлен для другого хранилища или платформы.')
    with path.open('rb') as binary:
        header = base64.b64encode(binary.read(18)).decode('ascii')
        size = binary.seek(0, 2)
    envelope = dict(header=header, bytes=size, repository_version=packet['repository_version'])
    if packet['operation'] != 'Импорт':
        envelope.update(platform=packet['platform'],
                        legacy_only=graph.policy(packet['operation'], packet['kind'])['ТолькоLegacy'])
    graph.require(not check_packet_envelope(envelope)['error_code'], 'Некорректный бинарный пакет помещения.')
    graph.validate(packet)


def execute(repository, packet, path, comment, *, captures=None, packet_sha256=None,
            before_send=None, after_confirmation=None):
    graph.require(isinstance(comment, str), 'Нужен строковый комментарий помещения.')
    validate_input(repository, packet, path)
    user, _ = repository_user_rpc.current_user(repository.session)
    sources = packet['sources']
    targets = packet['changes']
    source_ids = {graph.guid(row['id']) for row in sources}
    target_ids = {graph.guid(row['id']) for row in targets}
    graph.require(source_ids, 'У пакета нет исходных объектов.')
    version = graph.guid(packet['repository_version'])
    ensure_version(repository, version)
    descriptions, states = repository.described_state(source_ids, allow_missing=True,
        additional_ids=target_ids - source_ids, full_statistics=True, allow_additional_version_zero=True)
    ensure_version(repository, version)
    graph.validate_preflight(sources, targets, observed_rows(descriptions, states, source_ids | target_ids), user)

    code = version_code(repository, packet, path)
    ensure_version(repository, version)
    removed = {}
    if packet['group'] or packet['operation'] == 'Удаление':
        removed = {row['id']: row for row in packet['removed']}
    wire_packet = dict(packet, descriptions=targets, removed_ids=list(removed))
    with repository.session.prepare_payload(COMMIT,
            lambda root: commit_params(root, wire_packet, removed, code, comment,
                                       features_override=graph.features(packet)),
            path, packet_sha256 or limits.file_digest(path), repository.work) as request:
        if captures is not None:
            graph.require(source_ids <= {row['id'] for row in captures}, 'Один из исходных захватов отсутствует в журнале.')
            capture_ids = {row['id'] for row in captures}
            verify_captures(repository.capture_states(capture_ids), captures, user)
            ensure_version(repository, version)
        if before_send is not None:
            before_send()
        send(repository, request)

    remaining = set(map(graph.guid, removed))
    current = repository.session.version()
    descriptions, states = repository.described_state(target_ids, allow_missing=True,
        additional_ids=remaining, full_statistics=True, allow_additional_version_zero=True)
    ensure_version(repository, current)
    matched = graph.validate_confirmation(targets, sources, packet['removed'],
                                          observed_rows(descriptions, states, target_ids | remaining))
    if after_confirmation is not None:
        after_confirmation(descriptions, states)
    result = [descriptions[oid] for oid in matched]
    if packet['group']:
        return result
    expected = packet['root']['id'] if packet['operation'] == 'Удаление' else packet['object_id']
    for row in result:
        if row['id'] == graph.guid(expected):
            return row
    raise ValueError('Целевой объект не найден в подтверждённом результате помещения.')


def run(data):
    args = data['connection']
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    if data.get('bind_id'):
        session.bind_id = data['bind_id']
    with tempfile.TemporaryDirectory(prefix='crs-direct-commit-') as work:
        repository = RepositoryObjects(session, work)
        packet = data['packet']
        path = Path(data['packet_file'])
        if data['mode'] == 'commit-execute':
            return dict(result=execute(repository, packet, path, data['comment'], captures=data.get('captures')))
        return dict(version_code=version_code(repository, packet, path, read_current=True))
