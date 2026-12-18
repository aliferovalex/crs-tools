"""Integrate proven edits into a task while preserving the three Git layers."""
from dataclasses import dataclass
from pathlib import Path
import shutil
import tempfile

from crs_tools.workspace.tasks import module_merge
from crs_tools.workspace.tasks import xml_merge as agent_xml_merge
from crs_tools.workspace import environment_snapshot as snapshot


class Conflict(ValueError):
    """The selected file cannot be integrated without a manual decision."""


def supported(path):
    if not path.startswith(('src/cf/', 'src/cfe/')):
        return False
    return path.endswith(('.bsl', '/Ext/Form.xml')) or (path.endswith('.xml') and '/Ext/' not in path)


def _merge(git, path, base, local, incoming):
    try:
        if path.endswith('.xml'):
            return agent_xml_merge.merge_properties(base, local, incoming, form=path.endswith('/Ext/Form.xml'))
        return module_merge.merge_lines(git, base, local, incoming)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc


def _blob(task, revision, path):
    if revision:
        raw = task.run('--literal-pathspecs', 'ls-tree', '-z', revision, '--', path)
    else:
        raw = task.run('--literal-pathspecs', 'ls-files', '-s', '-z', '--', path)
    meta, _, name = raw.partition(b'\t')
    fields = meta.split()
    if (name != path.encode() + b'\0' or len(fields) != 3 or fields[0] != b'100644'
            or (fields[1] != b'blob' if revision else fields[2] != b'0')):
        raise Conflict('Expected a regular tracked file')
    return task.run('cat-file', 'blob', (fields[2] if revision else fields[1]).decode())


def _read(file):
    if file.is_symlink() or not file.is_file() or file.resolve() != file:
        raise Conflict('Missing or redirected file')
    return file.read_bytes()


@dataclass(frozen=True)
class FileEdit:
    head: bytes
    merged: bytes
    staged: bytes = None
    working: bytes = None
    new_staged: bytes = None
    new_working: bytes = None


def plan(task, base, head, target, path, dirty):
    """Replay each task layer over its updated parent. Never promote unstaged edits."""
    snapshot.checked_path(path)
    original = _blob(task, base, path)
    current = original if base == head else _blob(task, head, path)
    merged = _merge(task.git, path, original, current, _blob(task, target, path))
    if not dirty:
        return FileEdit(current, merged)
    staged = _blob(task, None, path)
    working = _read(task.directory / path)
    new_staged = _merge(task.git, path, current, staged, merged)
    new_working = _merge(task.git, path, staged, working, new_staged)
    return FileEdit(current, merged, staged, working, new_staged, new_working)


def _replace(path, before, after):
    if _read(path) != before:
        raise Conflict('File changed during integration')
    if before == after:
        return
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(out.name)
    try:
        with out:
            out.write(after)
        shutil.copymode(path, temporary)
        if _read(path) != before:
            raise Conflict('File changed during integration')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def integrate(task, head, target, revision, edits):
    """Let Git check out other files. Keep overlapping dirty paths out of that checkout."""
    git = task.git
    masked = git.tree({p: m.head for p, m in edits.items()}, base=revision)
    index = Path(task.run('rev-parse', '--path-format=absolute', '--git-path', 'index').decode().strip())
    lock = index.with_name('index.lock')
    records = bytearray()
    for path, edit in edits.items():
        oid = git.execute('hash-object', '-w', '--stdin', input=edit.new_staged).stdout.strip()
        records.extend(b'100644 ' + oid + b'\t' + path.encode() + b'\0')

    # Use the normal index lock to exclude other Git writers. Git's own commands
    # run against a private copy and never add the working file to the index.
    with lock.open('xb'):
        pass
    published = False
    try:
        shutil.copyfile(index, lock)
        for path, edit in edits.items():
            if (_blob(task, None, path) != edit.staged
                    or _read(task.directory / path) != edit.working):
                raise Conflict('Task edits changed during integration')
        if task.head() != head or git.head() != target:
            raise Conflict('Branch advanced during integration')
        task.run('read-tree', '-m', '-u', head, masked, index=lock)
        replaced = []
        moved = False
        try:
            task.run('update-index', '-z', '--index-info', input=bytes(records), index=lock)
            for path, edit in edits.items():
                _replace(task.directory / path, edit.working, edit.new_working)
                replaced.append((path, edit))
            if task.head() != head or git.head() != target:
                raise Conflict('Branch advanced during integration')
            task.run('update-ref', '-m', 'CRS task update', 'HEAD', revision, head)
            moved = True
            lock.replace(index)
            published = True
        except BaseException:
            if moved:
                task.run('update-ref', 'HEAD', head, revision)
            for path, edit in reversed(replaced):
                _replace(task.directory / path, edit.new_working, edit.working)
            task.run('read-tree', '-m', '-u', masked, head, index=lock)
            raise
    finally:
        if not published:
            lock.unlink(missing_ok=True)
