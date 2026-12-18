"""Count logical bytes by path and allocated bytes once per volume and file ID."""
import os
import stat


def _portable(folder):
    with os.scandir(folder) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            yield (entry.name, stat.S_ISDIR(info.st_mode), not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)),
                info.st_ino, info.st_size, info.st_blocks * 512)


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    import struct

    # FILE_ID_BOTH_DIR_INFO returns the file ID and allocation together. On NTFS
    # a separate stat per directory entry would open hundreds of thousands of files.
    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _open = _kernel.CreateFileW
    _open.restype = wintypes.HANDLE
    _open.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _list = _kernel.GetFileInformationByHandleEx
    _list.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _close = _kernel.CloseHandle
    _close.argtypes = [wintypes.HANDLE]

    def _windows(folder):
        # FILE_LIST_DIRECTORY, share read/write/delete, OPEN_EXISTING,
        # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
        handle = _open(str(folder), 1, 7, None, 3, 0x02200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            buf = ctypes.create_string_buffer(65536)
            while _list(handle, 10, buf, len(buf)):  # FileIdBothDirectoryInfo
                offset = 0
                while True:
                    step, = struct.unpack_from('<I', buf, offset)
                    size, allocated, attrs, length = struct.unpack_from('<QQII', buf, offset+40)
                    ident, = struct.unpack_from('<Q', buf, offset+96)
                    start = offset + 104
                    name = buf[start:start+length].decode('utf-16le', 'surrogatepass')
                    if name not in ('.','..'):
                        yield name, bool(attrs & 16), bool(attrs & 1024), ident, size, allocated
                    if not step:
                        break
                    offset += step
            if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _close(handle)


def measure(roots):
    """Roots are non-overlapping components. Do not follow junctions or symlinks."""
    seen = set()
    rows = []
    for label, path in roots:
        row = dict(component=label, files=0, logical_bytes=0, allocated_bytes=0,
                   repeated_bytes=0, skipped_links=0, errors=0)
        rows.append(row)
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
                row['skipped_links'] += 1
                continue
            single = stat.S_ISREG(info.st_mode)
            if (not single and not stat.S_ISDIR(info.st_mode)) or path.resolve(strict=True) != path.absolute():
                raise ValueError('Unsafe storage directory')
        except FileNotFoundError:
            row['missing'] = True
            continue
        except (OSError, ValueError):
            row['errors'] += 1
            continue
        pending = [path.parent if single else path]
        while pending:
            folder = pending.pop()
            try:
                for name, directory, link, ident, size, allocated in (
                        _windows if os.name == 'nt' else _portable)(folder):
                    if single and (directory or name != path.name):
                        continue
                    if link:
                        row['skipped_links'] += 1
                    elif directory:
                        pending.append(folder/name)
                    else:
                        row['files'] += 1
                        row['logical_bytes'] += size
                        if not ident:
                            row['errors'] += 1
                            continue
                        identity = (info.st_dev, ident)
                        if identity in seen:
                            row['repeated_bytes'] += allocated
                        else:
                            seen.add(identity)
                            row['allocated_bytes'] += allocated
            except OSError:
                row['errors'] += 1
    totals = {k:sum(r[k] for r in rows) for k in (
        'files','logical_bytes','allocated_bytes','repeated_bytes','skipped_links','errors')}
    return dict(status='partial' if totals['errors'] else 'measured', components=rows,
                unique_files=len(seen), **totals)
