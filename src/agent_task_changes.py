"""Review the effective task tree and hand one frozen component to normal preparation."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import agent_reports
import agent_workspace_status
import agent_worktree as worktree
from agent_worktree import WorktreeError
import environment_snapshot as snapshot
import export_snapshot
import native_streams
import object_changes


def _digest(raw):
    return None if raw is None else sha256(raw).hexdigest()


def _changes(task, base):
    # No filesystem walk. Git understands skip-worktree and staged deletions.
    raw = task.run('diff', '--raw', '--no-abbrev', '--no-renames', '--no-ext-diff', '-z', base, '--')
    entries = raw.split(b'\0')[:-1]
    paths = {}
    if len(entries) % 2:
        raise WorktreeError('Invalid Git diff records')
    for header, path in zip(entries[::2], entries[1::2]):
        old, new, oid, _, status = header[1:].split()
        if {old, new} - {b'100644', b'000000'} or status not in (b'M', b'A', b'D'):
            raise WorktreeError('Only regular files can be reviewed')
        paths[path.decode()] = (oid if old != b'000000' else None, status == b'D')
    for path in task.run('ls-files', '--others', '--exclude-standard', '-z').decode().split('\0'):
        if path:
            # A staged deletion may have been recreated in the working copy.
            paths[path] = (paths.get(path, (None,))[0], False)
    if len({p.casefold() for p in paths}) != len(paths):
        raise WorktreeError('Ambiguous task paths differing only in case')
    for path, (oid, deleted) in sorted(paths.items()):
        root = worktree.component(snapshot.checked_path(path))
        file = task.directory / path
        before = task.run('cat-file', 'blob', oid.decode()) if oid else None
        if file.is_symlink() or file.resolve() != file:
            raise WorktreeError('Redirected task file: ' + path)
        if deleted:
            if file.exists():
                raise WorktreeError('Unexpected file at deleted path: ' + path)
            after = None
        elif file.is_file():
            after = file.read_bytes()
        else:
            flag = task.run('--literal-pathspecs', 'ls-files', '-t', '-z', '--', path)
            if flag != b'S ' + path.encode() + b'\0':
                raise WorktreeError('Missing task file: ' + path)
            after = worktree.merge._blob(task, None, path)
        if before != after:
            yield root, path, before, after


def _review(task, status, *, preview):
    rows, selected, text = [], {}, ''
    limit = agent_reports.DIFF_PREVIEW_CHARS
    for root, path, before, after in _changes(task, status['base_commit']):
        action = 'added' if before is None else 'deleted' if after is None else 'modified'
        rows.append(dict(component=root, path=path, action=action,
                         before_sha256=_digest(before), after_sha256=_digest(after)))
        selected.setdefault(root, {})[path[len(root)+1:]] = (before, after)
        if preview and len(text) <= limit:
            patch = object_changes.file_diff(before or b'', after or b'', path,
                                             added=before is None, deleted=after is None)
            text += (patch or 'Encoding or line endings changed: ' + path + '\n')[:limit+1-len(text)]
    if task.head() != status['task_commit'] or task.git.head() != status['commit']:
        raise WorktreeError('Task or environment changed during comparison')
    proof = {key: status[key] for key in ('environment', 'branch', 'base_commit', 'commit', 'task_commit')}
    proof['files'] = rows
    digest = _digest(json.dumps(proof, sort_keys=True, separators=(',', ':')).encode())
    return selected, dict(files=rows, changed_components=sorted(selected), diff_sha256=digest,
                          diff=text[:limit], diff_truncated=len(text) > limit)


def _analysis(config, status, rows, edits, stale):
    """The index covers src/cf only. Replace hits for touched paths with task bytes."""
    cf = edits.get('src/cf', {})
    result = dict(base_commit=status['base_commit'], usable=False,
                  exclude=sorted(name for name, (old, _) in cf.items() if old is not None),
                  read=sorted(name for name, (_, new) in cf.items() if new is not None),
                  outside_index=sorted(edits.keys() - {'src/cf'}))
    if stale:
        return dict(result, status='needs_update')
    layers = agent_workspace_status.local_layers(config, status['commit'], rows)
    index = layers['rlm']
    available = all(layer['status'] == 'ready' for layer in layers.values())
    result.update(status=index['status'] if index['status'] != 'ready' or available else 'inconsistent',
                  usable=available, index_commit=index.get('commit'), tree=index.get('tree'))
    return result


def compare(config, params, sync):
    task, rows, status, _ = worktree.inspect_task(config, dict(params, dry_run=True), sync)
    edits, review = _review(task, status, preview=True)
    stale = status['base_commit'] != status['commit'] or status['pending_sync']
    review['analysis'] = _analysis(config, status, rows, edits, stale)
    if task.head() != status['task_commit'] or task.git.head() != status['commit']:
        raise WorktreeError('Task or environment changed during comparison')
    return dict(status, **review, ready=not stale and status['ready'], needs_update=stale,
                changed=bool(review['files']), checked_live=status.get('sync', {}).get('ready', False))


def _identity(task, revision, path):
    raw = worktree.merge._blob(task, revision, path)
    if b'<!DOCTYPE' in raw.upper():
        raise WorktreeError('Invalid declaration: ' + path)
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise WorktreeError('Invalid declaration: ' + path) from exc
    if len(root) != 1 or root.tag.split('}')[-1] != 'MetaDataObject':
        raise WorktreeError('Expected an object declaration: ' + path)
    return snapshot.snapshot_id(root[0].get('uuid'))


def _anchor(task, status, row, edits):
    # Addressed groups must be anchored at an owner included in the edit.
    declarations = set()
    for path in edits:
        owner, sep, _ = path.rpartition('/Ext/')
        module = native_streams.module_source_path(path)
        if path.startswith('Ext/') or path == 'Configuration.xml':
            return row['root_id']
        declaration = module[0] if module else owner + '.xml' if sep else path
        if declaration not in edits or edits[declaration][0] is not None:
            declarations.add(declaration)
    if not declarations:
        return row['root_id']
    return _identity(task, status['commit'], row['path'] + '/' + min(declarations))


def _extension_tree(task, row, edits):
    if row['coverage'] != 'complete':
        raise WorktreeError('Extension edits require a complete published extension')
    files = task.git.files(row['tree'])
    inventory = {snapshot.checked_path(p): dict(bytes=len(data), sha256=_digest(data))
                 for p, data in files.items()}
    if snapshot.index_hash(inventory) != row['index_sha256']:
        raise WorktreeError('Extension tree differs from its manifest')
    for path, (before, after) in edits.items():
        if files.get(path) != before:
            raise WorktreeError('Extension source mismatch: ' + path)
        if after is None:
            del files[path]
        else:
            files[path] = after
    if len({path.casefold() for path in files}) != len(files):
        raise WorktreeError('Extension paths differ only in case')
    return files


def _inputs(task, status, row, edits, folder, params, invoke):
    name = next(iter(edits))
    original, changed = edits[name]
    module = native_streams.module_source_path(name)
    if len(edits) == 1 and module and not module[2] and None not in (original, changed) and 'base_cfe' not in params:
        source = folder / 'Module.bsl'
        source.write_bytes(changed)
        return 'modules.prepare', dict(object_id=_anchor(task, status, row, edits),
            source_file=str(source), module_path=module[1],
            expected_source_sha256=_digest(original.decode('utf-8-sig').encode('utf-8')))
    directory = folder / 'xml'
    options = dict(directory=str(directory))
    if row['kind'] == 'cfe':
        if 'base_cfe' not in params:
            raise WorktreeError('Supply base_cfe for an extension change beyond one existing module')
        options.update({k: params[k] for k in ('base_cfe', 'main_cf') if k in params})
        files = _extension_tree(task, row, edits)
    else:
        if any(after is None for _, after in edits.values()):
            raise WorktreeError('Addressed CF preparation cannot infer removals. Use an explicit lifecycle change')
        oid = _anchor(task, status, row, edits)
        current = invoke(row['profile'], 'objects.describe', dict(object_id=oid))
        description = current['description']
        if (current['repository_version'] != row['repository_version']
                or description['id'] != oid or description['deleted']):
            raise WorktreeError('The selected source changed. Run workspace.update')
        options.update(object_id=oid, expected_version=description['version'])
        files = {path: after for path, (_, after) in edits.items()}
    export_snapshot.write_files(directory, files, exclusive=True)
    return 'changes.prepare', options


def _verify_packet(folder, result, row):
    import commit_artifacts
    if not result['has_changes']:
        return
    try:
        artifact = commit_artifacts.artifact(folder, result['prepared_sha256'])
    except commit_artifacts.CommitError as exc:
        raise WorktreeError('Invalid prepared packet') from exc
    if (artifact['binding']['repository_id'] != row['repository_id']
            or artifact['binding']['platform'] != row['platform']
            or artifact['packet']['repository_version'] != row['repository_version']):
        raise WorktreeError('Prepared packet belongs to another repository or revision')


def prepare(config, params, sync, invoke):
    task, current, status, _ = worktree.inspect_task(config, dict(params, dry_run=True, sync=True), sync)
    if not status['ready'] or status['base_commit'] != status['commit']:
        raise WorktreeError('Run workspace.update and review the new workspace.diff first')
    selected, review = _review(task, status, preview=False)
    if review['diff_sha256'] != params['expected_diff_sha256']:
        raise WorktreeError('Task differs from the reviewed workspace.diff')
    root = params.get('component')
    if not selected:
        raise WorktreeError('No task changes')
    if not root and len(selected) == 1:
        root = next(iter(selected))
    if root not in selected or root not in current:
        raise WorktreeError('Choose exactly one changed component from workspace.diff')
    row = current[root]
    if row['kind'] == 'cf' and 'base_cfe' in params:
        raise WorktreeError('base_cfe only applies to an extension')
    output = Path(params['output_directory'])
    if any(p == output or p in output.parents for p in (task.directory, task.git.directory)):
        raise WorktreeError('Choose an output directory outside the checkout and Git store')
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix='crs-task-', dir=output.parent) as temp:
        folder = Path(temp)
        stage = folder / 'prepared'
        action, inputs = _inputs(task, status, row, selected[root], folder, params, invoke)
        result = invoke(row['profile'], action, dict(inputs, output_directory=str(stage)))
        _verify_packet(stage, result, row)
        _, final = _review(task, status, preview=False)
        if review['diff_sha256'] != final['diff_sha256']:
            raise WorktreeError('Task changed during preparation')
        for key in ('prepared_directory', 'prepared_file', 'review_file', 'packet_file', 'diff_file'):
            if result.get(key):
                result[key] = str(output / Path(result[key]).relative_to(stage))
        result.update(component=root, target_profile=row['profile'], preparation_action=action,
                      workspace_diff_sha256=review['diff_sha256'], task_commit=status['task_commit'],
                      environment_commit=status['commit'], component_version=row['number'],
                      task_files=sorted(selected[root]), other_components=sorted(set(selected)-{root}))
        # Publish only a verified review, with final paths for changes.plan.
        agent_reports.write_json(folder / 'review.json', result)
        (folder / 'review.json').replace(stage / 'review.json')
        if output.exists() or output.is_symlink():
            raise WorktreeError('Output directory already exists')
        stage.rename(output)
        return agent_reports.compact_result(action, result, params, config)
