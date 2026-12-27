"""Read pinned blobs and build resumable complete CF trees in one fast-import process."""
from contextlib import contextmanager
from hashlib import sha1
import re
import subprocess
from threading import Timer
from uuid import uuid4

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace.git_baseline import Tree
from crs_tools.workspace.git_repository import blob_header


class _View(Tree):
    def __init__(self, stream, tree):
        super().__init__(stream.git, tree)
        self.stream = stream

    def blob(self, name):
        return self.stream.blob(self.tree, name)

    def verify_blob(self, name, raw):
        """Check the Git entry for already available bytes without requesting cat-blob."""
        if self.stream.pending is not None:
            raise ValueError('Unconfirmed historical CF tree')
        digest = sha1(b'blob %d\0' % len(raw))
        digest.update(raw)
        with self.stream._blob_entry(self.tree, name) as oid:
            if oid != digest.hexdigest():
                raise ValueError('Historical bytes differ from Git blob: ' + name)


class HistoryGit:
    """One lazy session per sync. Only verified checkpoints may outlive it."""

    def __init__(self, git):
        self.git = git
        self.proc = None
        self.interrupted = False
        self.pending = None
        self.mark = 0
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
            yield self._lookup(snapshot._object_id(tree).encode() + b' ', path, b'100644 blob ')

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

    def project(self, base, updates):
        """Start from the exact predecessor, including after a restored checkpoint."""
        if self.pending is not None:
            raise ValueError('Previous historical CF tree is still pending')
        parent = snapshot._object_id(base).encode()
        paths = [snapshot.checked_path(p) for p in sorted(updates)]
        if len({p.casefold() for p in paths}) != len(paths):
            raise ValueError('Ambiguous historical XML paths')
        with self._exchange():
            self.mark += 1
            pipe = self.proc.stdin
            pipe.write(b'commit ' + self.scratch + b'\nmark :%d\n' % self.mark
                       + b'committer CRS Tools <crs-tools@localhost> 1 +0000\ndata 3\nXML\n'
                       + b'M 040000 ' + parent + b' xml\n')
            for path in paths:
                raw = updates[path]
                pipe.write(b'M 100644 inline xml/' + path.encode() + b'\ndata %d\n' % len(raw))
                pipe.write(raw)
                pipe.write(b'\n')
            self.pending = self._lookup(b'', b'xml', b'040000 tree ')
            return self.view(self.pending)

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
