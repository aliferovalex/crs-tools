"""Read-only repository metadata queries shared by the JSON CLI and MCP."""

from datetime import date
import re
from uuid import UUID


VERSION_BOUNDS = {'from_version', 'to_version'}
COMPARE_VERSIONS = {'before_version', 'after_version'}
VERSION_COMPARISON = 'history.compare'
OBJECT_COMPARISON = 'history.compare_object'
COMPARISON_FORMATS = ('xml', 'native')
MAINTENANCE_PREVIEW = 'history.maintenance_preview'
RELEASE_PREVIEW = 'locks.release_preview'
MAINTENANCE_OPERATIONS = ('rollback', 'truncate', 'merge')
DATE_PATTERN = r'[0-9]{4}-[0-9]{2}-[0-9]{2}'
QUERY_ACTIONS = (
    'history.versions', 'history.labels', 'history.object', VERSION_COMPARISON, OBJECT_COMPARISON,
    'history.export_cf', MAINTENANCE_PREVIEW, 'locks.list', RELEASE_PREVIEW, 'sessions.list',
    'objects.root_collections',
)


class PreviewError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def validate(action, params, *, allowed, fail, string, guid):
    if action == 'history.export_cf':
        string(params.get('output_file'), 'output_file')
        if 'version' not in params:
            fail('version is required')
        if 'expected_version_id' in params:
            params['expected_version_id'] = guid(params['expected_version_id'], 'expected_version_id')
    if action == VERSION_COMPARISON and 'content' in params and params['content'] not in COMPARISON_FORMATS:
        fail('content must be xml or native')
    if 'limit' in allowed:
        default_limit = 10 if action == VERSION_COMPARISON and 'content' in params else 100
        for key, default, low, high in [('offset', 0, 0, 10_000_000), ('limit', default_limit, 1, 1000)]:
            value = params.setdefault(key, default)
            if type(value) is not int or not low <= value <= high:
                fail(key + ' is out of range')
    for key in ('user', 'label'):
        if key in params:
            string(params[key], key)
    if 'config_version' in params:
        string(params['config_version'], 'config_version', empty=True)
    if action in ('history.object', OBJECT_COMPARISON, RELEASE_PREVIEW):
        params['object_id'] = guid(params.get('object_id'), 'object_id')
    if action == MAINTENANCE_PREVIEW:
        operation = params.get('operation')
        if operation not in MAINTENANCE_OPERATIONS:
            fail('operation must be rollback, truncate or merge')
        fields = params.keys() & (VERSION_BOUNDS | {'version'})
        if operation == 'merge':
            if fields != VERSION_BOUNDS:
                fail('merge requires from_version and to_version')
        elif fields != {'version'}:
            fail('rollback and truncate require version')
    if action == OBJECT_COMPARISON and params.setdefault('format', 'xml') not in COMPARISON_FORMATS:
        fail('format must be xml or native')
    if action in ('locks.list', 'sessions.list'):
        if 'user_id' in params:
            params['user_id'] = guid(params['user_id'], 'user_id')
        if 'user_name' in params:
            string(params['user_name'], 'user_name')
    if action in ('locks.list', 'sessions.list', 'history.versions'):
        if type(params.setdefault('include_user_names', False)) is not bool:
            fail('include_user_names must be a boolean')
    if action in ('locks.list', 'history.versions') and 'object_id' in params:
        params['object_id'] = guid(params['object_id'], 'object_id')
    if action == 'sessions.list':
        if type(params.setdefault('include_offline', False)) is not bool:
            fail('include_offline must be a boolean')
    if action in (VERSION_COMPARISON, OBJECT_COMPARISON):
        for key in sorted(COMPARE_VERSIONS):
            if key not in params:
                fail(key + ' is required')
    for key in VERSION_BOUNDS | COMPARE_VERSIONS | {'version'}:
        if key in params and (type(params[key]) is not int or not 1 <= params[key] <= 2**31 - 1):
            fail(key + ' must be a positive version number')
    for key in ('date_from', 'date_to'):
        if key not in params:
            continue
        value = string(params[key], key)
        try:
            if not re.fullmatch(DATE_PATTERN, value):
                raise ValueError()
            date.fromisoformat(value)
        except ValueError:
            fail(key + ' must be a calendar date in YYYY-MM-DD format')
    for start, end in (('date_from', 'date_to'), ('from_version', 'to_version')):
        if start in params and end in params and params[start] > params[end]:
            fail(start + ' must not be greater than ' + end)
    if action == MAINTENANCE_PREVIEW and params['operation'] == 'merge' and params['from_version'] == params['to_version']:
        fail('merge requires two distinct versions')


def page(field, rows, params, **context):
    offset, limit = params['offset'], params['limit']
    end = offset + limit
    return dict(context, total=len(rows), offset=offset,
                next_offset=end if end < len(rows) else None, **{field: rows[offset:end]})


def owner_page(session, field, rows, params):
    from crs_tools.agent.users import read_users

    user_id = params.get('user_id')
    user_name = params.get('user_name')
    if user_id is not None:
        rows = [row for row in rows if row['user_id'] == user_id]
    include_names = params['include_user_names']
    names = {}
    if (user_name is not None and rows) or (include_names and params['offset'] < len(rows)):
        names = {identifier: user['name'] for identifier, (user, _) in read_users(session).items()}
    if user_name is not None:
        matches = {identifier for identifier, name in names.items() if name.casefold() == user_name.casefold()}
        rows = [row for row in rows if row['user_id'] in matches]
    result = page(field, rows, params)
    if include_names:
        result[field] = [dict(row, user_name=names.get(row['user_id'])) for row in result[field]]
    return result


def authors(session, user, *, names=None):
    from crs_tools.repository.repository_user_rpc import author_names
    try:
        return {str(UUID(user))}
    except ValueError:
        found = author_names(session, login=user)
        if names is not None:
            names.update(found)
        return {oid for oid, name in found.items() if name.casefold() == user.casefold()}


def matches_label(row, label):
    return label is None or row['name'].casefold() == label.casefold()


def versions(history, session, params):
    user = params.get('user')
    names = {}
    author_ids = authors(session, user, names=names) if user is not None else None
    label = params.get('label')
    release = params.get('config_version')
    first = params.get('from_version', 1)
    last = params.get('to_version', 2**31 - 1)
    date_from = params.get('date_from', '')
    date_to = params.get('date_to', '9999-12-31')
    oid = params.get('object_id')

    def candidates():
        rows = history.versions(only_labels=label is not None, include_file=False, candidate_object=oid)
        matches = [row for row in rows
                   if first <= row['number'] <= last
                   and date_from <= row['date'][:10] <= date_to
                   and (release is None or row['version'] == release)
                   and (author_ids is None or row['user'].lower() in author_ids)
                   and (label is None or any(matches_label(item, label) for item in row['labels']))]
        return sorted(matches, key=lambda row: row['number'], reverse=True)

    result = candidates()
    if oid is not None and result:
        observed = result
        result = [row for row in observed if any(change['id'] == oid
                  for change in history.objects(row['number'], cache=False))]
        if candidates() != observed:
            raise PreviewError('The selected version history changed during the object scan', 'history_changed')
    answer = page('versions', result, params)
    if params.get('include_user_names') and answer['versions']:
        from crs_tools.repository.repository_user_rpc import author_names
        if not names:
            names = author_names(session, required={row['user'].lower() for row in answer['versions']})
        answer['versions'] = [dict(row, user_name=names.get(row['user'].lower())) for row in answer['versions']]
    return answer


def labels(history, params):
    rows = [item for row in history.versions(params.get('version'), only_labels=True, include_file=False)
            for item in row['labels'] if matches_label(item, params.get('label'))]
    return page('labels', sorted(rows, key=lambda row: (-row['number'], row['name'].casefold())), params)


def maintenance_preview(history, params, profile):
    from crs_tools.formats.commit_json import canonical_hash
    from crs_tools.changes.direct_packet_graph import guid
    from crs_tools.formats.native_metadata import ZERO

    target = history.repository.review_target(profile)
    versions = sorted(history.versions(include_file=False), key=lambda row: row['number'])
    by_number = {}
    version_ids = set()
    for row in versions:
        number, identifier = row['number'], guid(row['id'])
        if (number < 1 or number in by_number or identifier == ZERO or identifier in version_ids
                or any(label['number'] != number for label in row['labels'])):
            raise PreviewError('The repository returned ambiguous version or label records', 'invalid_history')
        version_ids.add(identifier)
        by_number[number] = dict(row, id=identifier)

    operation = params['operation']
    if operation == 'merge':
        start, end = params['from_version'], params['to_version']
    else:
        start = end = params['version']
    if start not in by_number or end not in by_number:
        raise PreviewError('The selected boundary version was not found', 'version_not_found')

    first = by_number[versions[0]['number']]
    latest = by_number[versions[-1]['number']]
    expected_first, expected_latest = first, latest
    replacement_count = 0
    if operation == 'rollback':
        affected = [row for number, row in by_number.items() if number > end]
        expected_latest = by_number[end]
    elif operation == 'truncate':
        affected = [row for number, row in by_number.items() if number < start]
        expected_first = by_number[start]
    else:
        affected = [row for number, row in by_number.items() if start <= number <= end]
        replacement_count = 1
        if first['number'] == start:
            expected_first = None
        if latest['number'] == end:
            expected_latest = None

    def identity(row):
        return None if row is None else dict(number=row['number'], id=row['id'])

    observation = dict(repository_id=target['repository_id'], target=target, operation=operation,
                       first_version=first, latest_version=latest,
                       selected_versions=[by_number[number] for number in sorted({start, end})],
                       affected_labeled_versions=sum(bool(row['labels']) for row in affected),
                       effect=dict(no_op=not affected,
                                   first_version=identity(expected_first),
                                   latest_version=identity(expected_latest),
                                   remaining_versions=len(versions) - len(affected) + replacement_count,
                                   replacement_versions=replacement_count))
    digest = canonical_hash([MAINTENANCE_PREVIEW, 3, observation, list(by_number.values())])
    return page('affected_versions', affected, params, **observation, snapshot_sha256=digest)


def release_preview(repository, object_id, profile):
    from crs_tools.formats.commit_json import canonical_hash

    target = repository.review_target(profile)
    locks = repository.locks(object_id)
    if not locks:
        raise PreviewError('The selected object has no observed capture', 'lock_not_found')
    capture, = locks
    active_sessions = next((row['active_sessions'] for row in repository.sessions()
                            if row['user_id'] == capture['user_id']), 0)
    if repository.locks(object_id) != locks:
        raise PreviewError('The capture changed during inspection', 'lock_changed')
    observation = dict(repository_id=target['repository_id'], target=target,
                       capture=capture, active_sessions=active_sessions)
    return dict(observation, snapshot_sha256=canonical_hash([RELEASE_PREVIEW, 2, observation]))


def object_history(history, params):
    from crs_tools.changes.native_history import version_identities

    oid = params['object_id']
    versions = history.versions(include_file=False, candidate_object=oid)
    first = params.get('from_version', 1)
    latest = max((row['number'] for row in versions), default=0)
    last = min(params.get('to_version', latest), latest)
    selected = version_identities(versions, first=first, last=last)
    rows = [dict(repository_version=number, repository_version_id=selected[number], object=row)
            for number in sorted(selected, reverse=True)
            for row in history.objects(number, cache=False) if row['id'] == oid]
    if selected:
        history.check_version_identities(selected, first=first, last=last, candidate_object=oid)
    return page('changes', rows, params, object_id=oid)


def comparison(history, versions, params, *, executable=None):
    from crs_tools.changes.native_history import DIFF_FIELDS, version_identities

    before, after = params['before_version'], params['after_version']
    format = params.get('content')
    low, high = sorted((before, after))
    selected_versions = version_identities(versions, last=high)
    if before not in selected_versions or after not in selected_versions:
        raise ValueError('Repository versions for comparison were not found')
    numbers = sorted(selected_versions, reverse=True)
    right, left = {}, {}
    for number in numbers:
        if low < number <= high:
            for row in history.objects(number, cache=False):
                right.setdefault(row['id'], row)
    missing = set(right)
    for number in numbers:
        if not missing:
            break
        if number <= low:
            for row in history.objects(number, cache=False):
                if row['id'] in missing:
                    left[row['id']] = row
                    missing.remove(row['id'])
    result = []
    for oid in sorted(right):
        earlier, later = left.get(oid, {}), right[oid]
        old = None if not earlier or earlier['deleted'] else earlier
        new = None if later['deleted'] else later
        if before > after:
            old, new = new, old
        if old == new:
            continue
        action = 'added' if old is None else 'removed' if new is None else 'modified'
        fields = [dict(field=key, before=(old or {}).get(key), after=(new or {}).get(key))
                  for key in DIFF_FIELDS.values() if (old or {}).get(key) != (new or {}).get(key)]
        result.append(dict(object_id=oid, action=action, before=old, after=new, fields=fields))
    result = page('changes', result, params, before_version=before, after_version=after,
                  before_version_id=selected_versions[before], after_version_id=selected_versions[after])
    if format:
        client_version = history.repository.session.version() if result['changes'] else None
        for row in result['changes']:
            row['content'] = history.compare_content(row['object_id'], before, after, row['before'],
                                                      row['after'], numbers, format, executable=executable,
                                                      client_version=client_version)
    history.check_version_identities(selected_versions, last=high)
    return result


def run(session, folder, action, params, *, profile, executable=None, cache_directory=None):
    from crs_tools.build.repository_history import History
    from crs_tools.repository.repository_objects import RepositoryObjects

    if action == 'objects.root_collections':
        return root_collections(RepositoryObjects(session, folder), cache_directory)
    if action == RELEASE_PREVIEW:
        return release_preview(RepositoryObjects(session, folder), params['object_id'], profile)
    if action == 'locks.list':
        locks = RepositoryObjects(session, folder).locks()
        oid = params.get('object_id')
        return owner_page(session, 'locks', [row for row in locks if oid is None or row['object_id'] == oid], params)
    if action == 'sessions.list':
        sessions = RepositoryObjects(session, folder).sessions(include_offline=params['include_offline'])
        return owner_page(session, 'sessions', sessions, params)
    history = History(session, folder)
    if action == 'history.export_cf':
        from crs_tools.build import historical_cf
        return historical_cf.export(history, params['version'], params['output_file'],
                                    expected_version_id=params.get('expected_version_id'))
    if action == 'history.versions':
        return versions(history, session, params)
    if action == 'history.labels':
        return labels(history, params)
    if action == MAINTENANCE_PREVIEW:
        return maintenance_preview(history, params, profile)
    if action == OBJECT_COMPARISON:
        return history.compare_object(params['object_id'], params['before_version'], params['after_version'],
                                      params['format'], executable=executable)
    if action == 'history.object':
        return object_history(history, params)
    return comparison(history, history.versions(include_file=False), params, executable=executable)


def _cached_ownership(directory, depot, version, platform, root):
    from crs_tools.cache import repository_cache

    if directory is None or root is None:
        return None
    try:
        state = repository_cache.Cache(directory).load_index()
        if (state['repository_id'], state['repository_version'], state['platform'], state['root_id']) != (
                depot, version, platform, root):
            return None
        objects = state['objects']
        if not isinstance(objects, dict) or root not in objects:
            return None
        if not all(isinstance(row, dict) and {'parent_id', 'class_id'} <= row.keys() for row in objects.values()):
            return None
        if not all(isinstance(objects[root].get(field), str) for field in ('original', 'local')):
            return None
        return objects
    except (OSError, KeyError, TypeError, ValueError):
        # A local index is optional. Read current server descriptions instead.
        return None


def _described_root(repository, advertised):
    from crs_tools.formats import native_metadata

    objects = repository.descriptions()
    roots = [oid for oid, row in objects.items() if row['parent_id'] == native_metadata.ZERO]
    if len(roots) != 1 or (advertised is not None and roots[0] != advertised):
        raise ValueError('Missing or inconsistent configuration root')
    return objects[roots[0]], objects


def root_collections(repository, cache_directory=None):
    from crs_tools.repository import external_data
    from crs_tools.metadata import metadata_identifiers
    from crs_tools.formats import native_metadata
    from crs_tools.repository import repository_metadata
    from crs_tools.changes import root_registration_edits

    version = repository.session.version()
    depot, advertised = repository.depot_identifiers()
    platform = repository.session.platform
    cached = _cached_ownership(cache_directory, depot, version, platform, advertised)
    if cached is not None:
        current = repository.descriptions({advertised})[advertised]
    else:
        current, objects = _described_root(repository, advertised)
    root = current['id']
    if current['class_id'] != metadata_identifiers.class_id('Configuration') or current['parent_id'] != native_metadata.ZERO:
        raise ValueError('Invalid configuration root descriptor')
    snapshot = repository.read_snapshot(current, version, with_streams=False)
    (_, docs, packed, _), = external_data.iter_native(snapshot, {root}, partial_externals=True)
    if cached is not None:
        packed_tokens = repository_metadata.revision(docs[0]) == '6'
        if (cached[root]['class_id'] == current['class_id']
                and [oid for oid, row in cached.items() if row['parent_id'] == native_metadata.ZERO] == [root]
                and all(cached[root][field] == repository_metadata.cached_version(current[field], packed=packed_tokens)
                        for field in ('original', 'local'))):
            objects = cached
        else:
            checked, objects = _described_root(repository, root)
            if checked != current:
                raise ValueError('Configuration root changed during inventory read')
    plan = root_registration_edits.template_from_body(dict(root_id=root, objects=objects),
        native_metadata.inflate(packed), platform)
    repository.check_version(version)
    return dict(object_id=root, object_version=current['version'], repository_version=version,
                file=root_registration_edits.PLAN_FILE, plan=plan)
