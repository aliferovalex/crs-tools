"""Lifetime of a writer and its platform subprocess, independent of PID visibility."""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
import os
import subprocess


class Busy(ValueError):
    pass


_descriptors = ContextVar('crs_writer_descriptors', default=())


@contextmanager
def writer(path, message):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        if os.name == 'nt':
            # CREATE_NEW and deletion on last handle close are atomic even on forced exit.
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY)
            except (FileExistsError, PermissionError):
                raise Busy(message) from None
            stack.callback(os.close, fd)
        else:
            import fcntl
            # Keep the advisory lock inode. The visible marker is also respected by older clients.
            guard = stack.enter_context(path.with_suffix('.guard').open('a+b'))
            fd = guard.fileno()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Busy(message) from None
            if os.path.lexists(path):
                if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
                        or path.stat().st_size != len(b'crs-writer') or path.read_bytes() != b'crs-writer'):
                    raise Busy(message)
                path.unlink()
            with path.open('xb') as marker:
                marker.write(b'crs-writer')
            stack.callback(path.unlink)
        token = _descriptors.set(_descriptors.get() + (fd,))
        try:
            yield
        finally:
            _descriptors.reset(token)


@contextmanager
def child_options():
    fds = _descriptors.get()
    if not fds:
        yield {}
    elif os.name != 'nt':
        yield {'pass_fds': fds}
    else:
        import msvcrt
        with ExitStack() as stack:
            handles = []
            for fd in fds:
                duplicate = os.dup(fd)
                stack.callback(os.close, duplicate)
                handle = msvcrt.get_osfhandle(duplicate)
                os.set_handle_inheritable(handle, True)
                handles.append(handle)
            yield {'startupinfo': subprocess.STARTUPINFO(lpAttributeList={'handle_list': handles})}
