"""Copy approved repository users over the Python CRS protocol."""

import hashlib
from http.client import HTTPException
import json
from uuid import uuid4

from crs_tools.agent.users import PASSWORD_DIGEST, UserOperationError, read_users, verify_user, write_user


COPY_ACTIONS = ('users.copy.plan', 'users.copy.apply')


def public_accounts(rows):
    indexed = {row['name'].casefold(): row for row, _ in rows.values()}
    if len(indexed) != len(rows):
        raise UserOperationError('conflict', 'Repository contains ambiguous user names')
    return dict(sorted(indexed.items()))


def plan(profile, config, params, target_users, source_users):
    def endpoint(name, settings):
        return dict(profile=name, url=settings['url'], repository=settings['repository'],
                    platform=settings['platform'], username=settings['username'])

    active = {name: row for name, row in source_users.items() if not row['deleted']}
    review = dict(source=endpoint(params['source_profile'], config['copy_source']),
                  target=endpoint(profile, config), to_copy=[], skipped_existing=[],
                  skipped_deleted=len(source_users) - len(active))
    for name, user in active.items():
        if name in target_users:
            review['skipped_existing'].append(dict(source=user, target=target_users[name]))
        else:
            review['to_copy'].append(user)
    encoded = json.dumps(['repository-rpc-v1', review, target_users, source_users], ensure_ascii=False,
                         sort_keys=True, separators=(',', ':')).encode('utf-8')
    return dict(plan=review, plan_sha256=hashlib.sha256(encoded).hexdigest(), executed=False)


def run(action, profile, params, config, target, open_session):
    target_before = public_accounts(read_users(target))
    source_rows = read_users(open_session(config['copy_source']))
    result = plan(profile, config, params, target_before, public_accounts(source_rows))
    if action == 'users.copy.plan':
        return result
    if params.get('execute') is not True:
        raise UserOperationError('invalid_request', 'Copy requires execute=true after approval')
    if result['plan_sha256'] != params.get('approved_plan_sha256'):
        raise UserOperationError('conflict', 'User copy plan has changed. Request and review a new plan.')
    selected = result['plan']['to_copy']
    if not selected:
        return dict(result, copied=[])

    creates = []
    for user in selected:
        _, digest = source_rows[user['id']]
        if digest is None or PASSWORD_DIGEST.fullmatch(digest) is None:
            raise UserOperationError('password_unavailable',
                                     'Source did not provide a supported password digest for ' + user['name'])
        creates.append((str(uuid4()), user, digest))
    if public_accounts(read_users(target)) != target_before:
        raise UserOperationError('conflict', 'User copy plan has changed. Request and review a new plan.')

    try:
        for identifier, user, digest in creates:
            write_user(target, 'create', identifier, user, digest)
        target_rows = read_users(target)
        copied = [verify_user(target_rows, identifier, user, digest) for identifier, user, digest in creates]
    except (ValueError, OSError, HTTPException, KeyError):
        raise UserOperationError('outcome_unknown', 'User copy outcome unknown. Inspect the destination users before any retry.') from None
    return dict(result, executed=True, copied=copied)
