"""Replay selected historical object edits into a new target task, with no depot writes."""
from base64 import b64decode
from datetime import datetime
from hashlib import sha256
import json
import re
from xml.etree import ElementTree as ET

from crs_tools.workspace import environment as agent_environment
from crs_tools.agent import queries as agent_queries
from crs_tools.agent import reports as agent_reports
from crs_tools.workspace.tasks import task_changes as agent_task_changes
from crs_tools.workspace.tasks import task_merge as agent_task_merge
from crs_tools.workspace.tasks import worktree
from crs_tools.workspace.tasks.worktree import WorktreeError
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import git_baseline
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.changes import module_commit
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_streams
from crs_tools.changes import object_changes
from crs_tools.exports import partial_baseline
from crs_tools.workspace import partial_delta
from crs_tools.changes.native_history import DIFF_FIELDS, version_identities
from crs_tools.build.repository_history import History


def validate(params):
    for key in ('source_environment', 'user'):
        if not isinstance(params.get(key), str) or not params[key].strip():
            raise ValueError('Expected ' + key)
    for key in ('since', 'until'):
        value = params.get(key)
        if not isinstance(value, str) or datetime.fromisoformat(value).isoformat(timespec='seconds') != value or len(value) != 19:
            raise ValueError('Use server local time YYYY-MM-DDTHH:MM:SS')
    if params['since'] >= params['until']:
        raise ValueError('Expected since before until')
    if 'component' in params and not isinstance(params['component'], str):
        raise ValueError('Expected component path')
    if (not params.get('dry_run', True) or 'expected_transfer_sha256' in params) and not re.fullmatch(
            '[a-f0-9]{64}', str(params.get('expected_transfer_sha256', ''))):
        raise ValueError('Review workspace.transfer first and pass expected_transfer_sha256')


def _declaration(history, row, boundary, numbers, root):
    """Resolve the actual historical owner chain, including nested forms."""
    parts, seen = [], set()
    while row['parent_id'] != native_metadata.ZERO:
        oid = row['id']
        if oid in seen or len(seen) >= 256 or not row['name'].isidentifier():
            raise ValueError('Invalid ownership')
        seen.add(oid)
        kind = metadata_structure.xml_name(metadata_identifiers.class_labels()[row['class_id']])
        if row['parent_id'] != root:
            if kind.endswith('Form'):
                kind = 'Form'
            elif kind.endswith('Template'):
                kind = 'Template'
        parts.append(metadata_structure.folder(kind) + '/' + row['name'])
        if row['parent_id'] == root:
            break
        row = history.description_at(row['parent_id'], boundary, numbers)
    else:
        raise ValueError('Different root or edited registration')
    return snapshot.checked_path('/'.join(reversed(parts)) + '.xml')


def _pair(history, prior, row, number, numbers, target, head, compiler):
    oid = row['id']
    if (not prior or row['deleted'] or prior['deleted'] or
            any(row[k] != prior[k] for k in DIFF_FIELDS.values())):
        raise ValueError('Changed registration')
    declaration = _declaration(history, row, number, numbers, target['root_id'])
    if declaration != _declaration(history, prior, number-1, numbers, target['root_id']):
        raise ValueError('Changed owner path')
    before, after = [object_changes.snapshot(history.cached(item, head), oid)[1] for item in (prior, row)]
    if before.keys() != after.keys():
        raise ValueError('Changed stream set')
    files = {}
    if before.pop('$body') != after.pop('$body'):
        if not compiler:
            raise ValueError('Missing compiler')
        from crs_tools.compiler import ibcmd_runtime
        ibcmd_runtime.require(compiler)
        result = history.compare_content(oid, number-1, number, prior, row, numbers, 'xml',
                                         executable=compiler, client_version=head, include_payloads=True)
        if result['status'] != 'available' or [f['path'] for f in result['files']] != [declaration]:
            raise ValueError('Incomplete XML proof')
        item = result['files'][0]
        if item['action'] != 'modify':
            raise ValueError('New or deleted XML')
        pair = tuple(b64decode(item[side]['data'], validate=True) for side in ('before', 'after'))
        for data in pair:
            partial_baseline.metadata_xml(data, oid)
        files[declaration] = pair
    kind = metadata_identifiers.class_labels()[row['class_id']]
    for key, raw in before.items():
        if after[key] == raw:
            continue
        route = native_streams.routes(kind)[key[len(oid):]]
        path = module_commit.FORM_MODULE_PATH if route['codec'] == 'ManagedForm' else route['path']
        name = declaration[:-4] + '/' + path
        original = module_commit.snapshot_module_text(raw, path).encode()
        updated = partial_delta.project_module(oid, row['class_id'], key, name, original, raw, after[key])
        files[name] = original, updated
    return dict(oid=oid, declaration=declaration, files=files)


def collect(session, folder, params, target, config):
    """Select by user UUID independently in each source. Never replay a range diff."""
    history = History(session, folder)
    head = session.version()
    source_id = history.repository.repository_id()
    authors = agent_queries.authors(session, params['user'])
    if len(authors) != 1:
        raise WorktreeError('Ambiguous or missing source account')
    rows = history.versions(include_file=False)
    identities = version_identities(rows, last=max((v['number'] for v in rows), default=0))
    numbers = sorted(identities, reverse=True)
    if not numbers or identities[numbers[0]] != head or len(set(identities.values())) != len(identities):
        raise WorktreeError('Source history changed')
    selected = []
    for version in sorted(rows, key=lambda v: v['number']):
        if version['user'].lower() not in authors or not params['since'] <= version['date'] < params['until']:
            continue
        n = version['number']
        item = dict(number=n, id=version['id'], date=version['date'], labels=[v['name'] for v in version['labels']],
                    edits=[], exclusions=[])
        selected.append(item)
        if not target or target['repository_id'] == source_id or n-1 not in identities:
            item['exclusions'].append('missing_target_or_predecessor')
            continue
        changed = history.objects(n)
        ids = {r['id'] for r in changed}
        if not ids or len(ids) != len(changed) or numbers[-1] != 1 or len(numbers) != numbers[0]:
            item['exclusions'].append('ambiguous_change_list')
            continue
        previous = history.descriptions_at(ids, n-1, numbers)
        for obj in changed:
            try:
                item['edits'].append(_pair(history, previous.get(obj['id']), obj, n, numbers,
                                           target, head, config.get('ibcmd')))
            except (ValueError, KeyError, ET.ParseError):
                item['exclusions'].append(obj['id'])
    if session.version() != head:
        raise WorktreeError('Source advanced during history read')
    return dict(repository_id=source_id, head=head, user_id=next(iter(authors)), versions=selected)


def replay(git, tree, root, versions):
    source = git_baseline.Tree(git, tree)
    original, changes, conflicts = {}, {}, []
    for item in versions:
        touched = set()
        for edit in item['edits']:
            declaration = edit['declaration']
            try:
                partial_baseline.metadata_xml(source.blob(declaration), edit['oid'])
            except (ValueError, ET.ParseError):
                item['exclusions'].append(edit['oid'])
                continue
            for name, (base, incoming) in edit['files'].items():
                path = root + '/' + snapshot.checked_path(name)
                try:
                    if path in touched:
                        raise ValueError('Ambiguous ownership')
                    touched.add(path)
                    if path not in original:
                        original[path] = source.blob(name)
                    local = changes.get(path, original[path])
                    if name.endswith('.bsl') and local.startswith(b'\xef\xbb\xbf'):
                        base, incoming = (b'\xef\xbb\xbf' + raw for raw in (base, incoming))
                    changes[path] = agent_task_merge._merge(git, path, base, local, incoming)
                except ValueError:
                    conflicts.append(dict(path=path, number=item['number']))
        item['paths'] = sorted(touched)
    return {p: (original[p], data) for p, data in changes.items() if original[p] != data}, conflicts


def _check_target(sync, head):
    plan = sync(dry_run=True)
    if (plan['commit'] != head or not plan['ready'] or any(c['action'] != 'reuse' for c in plan['components'])):
        raise WorktreeError('Synchronize the target environment before transferring')


def run(config, params, sync, fetch):
    source = agent_environment.settings(config['document'], config['config_path'], params['source_environment'])
    if source['environment'] == config['environment']:
        raise WorktreeError('Choose a different source environment')
    git, head, targets = agent_environment.local_snapshot(config)
    if not head or params.get('expected_commit', head) != head:
        raise WorktreeError('Unexpected target commit')
    _check_target(sync, head)
    roots = [params['component']] if 'component' in params else sorted(source['components'])
    components, conflicts, edits = [], [], {}
    for root in roots:
        profile = source['components'].get(root)
        if not profile:
            raise WorktreeError('Unknown source component')
        target = targets.get(root)
        data = fetch(profile, target)
        versions = data['versions']
        if target:
            changes, blocked = replay(git, target['tree'], root, versions)
            conflicts.extend(blocked)
            edits.update(changes)
        public = [{k: v for k, v in item.items() if k != 'edits'} for item in versions]
        components.append(dict(data, versions=public, component=root, source_profile=profile,
                               target_version=target and target['number']))
    files = [dict(path=p, before_sha256=sha256(a).hexdigest(), after_sha256=sha256(b).hexdigest())
             for p,(a,b) in sorted(edits.items())]
    preview = dict(environment=config['environment'], commit=head, task=params['task'],
                   source_environment=params['source_environment'], since=params['since'], until=params['until'],
                   components=components, files=files, conflicts=conflicts)
    digest = sha256(json.dumps(preview, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    ready = not conflicts and not any(v['exclusions'] for c in components for v in c['versions'])
    text = ''.join(object_changes.file_diff(a,b,p) for p,(a,b) in sorted(edits.items()))
    limit = agent_reports.DIFF_PREVIEW_CHARS
    result = dict(preview, ready=ready, transfer_sha256=digest, dry_run=params['dry_run'], applied=False,
                  diff=text[:limit], diff_truncated=len(text)>limit)
    if git.head() != head or params.get('expected_transfer_sha256', digest) != digest:
        raise WorktreeError('Transfer inputs changed. Review workspace.transfer again')
    if params['dry_run'] or not ready or not edits:
        return result
    _check_target(sync, head)
    return _apply(config, git, head, params['task'], edits, result)


def _apply(config, git, head, name, edits, result):
    exists = any(n == name for n, *_ in worktree.registered_tasks(git, config))
    if not exists:
        worktree.create(config, dict(task=name, paths=sorted(edits), expected_commit=head))
        task = worktree.Task(git, name, config)
        written = []
        try:
            for path, (before, after) in edits.items():
                if task.head() != head or git.head() != head:
                    raise WorktreeError('Task or target advanced')
                file = task.directory / path
                agent_task_merge._replace(file, before, after)
                written.append((file, before, after))
        except Exception:
            for file, before, after in reversed(written):
                agent_task_merge._replace(file, after, before)
            raise
    review = agent_task_changes.compare(config, dict(task=name, sync=False, expected_commit=head), None)
    if (not review['ready'] or review['start_commit'] != head or review['task_commit'] != head or
            [{k:f[k] for k in ('path','before_sha256','after_sha256')} for f in review['files']] != result['files']):
        raise WorktreeError('Task differs from transfer. Local edits preserved')
    return dict(result, applied=True, reused=exists, entry=review['entry'], diff_sha256=review['diff_sha256'])
