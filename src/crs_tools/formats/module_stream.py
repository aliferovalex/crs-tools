"""Read the non-text members of 1C module containers and verify preservation."""
import io

from crs_tools.formats import cf_container


def module_companions(raw):
    """Read-only proof: protected/compound module companions cannot change."""
    if raw.startswith(b'\xef\xbb\xbf'):
        return {}
    stream = io.BytesIO(raw)
    container = cf_container.detect_format(stream)
    container.read(stream)
    if 'text' not in container.files:
        raise ValueError('Protected module has no editable text')
    return {name: b''.join(entry.data) for name, entry in container.files.items() if name != 'text'}


def default_module_companions(companions):
    """The stock compiler may add its default info block to a text-only module."""
    return not companions or (companions.keys()=={'info'} and
        companions['info'].removeprefix(b'\xef\xbb\xbf')==b'{3,1,0,"",0}')


class ModuleCompanionMismatch(ValueError):
    """A compiled module lost or changed source container data."""


def verify_companions(before, after):
    old,new=module_companions(before),module_companions(after)
    if old!=new and not (default_module_companions(old) and default_module_companions(new)):
        raise ModuleCompanionMismatch('Compiler changed non-text module companions')
