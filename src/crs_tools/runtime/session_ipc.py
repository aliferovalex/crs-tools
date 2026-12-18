"""Local byte-only IPC. No pickle, TCP or on-disk credential storage."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path

# Only a routing identifier is inherited by MCP workers. It grants no access.
MCP_SCOPE = 'CRS_MCP_SESSION_ID'


def scope(path, instance=''):
    name = os.path.normcase(str(Path(path).resolve()))
    return hashlib.sha256((name + '\0' + instance).encode()).hexdigest()[:40]


if os.name == 'nt':
    import ctypes as c
    from ctypes import wintypes as w
    from multiprocessing.connection import PipeListener, PipeConnection
    import _winapi

    kernel = c.WinDLL('kernel32', use_last_error=True)
    security = c.WinDLL('advapi32', use_last_error=True)
    kernel.CreateNamedPipeW.restype = w.HANDLE
    kernel.LocalFree.argtypes = [w.HANDLE]

    class Attributes(c.Structure):
        _fields_ = [('size', w.DWORD), ('descriptor', w.LPVOID), ('inherit', w.BOOL)]

    class LogonGroup(c.Structure):
        _fields_ = [('count', w.DWORD), ('sid', w.LPVOID), ('attributes', w.DWORD)]

    def check(value):
        if not value:
            raise c.WinError(c.get_last_error())

    def logon_sid(process):
        token = w.HANDLE()
        check(security.OpenProcessToken(process, 8, c.byref(token)))  # TOKEN_QUERY
        try:
            size = w.DWORD()
            security.GetTokenInformation(token, 28, None, 0, c.byref(size))  # TokenLogonSid
            data = c.create_string_buffer(size.value)
            check(security.GetTokenInformation(token, 28, data, size, c.byref(size)))
            group = LogonGroup.from_buffer(data)
            if group.count != 1:
                raise PermissionError
            sid = w.LPWSTR()
            check(security.ConvertSidToStringSidW(w.LPVOID(group.sid), c.byref(sid)))
            try:
                return sid.value
            finally:
                kernel.LocalFree(sid)
        finally:
            kernel.CloseHandle(token)

    def address(scope):
        return r'\\.\pipe\crs-auth-' + logon_sid(w.HANDLE(-1)) + '-' + scope

    class LocalListener(PipeListener):
        def _new_handle(self, first=False):
            # Protected DACL grants only the current Windows logon session.
            descriptor = w.LPVOID()
            sddl = 'D:P(A;;GA;;;' + logon_sid(w.HANDLE(-1)) + ')'
            check(security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, c.byref(descriptor), None))
            try:
                attrs = Attributes(c.sizeof(Attributes), descriptor, False)
                flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
                if first:
                    flags |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
                mode = _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | 8  # REJECT_REMOTE_CLIENTS
                handle = kernel.CreateNamedPipeW(self._address, flags, mode, 255, 512, 512, 0, c.byref(attrs))
                check(handle != w.HANDLE(-1).value)
                return handle
            finally:
                kernel.LocalFree(descriptor)

    def connect(scope):
        name = address(scope)
        _winapi.WaitNamedPipe(name, 5000)
        # SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION prevents impersonation.
        handle = _winapi.CreateFile(name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0,
                                    _winapi.NULL, _winapi.OPEN_EXISTING,
                                    _winapi.FILE_FLAG_OVERLAPPED | 0x110000, _winapi.NULL)
        try:
            pid = w.DWORD()
            check(kernel.GetNamedPipeServerProcessId(w.HANDLE(handle), c.byref(pid)))
            kernel.OpenProcess.restype = w.HANDLE
            process = w.HANDLE(kernel.OpenProcess(0x1000, False, pid))  # QUERY_LIMITED_INFORMATION
            check(process)
            try:
                if logon_sid(process) != logon_sid(w.HANDLE(-1)):
                    raise PermissionError
            finally:
                kernel.CloseHandle(process)
            _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
            return PipeConnection(handle)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise

    @contextmanager
    def listen(scope):
        server = LocalListener(address(scope))
        try:
            yield server
        finally:
            server.close()

else:
    from multiprocessing.connection import Client, Listener
    import stat

    def address(scope, create=False):
        folder = Path('/tmp') / ('crs-auth-' + str(os.getuid()))
        if create:
            folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError
        return str(folder / scope)

    def connect(scope):
        return Client(address(scope), family='AF_UNIX')

    def listen(scope):
        return Listener(address(scope, create=True), family='AF_UNIX')
