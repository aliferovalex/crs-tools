"""Check the minimum ibcmd-rs release shared by all conversion paths."""
from functools import lru_cache
from pathlib import Path
from crs_tools.runtime import tool_version


MINIMUM_VERSION = (0, 9, 0)
SUPPORTED_PREVIEW = '0.0.10-alpha'


@lru_cache(maxsize=32)
def _checked_version(path, file_signature):
    return tool_version.require(path, 'ibcmd-rs', MINIMUM_VERSION, preview=SUPPORTED_PREVIEW)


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
