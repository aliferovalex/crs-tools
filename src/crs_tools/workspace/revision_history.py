"""Translate independent repository revision streams into ordered Git metadata."""
from datetime import datetime, timezone
from heapq import merge
import json
import re
from uuid import UUID


MODES = ('per_revision', 'combined')


def mode(config, params):
    return params.get('commit_mode', config.get('commit_mode', 'per_revision'))


def read(session, versions, identities, previous, last, *, include_authors=True, component=None):
    from crs_tools.changes.native_history import HistoryStateError
    from crs_tools.repository.repository_user_rpc import author_names
    first = previous + 1
    ids = {n: oid for n, oid in identities.items() if previous <= n <= last}
    if len(ids) != last - previous + 1 or len(set(ids.values())) != len(ids):
        raise HistoryStateError('Missing or repeated revision. Use combined only for an intentional snapshot.',
                                'history_diverged')
    result = []
    items = {v['number']: v for v in versions if first <= v['number'] <= last}
    for number in range(first, last + 1):
        row = items[number]
        uid = str(UUID(row['user']))
        labels = row['labels']
        if any(label['number'] != number for label in labels):
            raise HistoryStateError('Revision label belongs to another number', 'invalid_history')
        result.append(dict(number=number, repository_version=ids[number], user_id=uid,
                           date=row['date'], comment=row['comment'] or '', labels=labels))
    if include_authors and result:
        users = author_names(session, component=component, required={row['user_id'] for row in result})
        for row in result:
            row['author'] = users.get(row['user_id']) or row['user_id']
    return result


def _instant(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ordered(plan):
    """Keep number order even if a repository clock went backwards."""
    queues = []
    for row in plan['components']:
        entries = row.pop('revisions', [])
        if plan['commit_mode'] == 'combined' or row['action'] != 'refresh':
            continue
        first = row['previous_number'] + 1
        if (len(entries) != row['number'] - first + 1 or not entries
                or entries[-1]['repository_version'] != row['repository_version']
                or any(item['number'] != n for n, item in enumerate(entries, first))):
            raise ValueError('Missing revision history for ' + row['path'])
        queues.append([(_instant(item['date']), row['path'], item) for item in entries])
    return [(path, item) for _, path, item in merge(*queues, key=lambda step: step[:2])]


def commit_metadata(meta, item):
    date = _instant(item['date']).isoformat(timespec='seconds')
    name = re.sub(r'[<>\x00-\x1f\x7f]', ' ', item['author']).strip() or item['user_id']
    author = (name, item['user_id'] + '@crs.invalid', date)
    identity = {k: meta[k] for k in ('path', 'profile', 'repository_id', 'repository_version', 'number')}
    details = dict(identity, **{k: item[k] for k in ('user_id', 'author', 'date', 'labels')})
    comment = item['comment']
    if '\0' in comment:
        raise ValueError('Invalid revision comment')
    title = f"{meta['path']} #{meta['number']}"
    message = (comment or title) + '\n\nCRS-Revision: ' + json.dumps(details, ensure_ascii=False, sort_keys=True)
    return message, author
