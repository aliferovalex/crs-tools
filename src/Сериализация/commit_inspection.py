"""Проверка артефакта помещения через RPC чтения."""
from contextlib import closing
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from uuid import UUID
from xml.etree.ElementTree import ParseError
from zlib import error as DeflateError

import commit_artifacts
import configuration_version
import external_data
from metadata_identifiers import class_id
import native_metadata as native
import repository_metadata
from repository_objects import MissingSnapshotStream, Q, _element, _value


SOURCE_FIELDS = ('original', 'local', 'version', 'own_version', 'class_id', 'parent_id', 'owner_id', 'name', 'pos')
IDENTITY = ('class_id', 'parent_id', 'owner_id')


def target_state(packet, sources, version, descriptions, states):
    matched, missing, different, numbers = [], [], [], set()
    width=40 if packet.get('source_metadata_revision')==6 else 32
    for target in packet['descriptions']:
        oid = target['id']
        row = descriptions.get(oid)
        source = sources.get(oid)
        if row is None:
            missing.append(oid)
        elif (source is not None and row['version'] <= source['version']
                or row['local'][:width] != target['local'][:width]
                or any(row[key] != target[key] for key in (*IDENTITY, 'name', 'pos'))):
            different.append(oid)
        else:
            matched.append(oid)
            numbers.add(row['version'])
    remaining = [oid for oid in packet['removed_ids'] if oid in states]
    matches = (version != packet['repository_version'] and len(numbers) == 1
               and not (missing or different or remaining))
    return dict(repository_version=version, version=next(iter(numbers)) if matches else None,
                descriptors_match=matches, matched_ids=matched, missing_ids=missing,
                different_ids=different, remaining_removed_ids=remaining)


class NativeReadbackMismatch(ValueError):
    def __init__(self, object_id, field, stream=None):
        super().__init__('Committed native contents differ from the reviewed packet')
        self.object_id = object_id
        self.field = field
        self.stream = stream

    def details(self):
        result = dict(status='mismatch', object_id=self.object_id, field=self.field)
        if self.stream is not None:
            result['stream'] = self.stream
        return result


def _retained_records(repository, packet):
    languages = {row['id']: row for row in packet.get('retained_language_verification', ())}
    proofs = {row['id']: row for row in packet.get('retained_form_verification', ())}
    proofs.update(languages)
    if not proofs:
        return {}, {}
    descriptions = repository.descriptions(set(proofs), allow_missing=True)
    missing = proofs.keys() - descriptions.keys()
    if missing:
        raise NativeReadbackMismatch(min(missing), 'missing_description')
    for oid, source in languages.items():
        for key in ('original', 'local', 'version', 'own_version'):
            if descriptions[oid][key] != source[key]:
                raise NativeReadbackMismatch(oid, key)
    return descriptions, proofs


def _verify_native_snapshots(repository, packet, version, descriptions, proofs):
    streams = {oid: {row['name'] for row in proof['streams'] if 'sha256' in row}
               for oid, proof in proofs.items()}
    seen = set()
    try:
        with closing(repository.readback_snapshots(descriptions, version, streams)) as snapshots:
            for oid, index, scope in snapshots:
                if oid not in proofs or oid in seen:
                    raise ValueError('Unexpected object in readback snapshots')
                try:
                    commit_artifacts.verify_contents(index,oid,proofs[oid],descriptor_scope=scope,
                                                     source_metadata_revision=packet.get('source_metadata_revision'))
                except commit_artifacts.ReadbackMismatch as error:
                    raise NativeReadbackMismatch(oid, error.field, error.stream) from error
                seen.add(oid)
    except MissingSnapshotStream as error:
        raise NativeReadbackMismatch(error.object_id, 'streams', error.stream) from error
    missing = proofs.keys() - seen
    if missing:
        raise NativeReadbackMismatch(min(missing), 'missing_snapshot')


def verify_native_readback(repository, packet, version, descriptions):
    """Verify every approved body and stream against one repository version."""
    proofs = {row['id']: row for row in packet['verification']}
    if proofs.keys() != descriptions.keys():
        raise ValueError('Readback description coverage differs from the approved packet')
    retained, retained_proofs = _retained_records(repository, packet)
    _verify_native_snapshots(repository, packet, version, descriptions | retained, proofs | retained_proofs)
    repository.check_version(version)


def verify_retained_source_records(repository, packet, sources, version):
    """Check records whose original content is kept outside the written payload."""
    try:
        descriptions, proofs = _retained_records(repository, packet)
        if not proofs:
            return
        for proof in packet.get('retained_form_verification', ()):
            owner = sources[proof['parent_id']]
            proofs[proof['id']] = dict(proof, descriptor=commit_artifacts.form_service_path(owner, proof))
        _verify_native_snapshots(repository, packet, version, descriptions, proofs)
    except NativeReadbackMismatch as error:
        raise commit_artifacts.PacketContentMismatch(
            error.object_id, error.field, error.stream, evidence='source snapshot') from error


def observe_native_readback(repository, packet, version, descriptions):
    try:
        verify_native_readback(repository, packet, version, descriptions)
    except NativeReadbackMismatch as error:
        return error.details()
    except (ValueError, OSError, HTTPException, ParseError, DeflateError):
        return dict(status='unavailable')
    return dict(status='verified')


def verify_commit_history(repository,plan,packet,number):
    """Attribute an observed version to the approved operation after a lost reply."""
    from repository_history import History,HistoryStateError,version_identities

    history=History(repository.session,repository.work)
    rows=history.versions(number,include_file=False)
    if (len(rows)!=1 or rows[0]['user'].lower()!=plan['target']['user_id']
            or rows[0]['comment']!=plan['comment'] or rows[0]['version']!=plan['configuration_version']):
        raise HistoryStateError('History does not confirm the approved commit author, comment and configuration version',
                                'commit_history_conflict')
    version_identities(rows,first=number,last=number)
    objects=history.objects(number)
    observed={row['id']:row['deleted'] for row in objects}
    expected=dict.fromkeys(packet['changed_ids']+packet['new_ids'],False)|dict.fromkeys(packet['removed_ids'],True)
    if len(observed)!=len(objects) or observed!=expected:
        raise HistoryStateError('History does not confirm the approved commit object set','commit_history_conflict')
    return rows[0]


def _attribute(node, name):
    value = node.find(Q + name)
    if value is None or 'value' not in value.attrib:
        raise ValueError('Missing commit inspection field: ' + name)
    return value.attrib['value']


def _user(repository):
    response = repository.xml_reply('UserManager_depotUserByName',
        lambda params: _value(params, 'name', repository.session.username))
    user = response.find(f'{Q}user')
    if user is None or _attribute(user, 'removed').lower() == 'true':
        raise ValueError('Unknown commit user')
    info = user.find(Q + 'info')
    if info is None:
        raise ValueError('Missing commit user info')
    user_id = str(UUID(_attribute(info, 'id')))
    rights = int(_attribute(info, 'rights'))
    if user_id == native.ZERO or rights < 0:
        raise ValueError('Invalid commit user identity or rights')
    return user_id, rights


def _configuration_version(repository, data, descriptions, version, directory):
    packet = data['packet']
    resolved = packet.get('version_code_resolved', False)
    if type(resolved) is not bool or resolved and not isinstance(packet.get('version_code'), str):
        raise ValueError('Invalid prepared configuration version')
    if resolved:
        return packet['version_code']
    root_class = class_id('Configuration')
    for row in packet['descriptions']:
        if row['class_id'] == root_class:
            return configuration_version.from_packet_file(Path(directory) / 'packet.bin', row['id'],
                                                          repository.session.platform, repository.work)

    root = descriptions[data['sources'][0]['id']]
    seen = set()
    while root['parent_id'] != native.ZERO:
        if root['id'] in seen or len(seen) >= 256:
            raise ValueError('Cyclic or excessive commit source ancestry')
        seen.add(root['id'])
        parent = root['parent_id']
        root = descriptions.get(parent) or repository.descriptions({parent})[parent]
    if root['class_id'] != root_class:
        raise ValueError('Commit configuration root is absent')
    snapshot = repository.read_snapshot(root, version, with_streams=False)
    (_, _, packed, _), = external_data.iter_native(snapshot, {root['id']}, partial_externals=True)
    return configuration_version.from_body(native.inflate(packed), root['id'], repository.session.platform)


def _versions(repository, number, *, only_labels):
    def params(root):
        selector = _element(root, 'filter')
        for name, value in (('mask', 0), ('beginDate', '0001-01-01T00:00:00'),
                            ('endDate', '0001-01-01T00:00:00'), ('beginVerNum', number), ('endVerNum', number)):
            _value(selector, name, value)
        for name in ('userIDs', 'objRefs'):
            _element(selector, name)
        _value(selector, 'recursive', 'false')
        _value(selector, 'labels', 'true')
        _value(selector, 'onlyLabels', 'true' if only_labels else 'false')
        _value(selector, 'configVersion', '')
        for name in ('externals', 'noExternals'):
            _element(selector, name)

    response = repository.xml_reply('DevDepot_devDepotVersions', params, authenticated=False)
    for entry in response.findall(f'{Q}versions/{Q}value/{Q}second'):
        info = entry.find(Q + 'info')
        if info is None:
            raise ValueError('Missing commit history info')
        version = int(_attribute(info, 'verNum'))
        if number != -1 and version != number:
            continue
        labels = []
        for label in entry.findall(Q + 'label'):
            label_version = int(_attribute(label, 'verNum'))
            if label_version != version:
                raise ValueError('Commit label version differs from history entry')
            date = datetime.fromisoformat(_attribute(label, 'date').removesuffix('Z'))
            labels.append(dict(name=_attribute(label, 'name'), comment=label.findtext(Q + 'comment', ''),
                version=version, user_id=_attribute(label, 'userID'), date=date.isoformat(timespec='seconds')))
        yield version, info.findtext(Q + 'comment'), labels


def verify_source_streams(repository, unresolved, packet, descriptions, version):
    """Resolve ambiguous active versions and verify retained streams at the source."""
    evidence = 'source snapshot'
    hashes = {(proof['id'], stream['name']): stream['sha256']
              for proof in packet['verification'] for stream in proof['streams'] if 'sha256' in stream}
    retained = {}
    for row in packet['externals']:
        if row['action'] == 0:
            oid, name = row['object_id'], row['name']
            if oid not in descriptions:
                raise commit_artifacts.PacketContentMismatch(oid, 'missing_description', name, evidence=evidence)
            retained.setdefault(oid, {})[name] = (row['version'], hashes.get((oid, name)))
    if not (unresolved or retained):
        return
    targets={row['id']:row for row in packet['descriptions']}
    owners={}
    for oid,name in unresolved.items():
        owner=oid
        seen=set()
        while owner not in descriptions:
            if owner in seen or owner not in targets:
                commit_artifacts.fail(f'Cannot verify the original stream metadata revision: {oid} {name}')
            seen.add(owner)
            owner=targets[owner]['parent_id']
        owners.setdefault(owner,(oid,name))
    requested = {oid: {name for name, (_, expected_hash) in retained.get(oid, {}).items()
                       if expected_hash is not None}
                 for oid in owners.keys() | retained.keys()}
    selected={oid:descriptions[oid] for oid in requested}
    found=set()
    try:
        with closing(repository.readback_snapshots(selected, version, requested)) as snapshots:
            for owner, storage, _ in snapshots:
                if owner not in selected or owner in found:
                    commit_artifacts.fail('Unexpected source snapshot while verifying streams')
                index = external_data.version_index(storage)
                (_, meta_hash, _, packed_hashes), = index.select({owner})
                metadata = repository_metadata.documents(index.payloads[meta_hash], owner)[0]
                revision = repository_metadata.revision(metadata)
                if owner in owners and revision != '5':
                    oid, name = owners[owner]
                    raise commit_artifacts.PacketContentMismatch(oid, 'stream_packed_sha1', name, evidence=evidence)
                versions = repository_metadata.stream_versions(metadata)
                for name, (expected_version, expected_hash) in retained.get(owner, {}).items():
                    if name not in versions:
                        raise commit_artifacts.PacketContentMismatch(owner, 'streams', name, evidence=evidence)
                    if versions[name] != expected_version:
                        raise commit_artifacts.PacketContentMismatch(owner, 'stream_version', name, evidence=evidence)
                    if expected_hash is None:
                        continue
                    if name not in packed_hashes:
                        raise commit_artifacts.PacketContentMismatch(owner, 'streams', name, evidence=evidence)
                    packed_hash = packed_hashes[name]
                    if revision == '6' and packed_hash != expected_version:
                        raise commit_artifacts.PacketContentMismatch(owner, 'stream_packed_sha1', name, evidence=evidence)
                    commit_artifacts.verify_stream_hash(index.payloads[packed_hash], owner, name, expected_hash,
                                                        evidence=evidence)
                found.add(owner)
    except MissingSnapshotStream as error:
        raise commit_artifacts.PacketContentMismatch(error.object_id, 'streams', error.stream, evidence=evidence) from error
    if found != selected.keys():
        commit_artifacts.fail(f'Missing source snapshot while verifying streams: {min(selected.keys() - found)}')


def inspect(open_repository, params, config, work_directory):
    directory = params['prepared_directory']
    data = commit_artifacts.artifact(directory, params['prepared_sha256'])
    commit_artifacts.compatible(data['binding'], config)
    packet = data['packet']
    strict = params.get('strict_source', True)
    if strict:
        commit_artifacts.validate_targets(packet)
        unresolved=commit_artifacts.validate_packet_metadata(directory, packet, work_directory)
    repository = open_repository()
    version = repository.session.version()
    repository_id = repository.repository_id()
    if repository_id != data['binding']['repository_id']:
        raise ValueError('Repository identity changed')
    user_id, rights = _user(repository)
    sources = {row['id']: row for row in data['sources']}
    selected = set(sources) if strict else set(packet['changed_ids'] + packet['new_ids'])
    additional = packet['new_ids'] if strict else packet['removed_ids']
    descriptions, states = repository.described_state(selected, allow_missing=True,
                                                       additional_ids=additional, full_statistics=True)
    captures, conflicts, observed = [], [], []
    tracked = sources if strict else [*sources, *packet['new_ids']]
    for oid in tracked:
        if oid not in states:
            if strict:
                conflicts.append(oid)
            continue
        state = states[oid]
        owner = state['user'].lower()
        captures.append(dict(id=oid, captured=state['captured'], user_id=owner,
                             date_token=state['date_token'], version=state['version']))
        row = descriptions.get(oid)
        if row is not None:
            observed.append(row)
        if strict and (state['captured'] and owner != user_id
                       or any(row[key] != sources[oid][key] for key in SOURCE_FIELDS)):
            conflicts.append(oid)
    if strict:
        conflicts.extend(oid for oid in data['packet']['new_ids'] if oid in states)
        if version != data['packet']['repository_version'] or rights == 0:
            conflicts.append('repository_version_or_permissions')
        if not conflicts:
            verify_source_streams(repository,unresolved,packet,descriptions,version)
            verify_retained_source_records(repository, packet, sources, version)
    code = _configuration_version(repository, data, descriptions, version, directory) if strict and not conflicts else None
    result = dict(repository_id=repository_id, user_id=user_id, configuration_version=code,
                  captures=captures, descriptions=observed, ready=not conflicts, conflicts=conflicts)
    if not strict:
        conditions = target_state(packet, sources, version, descriptions, states)
        result['postconditions'] = conditions
        if (params.get('verify_native') and conditions['descriptors_match']
                and params.get('readback_version', conditions['version']) == conditions['version']):
            conditions['native_readback'] = observe_native_readback(repository, packet, version, descriptions)
    if params.get('label_name'):
        wanted = params['label_name'].lower()
        result['labels'] = [row for _, _, rows in _versions(repository, -1, only_labels=True)
                            for row in rows if row['name'].lower() == wanted]
    if 'label_version' in params:
        result['version_labels'] = []
        for _, comment, rows in _versions(repository, params['label_version'], only_labels=False):
            result['commit_comment'] = comment
            result['version_labels'].extend(rows)
    repository.check_version(version)
    return result
