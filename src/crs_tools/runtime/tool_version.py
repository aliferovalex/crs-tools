"""Verify a stable release or an explicitly supported preview."""
import re
import subprocess
import sys


MIN_PYTHON = (3, 11)
PYTHON_VERSION = '.'.join(map(str, MIN_PYTHON))


def require_python():
    """Fail before importing a command that needs the supported Python runtime."""
    if sys.version_info < MIN_PYTHON:
        raise SystemExit(f'CRS Tools requires Python {PYTHON_VERSION} or newer.')


_RELEASE = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\+[0-9A-Za-z.-]+)?')


def require(path, program, minimum, *, timeout=15, preview=None):
    """Return stable version components or the exact preview label."""
    required = '.'.join(map(str, minimum))
    requirement = f'{required} or newer' + (f' or {preview}' if preview else '')
    try:
        result = subprocess.run([str(path), '--version'], capture_output=True, timeout=timeout)
        name, _, version = result.stdout.decode('utf-8-sig').strip().partition(' ')
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise ValueError(f'Cannot verify {program} version. Install {program} {requirement}') from None
    valid = name == program and result.returncode == 0
    if valid and preview and version == preview:
        return version
    match = _RELEASE.fullmatch(version) if valid else None
    if match is None:
        raise ValueError(f'Expected a stable {program} version {requirement}')
    actual = tuple(map(int, match.groups()))
    if actual < minimum:
        raise ValueError(f'{program} {requirement} is required. Found {version}')
    return actual
