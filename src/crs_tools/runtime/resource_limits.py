"""Per-process resource policy shared by CLI, OneScript and Python workers."""
from functools import lru_cache
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import shutil

MiB = 1024 * 1024
GiB = 1024 * MiB
DISK_CHECK_INTERVAL = 16*MiB
DEFAULTS = dict(message_bytes=8*GiB, storage_bytes=4*GiB, record_bytes=4*GiB,
                cf_bytes=4*GiB, image_bytes=8*GiB, export_file_bytes=4*GiB,
                export_total_bytes=16*GiB, export_files=262144, packet_bytes=4*GiB, module_bytes=16*MiB,
                read_context_bodies=256)
_scope=ContextVar('crs_resource_limits',default=None)


def validate(values):
    if not isinstance(values, dict) or set(values)-set(DEFAULTS):
        raise ValueError('Invalid resource limit names')
    if any(type(value) is not int or not 0 < value <= 2**63-1 for value in values.values()):
        raise ValueError('Resource limits must be positive integer values')
    return dict(values)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('Duplicate resource limit')
        result[key] = value
    return result


@lru_cache(maxsize=8)
def parse(raw):
    if len(raw.encode('utf-8')) > 65536: raise ValueError('Oversized resource policy')
    return validate(json.loads(raw, object_pairs_hook=unique))


@lru_cache(maxsize=8)
def read_policy_file(path):
    source=Path(path)
    if source.stat().st_size>65536:raise ValueError('Oversized resource policy')
    return source.read_text(encoding='utf-8-sig')


def overrides():
    if _scope.get() is not None:return _scope.get()
    raw = os.environ.get('CRS_LIMITS_JSON')
    if raw is None:
        path = os.environ.get('CRS_LIMITS_FILE')
        if path:
            raw = read_policy_file(path)
    return parse(raw) if raw is not None else {}


def get(name, default=None, *, file_backed=False):
    if file_backed:return overrides().get(name)
    return overrides().get(name, DEFAULTS[name] if default is None else default)


@contextmanager
def scope(values):
    token=_scope.set(validate(values))
    try:yield
    finally:_scope.reset(token)


def file_digest(path, algorithm='sha256'):
    import hashlib
    result = hashlib.new(algorithm)
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''): result.update(chunk)
    return result.hexdigest()


class ContextCapacityExceeded(ValueError):
    """An independent selection can be retried as smaller complete fragments."""


def available_memory():
    """Available physical bytes, or None when the host cannot report them."""
    try:
        if os.name == 'nt':
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32),
                            ('total', ctypes.c_uint64), ('available', ctypes.c_uint64),
                            ('remaining', ctypes.c_uint64 * 5)]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.available
            return None
        info = Path('/proc/meminfo')
        if info.is_file():
            for line in info.read_text(encoding='ascii').splitlines():
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) * 1024
        pages = os.sysconf('SC_AVPHYS_PAGES')
        if pages >= 0:
            return pages * os.sysconf('SC_PAGE_SIZE')
    except (AttributeError, OSError, ValueError):
        pass
    return None


class ContextBudget:
    """Reserve room for inputs, conversion and output on the actual scratch volume."""

    def __init__(self, directory=None):
        if directory is None:
            from tempfile import gettempdir
            directory = gettempdir()
        folder = Path(directory).absolute()
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        memory = available_memory()
        budgets = {'image_bytes': get('image_bytes'), 'disk space': shutil.disk_usage(folder).free // 2}
        if memory is not None:
            budgets['available memory'] = memory // 3
        self.reason = min(budgets, key=budgets.get)
        self.capacity = budgets[self.reason]
        self.body_limit = overrides().get('read_context_bodies')
        if memory is None and self.body_limit is None:
            self.body_limit = DEFAULTS['read_context_bodies']

    def require(self, size, bodies=0):
        if self.body_limit is not None and bodies > self.body_limit:
            raise ContextCapacityExceeded('Addressed context exceeds read_context_bodies')
        if size > self.capacity:
            raise ContextCapacityExceeded(
                f'Addressed context exceeds {self.reason}: {size} bytes, budget {self.capacity}')

    def check_index(self, index, names, *, used=0):
        """Use only the selected fingerprints. Missing sizes are checked during decoding."""
        packed = index.get('packed_entries')
        if packed is None:
            return
        total = used
        for key in names:
            row = packed.get(key)
            if row is not None:
                total += row['bytes']
        self.require(total)


class OutputSpace:
    """Recheck free space by write volume and account for bytes between checks."""
    def __init__(self, directory, *, purpose='decoded storage'):
        self.directory=directory
        self.purpose=purpose
        self.remaining=0

    def require(self,size):
        free=shutil.disk_usage(self.directory).free
        if size>free:
            raise ValueError(f'Insufficient disk space for {self.purpose}: need {size} bytes, available {free}')
        self.remaining=min(free,DISK_CHECK_INTERVAL)

    def consume(self,size):
        if size>self.remaining:self.require(size)
        self.remaining-=size
