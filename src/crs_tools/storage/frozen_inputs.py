"""Path and content checks for immutable export inputs, independent of compilation."""
from hashlib import sha256
import os
import re
import stat
from pathlib import Path, PurePosixPath

from crs_tools.runtime import resource_limits


def relative(value: str) -> str:
    """Require the canonical relative path used in partial export manifests."""
    if (not isinstance(value, str) or not value or '\\' in value or ':' in value
            or '\0' in value or PurePosixPath(value).is_absolute()
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise ValueError('Invalid partial export path')
    return value


def snapshot_id(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{32}',value)


def require_snapshot_id(value, error='Invalid partial baseline identity'):
    if not snapshot_id(value):
        raise ValueError(error)
    return value


def file_stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def branch_source(base, prefix, origin):
    if (base.name!='xml' or base.parent.parent.name!='baselines' or
            not snapshot_id(base.parent.name) or not snapshot_id(origin) or origin==base.parent.name):
        raise ValueError('Invalid shared XML snapshot boundary')
    return base.parent.parent / origin / 'xml' / prefix


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0) & 0x400)


def require_link(base, prefix, origin):
    """The target must be a physical directory at the same path in a sibling."""
    expected = branch_source(base,prefix,origin)
    link = base / prefix
    if not is_link(link.lstat()) or not expected.is_dir() or expected.resolve(strict=True)!=expected:
        raise ValueError('Missing or indirect shared XML directory: '+prefix)
    raw = os.readlink(link)
    if os.name=='nt':
        raw = raw.removeprefix('\\\\?\\')
    if Path(raw)!=expected or link.resolve(strict=True)!=expected:
        raise ValueError('Unexpected shared XML directory target: '+prefix)
    return expected


def checked_source(base, name, row):
    """Accept only the particular branch of a verified frozen record."""
    base = base.resolve(strict=True)
    physical = base / name
    branch = getattr(row,'branch',None)
    if branch:
        prefix,origin = branch
        if not name.startswith(prefix+'/'):
            raise ValueError('Shared file outside recorded branch')
        physical = require_link(base,prefix,origin) / name[len(prefix)+1:]
    if physical.resolve(strict=True)!=physical or is_link(physical.lstat()):
        raise ValueError('Missing, changed or unsafe frozen partial file: '+name)
    return physical


def _checked_path(base: Path, name: str, row: dict) -> Path:
    path = base / relative(name)
    if getattr(row, 'branch', None):
        physical = checked_source(base, name, row)
        if physical.stat().st_size != row['bytes']:
            raise ValueError('Frozen partial file size changed: '+name)
        return physical
    if path.is_symlink() or base.resolve() not in path.resolve().parents or path.stat().st_size != row['bytes']:
        raise ValueError('Missing, changed or unsafe frozen partial file: '+name)
    return path


def frozen_bytes(base: Path, name: str, row: dict) -> bytes:
    """Verify the exact buffer passed to an in-memory parser."""
    data = base.blob(name) if hasattr(base, 'blob') else _checked_path(base, name, row).read_bytes()
    return checked_bytes(name, row, data)


def checked_bytes(name, row, data):
    if len(data) != row['bytes'] or sha256(data).hexdigest() != row['sha256']:
        raise ValueError('Frozen source file was modified: '+name)
    return data


def frozen_file(base: Path, name: str, row: dict) -> Path:
    """Verify containment and the frozen size and SHA-256 before use."""
    path = _checked_path(base, name, row)
    if resource_limits.file_digest(path) != row['sha256']:
        raise ValueError('Frozen source file was modified: '+name)
    return path
