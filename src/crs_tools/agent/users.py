"""User management through the Python CRS session."""

import os
import re
from http.client import HTTPException
from uuid import uuid4

from crs_tools.repository.repository_user_rpc import MUTATIONS, ROLES, STATISTICS, read_users, write_user


USER_ACTIONS = ('users.list', 'users.plan', 'users.apply')
PASSWORD_DIGEST = re.compile(r'[0-9a-f]{32}', re.IGNORECASE | re.ASCII)


class UserOperationError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def verify_user(rows, identifier, expected, digest=None):
    actual, stored_digest = rows[identifier]
    if actual != dict(expected, id=identifier) or digest is not None and (stored_digest or '').lower() != digest.lower():
        raise ValueError('User postcondition failed')
    return actual


def _plan(users, params):
    operation = params['operation']
    if operation == 'create':
        before = None
        role = params['role']
        after = dict(name=params['name'], role=role, rights=ROLES[role], deleted=False)
    else:
        identifier = params['user_id']
        if identifier not in users:
            raise UserOperationError('user_not_found', 'User was not found')
        before = users[identifier][0]
        after = dict(before)
        if operation == 'update':
            if before['deleted']:
                raise UserOperationError('user_conflict', 'Restore the user before updating')
            if 'name' in params:
                after['name'] = params['name']
            if 'role' in params:
                after.update(role=params['role'], rights=ROLES[params['role']])
        else:
            after['deleted'] = operation == 'delete'
    if any(user['id'] != after.get('id') and user['name'].lower() == after['name'].lower()
           for user, _ in users.values()):
        raise UserOperationError('user_exists', 'User name already exists')
    changing = operation == 'create' or 'password_env' in params or params.get('password_prompt') is True
    return dict(operation=operation, before=before, after=after, password_change=changing, executed=False)


def _prompt_password(session, plan):
    from crs_tools.agent import auth

    target = dict(url=session.url, repository=session.alias, username=plan['after']['name'])
    try:
        digest = auth.prompt(target, False, operation=plan['operation'])
    except (OSError, EOFError, RuntimeError, ValueError):
        raise UserOperationError('password_unavailable', 'Local password dialog unavailable or timed out') from None
    if digest is None:
        raise UserOperationError('password_cancelled', 'Password entry cancelled')
    if not PASSWORD_DIGEST.fullmatch(digest):
        raise UserOperationError('password_unavailable', 'Invalid password dialog response')
    return digest


def run(session, action, params):
    from crs_tools.repository.repository_connection import password_digest

    users = read_users(session)
    if action == 'users.list':
        return dict(users=[user for user, _ in users.values()])
    plan = _plan(users, params)
    if action == 'users.plan':
        return plan
    if action != 'users.apply' or params.get('execute') is not True:
        raise UserOperationError('invalid_request', 'Explicit user operation execution required')
    operation, before, after = plan['operation'], plan['before'], plan['after']
    if before is not None and params.get('expected') != before:
        raise UserOperationError('user_conflict', 'User state differs from expected')
    changing_password = plan['password_change']
    digest = None
    if 'password_env' in params:
        password = os.environ.get(params['password_env'])
        if password is None:
            raise UserOperationError('configuration_error', 'New password environment variable is not set')
        digest = password_digest(password)
    elif changing_password:
        digest = _prompt_password(session, plan)
        current = read_users(session)
        if (_plan(current, params) != plan
                or before is not None and current[before['id']] != users[before['id']]):
            raise UserOperationError('user_conflict', 'User state changed during password entry')
    elif operation == 'update':
        digest = users[before['id']][1]
        if digest is None or PASSWORD_DIGEST.fullmatch(digest) is None:
            raise UserOperationError('backend_error', 'Repository did not provide the existing password digest')
    identifier = str(uuid4()) if before is None else before['id']

    try:
        write_user(session, operation, identifier, after, digest)
        actual = verify_user(read_users(session), identifier, after, digest)
    except (ValueError, OSError, HTTPException, KeyError):
        raise UserOperationError('outcome_unknown', 'User write could not be verified. Inspect state before retrying.') from None
    return dict(operation=operation, user=actual, executed=True, password_changed=changing_password)
