"""Verify the minimum release within a tool's supported version line."""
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
_ALPHA = re.compile(r'(0)\.(0)\.(0|[1-9][0-9]*)-alpha')


def require(path, program, minimum, *, timeout=15, alpha=False):
    """Return stable version components or the verified public alpha label."""
    required = '.'.join(map(str, minimum)) + ('-alpha' if alpha else '')
    requirement = f'{required} or newer'
    try:
        result = subprocess.run([str(path), '--version'], capture_output=True, timeout=timeout)
        name, _, version = result.stdout.decode('utf-8-sig').strip().partition(' ')
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise ValueError(f'Cannot verify {program} version. Install {program} {requirement}') from None
    valid = name == program and result.returncode == 0
    match = (_ALPHA if alpha else _RELEASE).fullmatch(version) if valid else None
    if match is None:
        channel = 'public alpha' if alpha else 'stable'
        raise ValueError(f'Expected a {channel} {program} version {requirement}')
    actual = tuple(map(int, match.groups()))
    if actual < minimum:
        raise ValueError(f'{program} {requirement} is required. Found {version}')
    return version if alpha else actual
