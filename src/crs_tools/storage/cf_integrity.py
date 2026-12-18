"""Windows evidence for reusing a checked, immutable local CF across invocations."""
from contextlib import contextmanager, suppress
import ctypes as ct
import json
import os
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile


PROOF = 'verified-cf.bin'
_READ_FILE_USN = 0x900EB
_SHARE_READ = 1
_OPEN_EXISTING = 3
_GENERIC_READ = 0x80000000
_UI_FORBIDDEN = 1


class _Blob(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('data', ct.c_void_p)]


def _protect(data, *, decode=False):
    """DPAPI user scope. The cache is optional and must never prompt for input."""
    api = ct.WinDLL('crypt32', use_last_error=True)
    transform = api.CryptUnprotectData if decode else api.CryptProtectData
    raw = ct.create_string_buffer(data)
    source = _Blob(len(data), ct.addressof(raw))
    result = _Blob()
    if not transform(ct.byref(source), None, None, None, None, _UI_FORBIDDEN, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


def _identity(kernel, handle, path):
    fs = ct.create_unicode_buffer(32)
    serial = ct.c_uint32()
    if not kernel.GetVolumeInformationByHandleW(handle, None, 0, ct.byref(serial), None, None, fs, len(fs)):
        return None
    if fs.value != 'NTFS':
        return None
    info = ct.create_string_buffer(40)  # FILE_BASIC_INFO
    if not kernel.GetFileInformationByHandleEx(handle, 0, info, len(info)):
        return None
    changed = struct.unpack_from('<q', info.raw, 24)[0]
    record = ct.create_string_buffer(4096)
    count = ct.c_uint32()
    if not kernel.DeviceIoControl(handle, _READ_FILE_USN, None, 0, record, len(record), ct.byref(count), None):
        return None
    # Only USN_RECORD_V2 carries the 64-bit NTFS reference used below.
    length, version, _, reference, _, usn = struct.unpack_from('<IHHQQq', record.raw)
    stat = path.stat()
    if (version != 2 or not 60 <= length <= count.value or reference != stat.st_ino
            or not reference or usn <= 0 or changed <= 0):
        return None
    return (serial.value, reference, usn, changed, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


class Evidence:
    def __init__(self, path, identity):
        self.file = path.parents[2] / PROOF
        self.identity = identity
        self.generation = path.parent.name

    def _value(self, checksum):
        return json.dumps(['crs-cf-1', self.generation, self.identity, checksum]).encode('ascii')

    def matches(self, checksum):
        try:
            if self.file.is_symlink() or not self.file.is_file():
                return False
            with self.file.open('rb') as stream:
                raw = stream.read(4097)
            return 0 < len(raw) <= 4096 and _protect(raw, decode=True) == self._value(checksum)
        except OSError:
            return False

    def remember(self, checksum):
        # No failure writing an optional acceleration hint can invalidate a good hash.
        temporary = None
        try:
            raw = _protect(self._value(checksum))
            with NamedTemporaryFile(dir=self.file.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
            os.replace(temporary, self.file)
            temporary = None
        except OSError:
            pass
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink()


@contextmanager
def pin(path):
    """Share only for reading. A missing NTFS capability always means a full hash."""
    if (os.name != 'nt' or path.name != 'base.cf' or path.parent.parent.name != 'generations'
            or path.resolve() != path or not path.drive.endswith(':')):
        yield None
        return
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    if kernel.GetDriveTypeW(path.anchor) not in (2, 3):  # removable or fixed local disk
        yield None
        return
    kernel.CreateFileW.restype = ct.c_void_p
    handle = ct.c_void_p(kernel.CreateFileW(str(path), _GENERIC_READ, _SHARE_READ, None, _OPEN_EXISTING, 0, None))
    if handle.value == ct.c_void_p(-1).value:
        if ct.get_last_error() == 32:
            raise ValueError('CF generation is open for writing')
        yield None
        return
    try:
        identity = _identity(kernel, handle, path)
        yield Evidence(path, identity) if identity else None
    finally:
        kernel.CloseHandle(handle)
