"""Check the minimum ibcmd-rs release shared by all conversion paths."""
from functools import lru_cache
from pathlib import Path
import re
import subprocess


MINIMUM_VERSION = (0, 9, 0)
MINIMUM_RELEASE = '.'.join(map(str, MINIMUM_VERSION))
VERSION_LINE = re.compile(r'ibcmd-rs (0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\+[0-9A-Za-z.-]+)?')


@lru_cache(maxsize=32)
def _checked_version(path, file_signature):
    try:
        result = subprocess.run([str(path), '--version'], capture_output=True, timeout=15)
        version = result.stdout.decode('utf-8-sig').strip()
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise ValueError(f'Cannot verify ibcmd-rs version. Install ibcmd-rs {MINIMUM_RELEASE} or newer') from None
    match = VERSION_LINE.fullmatch(version) if result.returncode == 0 else None
    if match is None:
        raise ValueError(f'Expected a stable ibcmd-rs version {MINIMUM_RELEASE} or newer')
    actual = tuple(map(int, match.groups()))
    if actual < MINIMUM_VERSION:
        found = '.'.join(map(str, actual))
        raise ValueError(f'ibcmd-rs {MINIMUM_RELEASE} or newer is required. Found {found}')
    return actual


def require(executable):
    """Validate the executable again if it was replaced during this process."""
    path = Path(executable).resolve()
    try:
        current = path.stat()
    except OSError:
        raise ValueError('ibcmd executable not found') from None
    if not path.is_file():
        raise ValueError('ibcmd executable not found')
    stamp = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns)
    return _checked_version(path, stamp)
