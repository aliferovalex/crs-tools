"""Wire requests and response checks for approved repository writes."""
from collections import defaultdict

from crs_tools.formats.native_metadata import ZERO
from crs_tools.repository.repository_objects import Q, _element, _entry, _value, _write_description


INCOMPLETE = ('required', 'missing', 'changed', 'added', 'moved')
COMMIT = 'DevDepot_commitObjects'


def _check_envelope(response):
    if any((node.get('value') or '').strip() for name in ('exc', 'exception') for node in response.iter(Q + name)):
        raise ValueError('Repository rejected the write')
    if any(node.get('value', 'true') not in ('true', '1') for node in response.findall(Q + 'ok')):
        raise ValueError('Repository rejected the write')


def _response_result(response, *, allow_code_six=False):
    _check_envelope(response)
    results = response.findall(Q + 'result')
    if len(results) != 1:
        raise ValueError('Repository did not confirm the write')
    result = results[0]
    for name in INCOMPLETE:
        if result.findall(f'{Q}{name}/{Q}value'):
            raise ValueError('Repository returned incomplete write result')
    for row in result.findall(f'{Q}unprocessed/{Q}value'):
        first, second = row.find(Q + 'first'), row.find(Q + 'second')
        if (not allow_code_six or first is None or first.get('value') != '6'
                or second is not None and (len(second) or second.get('value') or (second.text or '').strip())):
            raise ValueError('Repository left unprocessed objects')
    return result


def revise(repository, description, *, capture, version=None):
    response = repository.xml_reply('DevDepot_reviseDevObjects',
        lambda root: revise_params(root, description, capture, version))
    check_revise_reply(response, description['id'])


def check_revise_reply(response, object_id):
    result = _response_result(response)
    requested = result.findall(f'{Q}requested/{Q}value/{Q}first')
    if not any(node.get('value', '').lower() == object_id for node in requested):
        raise ValueError('Repository did not acknowledge the requested capture')


def revise_params(root, description, capture, version=None):
    _value(root, 'revise', 'true' if capture else 'false')
    obj = description if version is None else dict(description, version=version)
    _write_description(_entry(_element(root, 'objects'), obj['id']), obj)


def commit_params(root, packet, sources, configuration_version, comment, *, features_override=None):
    _value(root, 'clientVerID', packet['repository_version'])
    _element(root, 'data')
    externals = defaultdict(list)
    for stream in packet['externals']:
        externals[stream['object_id']].append(stream)
    requested = _element(root, 'requested')
    for row in packet['requested']:
        _write_description(_entry(requested, row['id']), row, requested=True, keep_local=True)
    changes = _element(root, 'changes')
    for row in packet['descriptions']:
        change = _entry(changes, row['id'])
        _write_description(_element(change, '_super'), row, requested=True, keep_local=True)
        group = _element(change, 'externals')
        for stream in externals[row['id']]:
            cell = _entry(group, stream['name'])
            identity = _element(cell, '_super')
            _value(identity, 'name', stream['name'])
            _value(identity, 'verID', stream['version'])
            _value(cell, 'action', stream['action'])
    removed = _element(root, 'objectsToRemove')
    for oid in packet['removed_ids']:
        _write_description(_entry(removed, oid), sources[oid])
    _value(root, 'code', configuration_version)
    _element(root, 'comment').text = comment
    features = _element(root, 'features')
    if features_override is not None:
        for item in features_override:
            group = _entry(features, item['id'])
            for value in item['values']:
                _value(group, 'value', value)
        return
    for oid in packet['new_ids']:
        _entry(features, oid)
    created = set(packet['new_ids'])
    affected_parents = [sources[oid]['parent_id'] for oid in packet['removed_ids']]
    affected_parents.extend(row['parent_id'] for row in packet['descriptions'] if row['id'] in created)
    retained_languages={row['id'] for row in packet.get('retained_language_verification',())}
    affected_parents.extend(row['parent_id'] for row in packet['requested'] if row['id'] in retained_languages)
    for oid in dict.fromkeys(affected_parents):
        _entry(features, oid)


def prepare_request(repository, packet, sources, path, checksum, configuration_version, comment):
    return repository.session.prepare_payload(COMMIT,
        lambda root: commit_params(root, packet, sources, configuration_version, comment),
        path, checksum, repository.work)


def send(repository, request):
    reply = repository.xml_reply(COMMIT, prepared_request=request)
    _response_result(reply, allow_code_six=True)


def label_params(root, number, name, comment):
    _value(root, 'verNum', number)
    label = _element(root, 'label')
    _value(label, 'verNum', number)
    _value(label, 'userID', ZERO)
    _value(label, 'date', '0001-01-01T00:00:00')
    _value(label, 'name', name)
    _element(label, 'comment').text = comment


def write_label(repository, number, name, comment):
    _check_envelope(repository.xml_reply('DevDepot_createVersionLabel', lambda root: label_params(root, number, name, comment)))
