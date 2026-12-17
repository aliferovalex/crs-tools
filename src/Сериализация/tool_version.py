"""Verify a stable release reported by the configured executable."""
import re
import subprocess


_RELEASE = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\+[0-9A-Za-z.-]+)?')


def require(path, program, minimum, *, timeout=15):
    required = '.'.join(map(str, minimum))
    try:
        result = subprocess.run([str(path), '--version'], capture_output=True, timeout=timeout)
        name, _, version = result.stdout.decode('utf-8-sig').strip().partition(' ')
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise ValueError(f'Cannot verify {program} version. Install {program} {required} or newer') from None
    match = _RELEASE.fullmatch(version) if name == program and not result.returncode else None
    if match is None:
        raise ValueError(f'Expected a stable {program} version {required} or newer')
    actual = tuple(map(int, match.groups()))
    if actual < minimum:
        raise ValueError(f'{program} {required} or newer is required. Found {version}')
    return actual
