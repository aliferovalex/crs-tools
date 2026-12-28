"""Read pinned blobs and build resumable CF trees in one fast-import process."""
from contextlib import contextmanager
from hashlib import sha1, sha256
import re
import subprocess
from threading import Timer
from uuid import uuid4

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace.git_baseline import Tree
from crs_tools.workspace.git_repository import blob_header


def _blob_id(raw):
    digest = sha1(b'blob %d\0' % len(raw))
    digest.update(raw)
    return digest.hexdigest()


def _names(paths):
    """Reject file/directory conflicts and even differently spelled parent directories."""
    names = {}
    for path in paths:
        prefix = snapshot.checked_path(path)
        while prefix:
            value = prefix, prefix == path
            previous = names.setdefault(prefix.casefold(), value)
            if previous != value:
                raise ValueError('Ambiguous historical XML paths: ' + path)
            if previous is not value:
                # The same parent and all of its ancestors were already verified.
                break
            prefix = prefix.rpartition('/')[0]


def _layout(entries, moves, removed, updates):
    # Only literal file moves. No implicit descendants, Git rename detection or directory overwrite.
    source = [p for p, _ in moves] + list(removed)
    targets = {q:p for p,q in moves}
    if (len(set(source)) != len(source) or len(targets) != len(moves)
            or not set(source) <= entries.keys() or set(source) & updates.keys()):
        raise ValueError('Invalid historical XML source or repeated move')
    if any(target in entries for target in targets):
        raise ValueError('Occupied historical XML destination')
    _names(path for paths in (entries, targets, updates) for path in paths)
    return targets


class _View(Tree):
    def __init__(self, stream, tree, identities=None):
        super().__init__(stream.git, tree)
        self.stream = stream
        self.identities = identities

    def blob(self, name):
        return self.stream.blob(self.tree, name)

    def verify_blob(self, name, raw):
        """Check the Git entry for already available bytes without requesting cat-blob."""
        if self.stream.pending is not None:
            raise ValueError('Unconfirmed historical CF tree')
        with self.stream._blob_entry(self.tree, name) as oid:
            if oid != _blob_id(raw):
                raise ValueError('Historical bytes differ from Git blob: ' + name)


class HistoryGit:
    """One lazy session per sync. Only verified checkpoints may outlive it."""

    def __init__(self, git):
        self.git = git
        self.proc = None
        self.interrupted = False
        self.pending = None
        self.mark = 0
        self.blobs = set()
        self.identity = uuid4().hex
        self.scratch = ('refs/crs-import/' + self.identity).encode()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        proc = self.proc
        if proc is None:
            return
        try:
            if not self.interrupted:
                # The Windows Git launcher can exit before fast-import if killed.
                # At a protocol boundary discard the scratch ref and wait for Git.
                with self._exchange():
                    if self.pending is not None:
                        proc.stdin.write(b'\nreset ' + self.scratch + b'\n\n')
                    proc.stdin.write(b'done\n')
                    proc.stdin.close()
                    if proc.wait() or proc.stdout.read(1):
                        raise ValueError('Incomplete Git history import')
            if kind is None:
                if self.interrupted:
                    raise ValueError('Git history stream interrupted')
                if self.pending is not None:
                    raise ValueError('Unconfirmed historical CF tree')
        except ValueError:
            if kind is None:
                raise
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass

    @contextmanager
    def _exchange(self):
        if self.interrupted:
            raise ValueError('Git history stream interrupted')
        if self.proc is None:
            # Keep checkpoints packed and use fast compression only for this history stream.
            cmd, env = self.git.command('-c', 'fastimport.unpackLimit=0', '-c', 'pack.compression=1',
                                        'fast-import', '--quiet', '--done')
            self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL)
        # Limit only Git I/O. Fetching a revision or converting XML can take much longer.
        timer = Timer(240, self.proc.kill)
        timer.start()
        self.interrupted = True
        try:
            yield
            self.interrupted = False
        except OSError as exc:
            raise ValueError('Git history stream interrupted') from exc
        finally:
            timer.cancel()

    def view(self, oid):
        return _View(self, snapshot._object_id(oid))

    def _lookup(self, tree, path, expected):
        self.proc.stdin.write(b'ls ' + tree + b'"' + path + b'"\n')
        self.proc.stdin.flush()
        head, sep, name = self.proc.stdout.readline(len(path) + 128).partition(b'\t')
        if not sep or name != path + b'\n' or not head.startswith(expected):
            raise ValueError('Unexpected Git history entry')
        return snapshot._object_id(head[len(expected):].decode('ascii'))

    @contextmanager
    def _blob_entry(self, tree, name):
        path = snapshot.checked_path(name).encode()
        with self._exchange():
            oid = self._lookup(snapshot._object_id(tree).encode() + b' ', path, b'100644 blob ')
            self.blobs.add(oid)
            yield oid

    def blob(self, tree, name):
        with self._blob_entry(tree, name) as entry:
            oid = entry.encode()
            self.proc.stdin.write(b'cat-blob ' + oid + b'\n')
            self.proc.stdin.flush()
            pipe = self.proc.stdout
            size = blob_header(pipe, oid)
            raw = pipe.read(size)
            if len(raw) != size or pipe.read(1) != b'\n':
                raise ValueError('Truncated Git history blob')
            return raw

    @staticmethod
    def fingerprints(updates):
        # The projection supplies only bytes. Never accept a caller's digest for new content.
        identities = {}
        for path, raw in updates.items():
            if type(raw) is not bytes:
                raise ValueError('Historical XML requires immutable bytes: ' + path)
            identities[path] = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
        return identities

    def project(self, base, updates, *, moves=(), removed=(), files=None):
        """Start from the exact predecessor, including after a restored checkpoint."""
        if self.pending is not None:
            raise ValueError('Previous historical CF tree is still pending')
        parent = snapshot._object_id(base).encode()
        moves, removed = sorted(moves), sorted(removed)
        updates = dict(updates)
        _names(updates)
        for path in removed:
            snapshot.checked_path(path)
        for old, new in moves:
            snapshot.checked_path(old)
            snapshot.checked_path(new)
        # Production callers pin the preceding inventory to Git. Standalone
        # projections without that proof need the actual paths and blob IDs.
        entries = self.git.entries(base) if files is None and (moves or removed or updates) else {}
        prior = files if files is not None else entries
        structural = moves or removed or not updates.keys() <= prior.keys()
        origins = _layout(prior, moves, removed, updates) if structural else {}
        identities = self.fingerprints(updates) if files is not None else None
        known = {oid.decode('ascii') for oid in entries.values()}
        sources = {}
        reuse = {}
        if files is not None and structural:
            wanted = {info['sha256'] for path, info in identities.items()
                      if files.get(origins.get(path, path), {}).get('sha256') != info['sha256']}
            if wanted:
                reuse = (files.reused_paths(wanted) if type(files) is snapshot.HistoryInventory else
                         {info['sha256']:p for p, info in files.items() if info['sha256'] in wanted})
        with self._exchange():
            if files is not None:
                for _, target in moves:
                    name = target.encode()
                    self.proc.stdin.write(b'ls ' + parent + b' "' + name + b'"\n')
                    self.proc.stdin.flush()
                    if self.proc.stdout.readline(len(name)+128) != b'missing ' + name + b'\n':
                        raise ValueError('Occupied historical XML destination: ' + target)
                for path in [p for p,_ in moves] + removed:
                    sources[path] = self._lookup(parent + b' ', path.encode(), b'100644 blob ')
                    self.blobs.add(sources[path])
            self.mark += 1
            pipe = self.proc.stdin
            pipe.write(b'commit ' + self.scratch + b'\nmark :%d\n' % self.mark
                       + b'committer CRS Tools <crs-tools@localhost> 1 +0000\ndata 3\nXML\n'
                       + b'M 040000 ' + parent + b' xml\n')
            for old, new in moves:
                pipe.write(f'R "xml/{old}" "xml/{new}"\n'.encode())
            for path in removed:
                pipe.write(f'D "xml/{path}"\n'.encode())
            for path, raw in sorted(updates.items()):
                source = origins.get(path, path)
                if files is not None:
                    digest = identities[path]['sha256']
                    if source in files and files[source]['sha256'] == digest:
                        if (files[source]['bytes'] != len(raw)
                                or path in origins and sources[source] != _blob_id(raw)):
                            raise ValueError('Historical file inventory differs from Git')
                        if path not in origins:
                            del identities[path]
                        continue
                oid = _blob_id(raw)
                if files is None:
                    if entries.get(source) == oid.encode():
                        continue
                elif digest in reuse and oid not in self.blobs:
                    old = self._lookup(parent + b' ', reuse[digest].encode(), b'100644 blob ')
                    if old != oid:
                        raise ValueError('Historical file inventory differs from Git')
                    self.blobs.add(old)
                if oid in known or oid in self.blobs:
                    pipe.write(f'M 100644 {oid} xml/{path}\n'.encode())
                    continue
                pipe.write(b'M 100644 inline xml/' + path.encode() + b'\ndata %d\n' % len(raw))
                pipe.write(raw)
                pipe.write(b'\n')
                self.blobs.add(oid)
            self.pending = self._lookup(b'', b'xml', b'040000 tree ')
            return _View(self, self.pending, identities)

    def checkpoint(self, ref, saved):
        if not self.pending or saved['tree'] != self.pending or not re.fullmatch(
                r'refs/crs-sync/[0-9a-f]{64}/[0-9a-f]{64}', ref):
            raise ValueError('Unexpected Git history checkpoint')
        # Never replace another attempt's checkpoint. Preserve the metadata/xml layout.
        ref += '-' + self.identity
        raw = snapshot._encoded(saved)
        with self._exchange():
            pipe = self.proc.stdin
            pipe.write(b'M 100644 inline metadata\ndata %d\n' % len(raw) + raw + b'\n\n'
                       + b'reset ' + self.scratch + b'\n\nreset ' + ref.encode()
                       + b'\nfrom :%d\n\ncheckpoint\nget-mark :%d\n' % (self.mark, self.mark))
            pipe.flush()
            oid = snapshot._object_id(self.proc.stdout.readline(64).decode('ascii').rstrip('\n'))
            self.pending = None
            return ref, oid
