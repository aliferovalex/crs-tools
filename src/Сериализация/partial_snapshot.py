"""Indexed, immutable XML trees. Never follow an unrecorded directory link."""
import os
from pathlib import Path
import re
import stat

import resource_limits


# A small export fits in one verification batch. Keep its exhaustive check.
SCAN_BATCH = 512


class SharedFile(dict):
    """Runtime proof attached by the coverage reader, never taken from file fields."""
    __slots__ = ('branch',)


def parents(name):
    while '/' in name:
        name = name.rsplit('/',1)[0]
        yield name


def _identity(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{32}',value)


def _branch(name, links):
    for prefix in parents(name):
        if prefix in links:
            return prefix,links[prefix]
    return None


def bind(files, links):
    """Validate the prefix map without I/O. Reads verify the physical targets."""
    from frozen_inputs import relative
    if not isinstance(links,dict):
        raise ValueError('Invalid shared directory map')
    pending = set(links)
    for prefix, origin in links.items():
        relative(prefix)
        if not _identity(origin) or prefix in files or _branch(prefix,links):
            raise ValueError('Invalid shared directory origin')
    for name,row in files.items():
        branch = _branch(name,links)
        if branch:
            pending.discard(branch[0])
            linked = SharedFile(row)
            linked.branch = branch
            files[name] = linked
    if pending:
        raise ValueError('Shared directory has no indexed files')


def _source(base, prefix, origin):
    if (base.name!='xml' or base.parent.parent.name!='baselines' or
            not _identity(base.parent.name) or not _identity(origin) or origin==base.parent.name):
        raise ValueError('Invalid shared XML snapshot boundary')
    return base.parent.parent / origin / 'xml' / prefix


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0) & 0x400)


def require_link(base, prefix, origin):
    """The target must be a physical directory at the same path in a sibling."""
    expected = _source(base,prefix,origin)
    link = base / prefix
    if not _is_link(link.lstat()) or not expected.is_dir() or expected.resolve(strict=True)!=expected:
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
    if physical.resolve(strict=True)!=physical or _is_link(physical.lstat()):
        raise ValueError('Missing, changed or unsafe frozen partial file: '+name)
    return physical


def _join(source,destination):
    if os.name=='nt':
        import _winapi
        _winapi.CreateJunction(str(source),str(destination))
    else:
        os.symlink(source,destination,target_is_directory=True)


def freeze(source,target,old_files,changes,files,previous,*,physical=()):
    """Expand only paths to changed entries and already split branches."""
    from frozen_inputs import frozen_file, relative
    source = source.resolve(strict=True)
    target.mkdir()
    target = target.resolve(strict=True)
    if source.parent.parent != target.parent.parent:
        raise ValueError('Snapshots must share a cache')
    edited = changes.keys() | (old_files.keys()-files.keys())
    if not (files.keys()-old_files.keys()) <= changes.keys():
        raise ValueError('New files lack content')
    split = {parent for name in edited | previous.keys() | set(physical) for parent in parents(name)}
    for name in edited & old_files.keys():
        frozen_file(source,name,old_files[name])
    # A branch is always a physical source, even if the previous snapshot
    # already shared it. Never link to an intermediate link.
    branches = {}
    ordinary = []
    inherited = 0
    for name in files:
        relative(name)
        if name not in edited:
            path = next((p for p in reversed(list(parents(name))) if p not in split),None)
            if path:
                origin = getattr(old_files[name],'branch',('',source.parent.name))[1]
                if branches.setdefault(path,origin)!=origin:
                    raise ValueError('Mixed sources in shared XML directory')
                inherited += 1
                continue
        ordinary.append(name)
    for prefix,origin in branches.items():
        directory = _source(target,prefix,origin)
        if not directory.is_dir() or directory.resolve(strict=True)!=directory:
            raise ValueError('Unsafe source directory: '+prefix)
        link = target / prefix
        link.parent.mkdir(parents=True,exist_ok=True)
        if link.parent.resolve(strict=True)!=link.parent:
            raise ValueError('Unsafe shared directory destination')
        _join(directory,link)
        require_link(target,prefix,origin)
    for name in ordinary:
        destination = target / name
        destination.parent.mkdir(parents=True,exist_ok=True)
        if destination.parent.resolve(strict=True)!=destination.parent:
            raise ValueError('Unsafe snapshot file destination')
        if name in changes:
            with destination.open('xb') as f:
                f.write(changes[name])
            if resource_limits.file_digest(destination)!=files[name]['sha256']:
                raise ValueError('Changed XML snapshot file failed verification: '+name)
        else:
            origin = checked_source(source,name,old_files[name])
            if origin.stat().st_size != files[name]['bytes']:
                raise ValueError('Frozen XML file size changed: '+name)
            os.link(origin,destination)
    return branches,inherited
