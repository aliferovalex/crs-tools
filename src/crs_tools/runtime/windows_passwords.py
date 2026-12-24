"""Per-user Windows password storage for CRS Tools profiles."""

import ctypes as ct
from ctypes import wintypes as wt
import os


class _Credential(ct.Structure):
    _fields_ = [
        ('Flags', wt.DWORD), ('Type', wt.DWORD), ('TargetName', wt.LPWSTR),
        ('Comment', wt.LPWSTR), ('LastWritten', wt.FILETIME), ('CredentialBlobSize', wt.DWORD),
        ('CredentialBlob', ct.c_void_p), ('Persist', wt.DWORD), ('AttributeCount', wt.DWORD),
        ('Attributes', ct.c_void_p), ('TargetAlias', wt.LPWSTR), ('UserName', wt.LPWSTR),
    ]


_GENERIC = 1
_LOCAL_MACHINE = 2  # Persist for the same Windows user on this computer.


def _api():
    if os.name != 'nt':
        raise OSError('Requires Windows')
    api = ct.WinDLL('advapi32', use_last_error=True)
    pointer = ct.POINTER(_Credential)
    api.CredWriteW.argtypes = [pointer, wt.DWORD]
    api.CredWriteW.restype = wt.BOOL
    api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(pointer)]
    api.CredReadW.restype = wt.BOOL
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None
    return api


def save(identity, username, password):
    api = _api()
    data = ct.create_string_buffer(password.encode('utf-16-le'))
    record = _Credential(Type=_GENERIC, TargetName='CRS Tools/' + identity, UserName=username,
                         Persist=_LOCAL_MACHINE, CredentialBlobSize=ct.sizeof(data) - 1,
                         CredentialBlob=ct.addressof(data))
    try:
        if not api.CredWriteW(ct.byref(record), 0):
            raise OSError('Could not save CRS credential')
    finally:
        ct.memset(data, 0, ct.sizeof(data))


def read(identity, username):
    api = _api()
    pointer = ct.POINTER(_Credential)()
    if not api.CredReadW('CRS Tools/' + identity, _GENERIC, 0, ct.byref(pointer)):
        raise OSError('CRS credential unavailable')
    try:
        record = pointer.contents
        if record.UserName != username or record.Type != _GENERIC:
            raise OSError('CRS credential identity mismatch')
        if not record.CredentialBlobSize:
            return ''
        return ct.string_at(record.CredentialBlob, record.CredentialBlobSize).decode('utf-16-le')
    finally:
        api.CredFree(pointer)


def set_environment(name, password):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, password)
    # Notify the desktop. Existing processes still need a restart.
    notify = ct.WinDLL('user32').SendMessageTimeoutW
    notify.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPCWSTR, wt.UINT, wt.UINT, ct.c_void_p]
    notify.restype = ct.c_ssize_t
    return bool(notify(0xffff, 0x001A, 0, 'Environment', 2, 2000, None))
