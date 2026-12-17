"""Path and content checks for immutable export inputs, independent of compilation."""
from hashlib import sha256
from pathlib import Path, PurePosixPath

import resource_limits


def relative(value: str) -> str:
    """Require the canonical relative path used in partial export manifests."""
    if (not isinstance(value, str) or not value or '\\' in value or ':' in value
            or '\0' in value or PurePosixPath(value).is_absolute()
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise ValueError('Invalid partial export path')
    return value


def _checked_path(base: Path, name: str, row: dict) -> Path:
    path = base / relative(name)
    if getattr(row, 'branch', None):
        from partial_snapshot import checked_source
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
