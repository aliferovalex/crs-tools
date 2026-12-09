"""Approval and readback for labels on repository versions."""

from http.client import HTTPException
import re
from xml.etree.ElementTree import ParseError


PLAN = 'history.label.plan'
APPLY = 'history.label.apply'
FIELDS = {'version', 'name', 'comment', 'operation'}
ACTIONS = {PLAN: FIELDS, APPLY: FIELDS | {'approved_plan_sha256', 'execute'}}
XML_TEXT = re.compile(r'[\x09\x0a\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]*')


def validate(action, params, *, fail, string):
    version = params.get('version')
    if type(version) is not int or not 1 <= version <= 2**31 - 1:
        fail('version must be a positive version number')
    operation = params.setdefault('operation', 'create')
    if operation not in ('create', 'replace', 'delete'):
        fail('operation must be create, replace or delete')
    texts = [('name', 256)]
    if operation == 'delete':
        if 'comment' in params:
            fail('delete accepts the exact label name without a comment')
    else:
        params.setdefault('comment', '')
        texts.append(('comment', 65536))
    for key, maximum in texts:
        value = string(params.get(key), key, empty=key == 'comment')
        if len(value) > maximum or XML_TEXT.fullmatch(value) is None:
            fail(key + ' is oversized or contains unsupported XML characters')
    if action == APPLY:
        checksum = string(params.get('approved_plan_sha256'), 'approved_plan_sha256')
        if re.fullmatch('[0-9a-f]{64}', checksum) is None:
            fail('approved_plan_sha256 must be a lowercase SHA256')
        if params.get('execute') is not True:
            fail('Label apply requires execute=true after approval')


def run(session, folder, action, profile, params, *, fail):
    from commit_json import canonical_hash
    from direct_packet_graph import guid
    from repository_history import History

    history = History(session, folder)
    number, name, operation = (params[key] for key in ('version', 'name', 'operation'))
    target = history.repository.review_target(profile)
    versions = history.versions(number, include_file=False)
    if len(versions) != 1:
        fail('A single committed version was not found', 'version_not_found')
    version = dict(versions[0])
    before = version.pop('labels')
    if any(label['number'] != number for label in before):
        fail('Repository returned a label for another version', 'backend_error')
    version['id'] = guid(version['id'])
    after = None if operation == 'delete' else dict(number=number, name=name, comment=params['comment'])
    same = after is not None and len(before) == 1 and all(before[0][key] == value for key, value in after.items())
    plan = dict(target=target,
                version=version, before=before, after=after, operation='noop' if same else operation)
    checksum = canonical_hash([PLAN, 1, operation, plan])
    if action == APPLY and checksum != params['approved_plan_sha256']:
        fail('Label plan changed. Request and review a new plan.', 'conflict')
    if operation == 'delete':
        if len(before) != 1 or before[0]['name'] != name:
            fail('Deletion requires exactly one existing label with the supplied name', 'label_conflict')
    elif not same and len(before) != (0 if operation == 'create' else 1):
        fail('Creation requires no label and replacement requires exactly one existing label', 'label_conflict')
    result = dict(plan=plan, plan_sha256=checksum, executed=False)
    if action == PLAN:
        return result
    if same:
        return dict(result, label=before[0])
    try:
        if operation == 'delete':
            history.remove_and_verify_label(number, version)
            label = None
        else:
            label = history.write_and_verify_label(number, name, params['comment'], version)
    except (ValueError, KeyError, OSError, HTTPException, ParseError):
        fail('Label write could not be verified. Read the labels on this version before retrying.',
             'outcome_unknown')
    return dict(result, executed=True, label=label)
