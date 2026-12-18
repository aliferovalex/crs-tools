"""Create isolated task checkouts of verified local environment commits."""
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import os
import re
import stat
import subprocess

from crs_tools.workspace.tasks import task_merge as merge
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.storage.frozen_inputs import is_link as _is_link
from crs_tools.storage.partial_snapshot import _join
from crs_tools.workspace.git_repository import require_task_git, source_reference


class WorktreeError(ValueError):
    """A local conflict safe to report through the CLI."""


def component(path):
    parts = path.split('/')
    if parts[:2] == ['src', 'cf'] and len(parts) > 2:
        return 'src/cf'
    if parts[:2] == ['src', 'cfe'] and len(parts) > 3:
        return snapshot.component_path(parts[2])
    raise WorktreeError('Select paths under src/cf or src/cfe/<extension>')


def task_name(task):
    if (not isinstance(task, str) or not re.fullmatch(r'[\w-][\w.-]{0,79}', task)
            or '..' in task or task.endswith('.') or task.endswith('.lock') or PureWindowsPath(task).is_reserved()):
        raise WorktreeError('Expected a task name without path separators or reserved names')
    return task


def guard(config, action, params):
    """Cover the gaps between Git commands, including the last check before close."""
    if action in ('workspace.status', 'workspace.diff') or params.get('dry_run', False):
        return nullcontext()
    from crs_tools.changes import preparation_journal
    name = task_name(params['task'])
    mirror = Path(config['git_directory']).resolve(strict=True)
    if not (mirror / 'HEAD').is_file() or not (mirror / 'objects').is_dir():
        raise WorktreeError('Expected an initialized Git mirror')
    # The common start ref is keyed by task even across checkout roots and prefixes.
    locks = mirror / 'crs-task-locks'
    locks.mkdir(exist_ok=True)
    if _is_link(locks.lstat()) or locks.resolve(strict=True) != locks:
        raise WorktreeError('Unsafe task lock directory')
    path = locks / (sha256(name.casefold().encode()).hexdigest() + '.lock')
    if os.path.lexists(path) and _is_link(path.lstat()):
        raise WorktreeError('Unsafe task lock file')
    return preparation_journal.file_lock(path, WorktreeError('Task is busy in another CRS operation: ' + name))


def _legacy_checkout(directory, name):
    """Earlier checkouts used <client>/worktrees/<task>/<repository>."""
    return directory.parent.name == name and directory.parent.parent.name == 'worktrees'


def _entry(config, name, directory=None, *, create=False):
    root = config['tasks_directory']
    path = root / name
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise WorktreeError('Unsafe tasks directory')
    if path == directory:
        if path.resolve(strict=True) != path or _is_link(path.lstat()):
            raise WorktreeError('Unsafe task directory')
        return path
    if directory is None:
        if os.path.lexists(path):
            raise WorktreeError('Task entry already exists')
        return path
    if not _legacy_checkout(directory, name):
        raise WorktreeError('Unexpected registered task directory')
    if create and not os.path.lexists(path):
        root.mkdir(parents=True, exist_ok=True)
        _join(directory, path)
    if os.path.lexists(path):
        if not _is_link(path.lstat()) or path.resolve(strict=True) != directory:
            raise WorktreeError('Task entry already exists or points to a different directory')
        return path
    return None


def _independent(directory, prefix=''):
    """Inspect only materialized files, without traversing links."""
    files = set()
    with os.scandir(directory) as entries:
        for item in entries:
            # Windows DirEntry.stat reports zero for st_nlink.
            info = os.lstat(item.path)
            if _is_link(info):
                raise WorktreeError('Unexpected link in task checkout: ' + item.name)
            name = prefix + item.name
            if stat.S_ISDIR(info.st_mode):
                files.update(_independent(item.path, name + '/'))
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise WorktreeError('Expected independent task file: ' + item.name)
            elif name != '.git':
                files.add(name)
    return files


def _start_ref(name):
    return 'refs/crs/tasks/' + name + '/start'


def _patterns(names):
    return ''.join('/' + name.replace('[', r'\[') + '\n' for name in names).encode()


def validate(params):
    name = task_name(params.get('task'))
    paths = params.get('paths')
    if not isinstance(paths, list) or not paths:
        raise WorktreeError('Select at least one path')
    for path in paths:
        snapshot.checked_path(path)
        component(path)
    if len(set(paths)) != len(paths):
        raise WorktreeError('Duplicate task paths')
    return name


def selected_components(config, previous, paths):
    roots = {'src/cf', *(component(path) for path in paths)}
    result = []
    for root in sorted(roots):
        row = previous.get(root)
        profile = config['components'].get(root)
        source = config['document']['repositories'].get(profile)
        if (not row or not profile or not source or row.get('profile') != profile
                or row['platform'] != source.get('platform')
                or row['endpoint'] != snapshot.snapshot_endpoint(source['url'])):
            raise WorktreeError('Missing or changed component binding. Run workspace.sync first: ' + root)
        result.append({k: row[k] for k in ('path', 'profile', 'number', 'coverage', 'repository_version')})
    return result


def selection(git, commit, paths, components):
    """Expand declaration/subtree pairs and owner XML, never wildcard patterns."""
    required = {snapshot.MANIFEST, *(r['path'] + '/Configuration.xml' for r in components)}
    candidates = set(required)
    for path in paths:
        root = component(path)
        candidates.add(path)
        if path != root + '/Configuration.xml':
            candidates.add(path[:-4] if path.endswith('.xml') else path + '.xml')
        parent = path.rpartition('/')[0]
        while parent != root:
            candidates.add(parent + '.xml')
            parent = parent.rpartition('/')[0]
    names = {snapshot.checked_path(name) for name in git.entries(commit, candidates)}
    if not required <= names:
        raise WorktreeError('Missing snapshot manifest or component root')
    for path in paths:
        if path not in names and path + '.xml' not in names and not any(n.startswith(path + '/') for n in names):
            raise WorktreeError('Path absent from the published snapshot: ' + path)
    if len({n.casefold() for n in names}) != len(names):
        raise WorktreeError('Task paths differ only in case')
    return sorted(names)


_STATUS = ('status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all', '--ignored=matching')


def checkout(git, directory, ref, start, commit, names):
    # Disable hooks for the local snapshot. Populate only after sparse patterns exist.
    def run(*args, **kwargs):
        return git.execute('-c', 'core.hooksPath=/dev/null',
                           *args, **kwargs).stdout

    def local(*args, **kwargs):
        return run(*args, worktree=directory, **kwargs)

    try:
        directory.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise WorktreeError('Task entry already exists') from exc
    created = directory.lstat()
    linked = False
    try:
        run('worktree', 'add', '--detach', '--no-checkout', directory, commit)
        linked = True
        local('sparse-checkout', 'set', '--no-cone', '--stdin', input=_patterns(names))
        local('read-tree', '-mu', 'HEAD')
        visible = {p[2:] for p in local('ls-files', '-t', '-z').decode().split('\0') if p.startswith('H ')}
        if visible != set(names) or local(*_STATUS) or _independent(directory) != visible:
            raise WorktreeError('Checkout differs from the selected snapshot files')
        # Publish only if the selected environment and detached HEAD still match.
        transaction = (f'verify {git.source_ref} {commit}\n'
                       f'create {ref} {commit}\n'
                       f'create {start} {commit}\n'
                       f'symref-update HEAD {ref} oid {commit}\n')
        local('update-ref', '--no-deref', '--stdin', input=transaction.encode())
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        # Never force-remove a checkout. A concurrent local edit must survive.
        try:
            if not os.path.samestat(created, directory.lstat()) or directory.resolve() != directory:
                raise WorktreeError('Changed checkout directory')
            if linked:
                if (local('symbolic-ref', '-q', 'HEAD', allowed=(0, 1)).strip()
                        or local('rev-parse', '--verify', 'HEAD').decode().strip() != commit
                        or local(*_STATUS)):
                    raise WorktreeError('Checkout is attached or contains changes')
                run('worktree', 'remove', directory)
            else:
                directory.rmdir()
        except (ValueError, OSError, subprocess.SubprocessError):
            raise WorktreeError('Check the unfinished task directory: ' + str(directory)) from exc
        if isinstance(exc, WorktreeError):
            raise
        raise WorktreeError('Git could not create the sparse task checkout. Check workspace.status for a new snapshot or existing task') from exc


def create(config, params):
    name = validate(params)
    try:
        require_task_git()
    except ValueError as exc:
        raise WorktreeError(str(exc)) from exc
    branch = config['task_branch_prefix'] + name
    ref = source_reference(branch)
    git, head, previous = agent_environment.local_snapshot(config)
    if not head or previous['src/cf'].get('coverage') == 'selected-objects-only':
        raise WorktreeError('Publish an environment snapshot with workspace.sync first')
    if params.get('expected_commit', head) != head:
        raise WorktreeError('Snapshot branch differs from expected_commit')
    directory = _entry(config, name)
    start = _start_ref(name)
    if (any(n == name for n, *_ in registered_tasks(git, config))
            or git.execute('show-ref', '--verify', '--quiet', start, allowed=(0, 1)).returncode == 0
            or git.execute('show-ref', '--verify', '--quiet', ref, allowed=(0, 1)).returncode == 0):
        raise WorktreeError('Task branch or checkout already exists or is unsafe')
    components = selected_components(config, previous, params['paths'])
    names = selection(git, head, params['paths'], components)
    checkout(git, directory, ref, start, head, names)
    return dict(environment=config['environment'], base_branch=git.source_branch, base_commit=head,
                entry=str(directory), start_commit=head,
                branch=branch, directory=str(directory), components=components, files=names, file_count=len(names))


def _paths(raw):
    return {path for path in raw.decode().split('\0') if path}


def _overlap(incoming, local):
    """Report exact collisions and file/directory changes, including Windows case aliases."""
    def prefixes(path):
        while '/' in path:
            path = path.rpartition('/')[0]
            yield path

    if not incoming or not local:
        return set()
    names = {path.casefold() for path in local}
    parents = {parent for path in names for parent in prefixes(path)}
    occupied = names | parents
    return {path for path in incoming if path.casefold() in occupied
            or any(parent in names for parent in prefixes(path.casefold()))}


def registered_worktrees(git):
    entries = git.execute('worktree', 'list', '--porcelain', '-z').stdout.decode().split('\0\0')
    for row in entries:
        fields = dict(p.split(' ', 1) for p in row.split('\0') if ' ' in p)
        if 'worktree' in fields and 'HEAD' in fields:
            yield fields


def registered_tasks(git, config):
    for fields in registered_worktrees(git):
        ref = fields.get('branch', '')
        if not ref.startswith('refs/heads/'):
            continue
        branch = ref.removeprefix('refs/heads/')
        path = Path(fields['worktree'])
        prefix, _, name = branch.rpartition('/')
        if prefix + '/' == config['task_branch_prefix'] or (
                prefix + '/' == agent_environment.DEFAULT_TASK_PREFIX and _legacy_checkout(path, name)):
            yield name, path, fields['HEAD'], branch


class Task:
    def __init__(self, git, task, config, registrations=None):
        self.name = task_name(task)
        self.git = git
        if registrations is None:
            registrations = registered_tasks(git, config)
        registered = [(path, commit, branch) for name, path, commit, branch in registrations if name == task]
        if len(registered) != 1:
            raise WorktreeError('Task checkout not found or switched branches. Use workspace.create first')
        self.directory, self.registered_head, self.branch = registered[0]
        if self.directory.resolve() != self.directory or not (self.directory / '.git').is_file():
            raise WorktreeError('Unsafe or missing task checkout')
        self.entry = _entry(config, task, self.directory)
        self.materialized = _independent(self.directory)
        common, local = self.run('rev-parse', '--path-format=absolute', '--git-common-dir',
                                 '--absolute-git-dir').decode().splitlines()
        if Path(common).resolve() != git.directory:
            raise WorktreeError('Task belongs to another Git repository')
        self.git_dir = Path(local)
        if (self.git_dir.parent != git.directory / 'worktrees' or self.git_dir.resolve() != self.git_dir
                or Path((self.git_dir / 'gitdir').read_text(encoding='utf-8').strip()) != self.directory / '.git'):
            raise WorktreeError('Invalid Git worktree registration')
        self.start = git.execute('rev-parse', '--verify', '--quiet', _start_ref(task),
                                 allowed=(0, 1)).stdout.decode().strip() or None

    def location(self):
        return dict(entry=str(self.entry) if self.entry else None, directory=str(self.directory),
                    start_commit=self.start, branch=self.branch)

    def visible(self):
        names = set()
        for row in self.run('ls-files', '-v', '-z').decode().split('\0'):
            if row.startswith('H '):
                names.add(row[2:])
            elif row and not row.startswith('S '):
                raise WorktreeError('Check hidden changes in the task index')
        return names

    def run(self, *args, **kwargs):
        return self.git.execute('--no-optional-locks', '-c', 'core.hooksPath=/dev/null',
                                '-c', 'merge.autoStash=false', *args, worktree=self.directory, **kwargs).stdout

    def head(self):
        if any((self.git_dir / marker).exists() for marker in (
                'MERGE_HEAD', 'REVERT_HEAD', 'CHERRY_PICK_HEAD', 'rebase-apply', 'rebase-merge', 'sequencer')):
            raise WorktreeError('Finish the existing Git operation first')
        # The format flag applies to the second HEAD only. Detached HEAD
        # reports the literal HEAD instead of a branch, even at the same commit.
        lines = self.run('rev-parse', 'HEAD', '--symbolic-full-name', 'HEAD').decode().splitlines()
        if len(lines) != 2 or not re.fullmatch('[a-f0-9]{40}', lines[0]):
            raise WorktreeError('Invalid Git task HEAD')
        if lines[1] != source_reference(self.branch):
            raise WorktreeError('Task checkout has switched branches')
        return lines[0]

    def changes(self, left, right):
        if left == right:
            return set()
        return _paths(self.run('diff', '--name-only', '--no-renames', '-z', left, right, '--'))

    def dirty(self):
        status = self.run(*_STATUS)
        rows = status.decode().split('\0')[:-1]
        if any('U' in row[:2] or row[:2] in ('AA', 'DD') for row in rows):
            raise WorktreeError('Resolve the existing Git conflicts first')
        return {row[3:].rstrip('/') for row in rows}

    def integrate(self, head, target, base, merged):
        revision = target
        if base != head:
            # Merge only committed trees. The worktree index (including staged edits)
            # is deliberately not the source of the merge commit.
            tree, unresolved, _ = self.git.merge(base, head, target)
            if set(unresolved) - merged.keys():
                raise WorktreeError('Unexpected Git tree conflicts')
            if merged:
                tree = self.git.tree({p: m.merged for p, m in merged.items()}, base=tree)
            revision = self.run('commit-tree', tree, '-p', head, '-p', target, '-m',
                                'Merge ' + self.git.source_branch + ' into ' + self.branch).decode().strip()
        if self.head() != head or self.git.head() != target:
            raise WorktreeError('Branch advanced during task update')
        dirty = {p: m for p, m in merged.items() if m.working is not None}
        if dirty:
            try:
                merge.integrate(self, head, target, revision, dirty)
            except merge.Conflict as exc:
                raise WorktreeError(str(exc)) from exc
        else:
            self.run('merge', '--ff-only', '--no-overwrite-ignore', '--no-stat', revision)
        if self.head() != revision:
            raise WorktreeError('Check task state after Git update')
        return revision


class TaskReader:
    """Share only a registration snapshot and immutable revisions within one inspection."""
    def __init__(self, config, git, initial, previous):
        if not initial or 'tree' not in previous['src/cf']:
            raise WorktreeError('Publish an environment snapshot with workspace.sync first')
        self.config = config
        self.git = git
        self.initial = initial
        self.registrations = list(registered_tasks(git, config))
        self.bases = {initial: initial}
        self.origins = {initial: previous}

    def base(self, commit):
        if commit not in self.bases:
            result = self.git.execute('merge-base', commit, self.initial, allowed=(0, 1))
            self.bases[commit] = result.stdout.decode().strip() if not result.returncode else None
        return self.bases[commit]

    def read(self, params):
        task = Task(self.git, params['task'], self.config, self.registrations)
        head = task.head()
        if (head != task.registered_head or params.get('expected_commit', self.initial) != self.initial
                or params.get('expected_task_commit', head) != head):
            raise WorktreeError('Environment or task branch differs from the expected commit')
        base = self.base(head)
        if not base:
            raise WorktreeError('Task has no common history with this environment')
        if task.start and task.start != base:
            task.run('merge-base', '--is-ancestor', task.start, base)
        if base not in self.origins:
            self.origins[base] = snapshot.read_snapshot(self.git, base, self.config['environment'])
        origin = self.origins[base]
        if 'tree' not in origin['src/cf']:
            raise WorktreeError('Task requires a published environment base')
        committed = task.changes(base, head)
        if snapshot.MANIFEST in committed:
            raise WorktreeError('The task changed the environment manifest')
        dirty = task.dirty()
        if snapshot.MANIFEST in dirty:
            raise WorktreeError('The task manifest has local edits')
        return task, head, base, origin, committed, dirty


def check_origin(origin, current):
    if not origin.keys() <= current.keys() or any(
            any(row[key] != current[path][key] for key in snapshot.BINDING)
            or row['number'] > current[path]['number'] for path, row in origin.items()):
        raise WorktreeError('Task and environment have incompatible components')


def _local_task(config, params):
    git, initial, current = agent_environment.local_snapshot(config)
    task, head, base, origin, _, dirty = TaskReader(config, git, initial, current).read(params)
    check_origin(origin, current)
    if git.head() != initial or task.head() != head:
        raise WorktreeError('Branch advanced during task inspection')
    return task, head, initial, origin, dirty


def edit(config, params):
    """Extend the literal selection at the task revision, without merging storage."""
    validate(params)
    task, head, initial, origin, dirty = _local_task(config, params)
    components = selected_components(config, origin, params['paths'])
    names = selection(task.git, head, params['paths'], components)
    if task.run('config', '--bool', 'core.sparseCheckout').strip() != b'true':
        raise WorktreeError('Expected a sparse checkout')
    visible = task.visible()
    added = set(names) - visible
    if _overlap(added, dirty) or any(os.path.lexists(task.directory / p) for p in added):
        raise WorktreeError('New selection overlaps local edits')
    if added:
        task.run('sparse-checkout', 'add', '--stdin', input=_patterns(sorted(added)))
        _independent(task.directory)
        if (task.head() != head or task.dirty() != dirty or task.visible() != visible | added
                or not all((task.directory / p).is_file() for p in added)):
            raise WorktreeError('Check task state after extending the selection')
    task.entry = _entry(config, task.name, task.directory, create=True)
    return dict(**task.location(), environment=config['environment'], commit=initial, task_commit=head,
                components=components, added_files=sorted(added), file_count=len(visible | added))


def close(config, params):
    """Remove only a clean registered checkout. Preserve the branch and its original start."""
    task, head, initial, _, dirty = _local_task(config, params)
    if not task.entry:
        raise WorktreeError('Restore the task entry with workspace.edit before closing')
    if not dirty:
        dirty = task.visible() ^ task.materialized
    dry_run = params.get('dry_run', True)
    result = dict(**task.location(), environment=config['environment'], commit=initial, task_commit=head,
                  dry_run=dry_run, ready=not dirty, dirty_files=sorted(dirty), closed=False)
    if dirty or dry_run:
        return result
    if params.get('expected_task_commit') != head:
        raise WorktreeError('Pass expected_task_commit from the close preview')
    fresh = Task(task.git, task.name, config)
    if (fresh.location() != task.location() or fresh.head() != head or fresh.dirty()
            or fresh.git.head() != initial):
        raise WorktreeError('Task changed before close')
    if fresh.visible() != fresh.materialized:
        raise WorktreeError('Task selection changed before close')
    link = task.entry.lstat() if task.entry != task.directory else None
    task.git.execute('-c', 'core.hooksPath=/dev/null', 'worktree', 'remove', task.directory)
    if link:
        if not os.path.samestat(link, task.entry.lstat()) or not _is_link(task.entry.lstat()):
            raise WorktreeError('Checkout closed but task entry changed')
        if task.entry.is_symlink():
            task.entry.unlink()
        else:
            task.entry.rmdir()
    result['closed'] = True
    return result


def inspect_task(config, params, sync):
    dry_run = params.get('dry_run', True)
    git, initial, previous = agent_environment.local_snapshot(config)
    task, head, base, origin, committed, dirty = TaskReader(config, git, initial, previous).read(params)

    plan = sync(dry_run=dry_run, expected_commit=initial) if params.get('sync', True) else None
    target = plan['commit'] if plan else initial
    if task.head() != head or git.head() != target:
        raise WorktreeError('Branch advanced during task update')
    current = previous if target == initial else snapshot.read_snapshot(git, target, config['environment'])
    check_origin(origin, current)
    components = selected_components(config, current, [p + '/Configuration.xml' for p in current])
    pending = bool(plan and dry_run and any(row['action'] != 'reuse' for row in plan['components']))
    incoming = task.changes(base, target) if base != target else set()
    if plan:
        _independent(task.directory)
        dirty = task.dirty()
    if snapshot.MANIFEST in dirty:
        raise WorktreeError('The task manifest has local edits')
    conflicts = _overlap(incoming, dirty)
    if incoming and committed:
        conflicts |= _overlap(incoming, committed) & task.changes(head, target)
    merged = {}
    for path in sorted(conflicts):
        if not merge.supported(path):
            continue
        if _overlap({path}, (dirty | committed | incoming) - {path}):
            continue
        try:
            merged[path] = merge.plan(task, base, head, target, path, path in dirty)
        except merge.Conflict:
            continue
    conflicts.difference_update(merged)
    ready = not pending and not conflicts
    result = dict(environment=config['environment'], **task.location(),
                  base_branch=git.source_branch, base_commit=base, commit=target, task_commit=head,
                  previous_task_commit=head, components=components, dry_run=dry_run, pending_sync=pending,
                  ready=ready, changed=False, incoming=sorted(incoming), conflicts=sorted(conflicts),
                  auto_merged=sorted(merged))
    if plan:
        result['sync'] = plan
    return task, current, result, merged


def update(config, params, sync):
    task, _, result, merged = inspect_task(config, params, sync)
    base, target = result['base_commit'], result['commit']
    if result['ready'] and not result['dry_run'] and base != target:
        result.update(task_commit=task.integrate(result['task_commit'], target, base, merged), changed=True)
    return result
