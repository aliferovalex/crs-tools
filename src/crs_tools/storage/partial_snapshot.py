"""Indexed, immutable XML trees. Never follow an unrecorded directory link."""
import os
from contextlib import contextmanager
from contextvars import ContextVar

from crs_tools.runtime import resource_limits
from crs_tools.storage.frozen_inputs import branch_source, checked_source, frozen_file, relative, require_link, snapshot_id


_preparation = ContextVar('partial_preparation_coverage', default=None)


@contextmanager
def preparation_coverage():
    """Share one fully checked, read-only coverage map between preparation stages."""
    token = _preparation.set({})
    try:
        yield
    finally:
        _preparation.reset(token)


def preparation_index(data, build):
    """Share a derived dictionary only for the exact verified, read-only coverage."""
    saved = _preparation.get()
    if not saved or saved['data'] is not data:
        return build(data)
    indexes = saved.setdefault('indexes', {})
    if build not in indexes:
        indexes[build] = build(data)
    # Keep the caller's dictionary independent. Values are immutable tuples.
    return indexes[build].copy()


def current_preparation():
    return _preparation.get()


# A small export fits in one verification batch. Keep its exhaustive check.
SCAN_BATCH = 512


class SharedFile(dict):
    """Runtime proof attached by the coverage reader, never taken from file fields."""
    __slots__ = ('branch',)


def parents(name):
    while '/' in name:
        name = name.rsplit('/',1)[0]
        yield name


def _branch(name, links):
    for prefix in parents(name):
        if prefix in links:
            return prefix,links[prefix]
    return None


def bind(files, links):
    """Validate the prefix map without I/O. Reads verify the physical targets."""
    if not isinstance(links,dict):
        raise ValueError('Invalid shared directory map')
    pending = set(links)
    for prefix, origin in links.items():
        relative(prefix)
        if not snapshot_id(origin) or prefix in files or _branch(prefix,links):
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


def _join(source,destination):
    if os.name=='nt':
        import _winapi
        _winapi.CreateJunction(str(source),str(destination))
    else:
        os.symlink(source,destination,target_is_directory=True)


def freeze(source,target,old_files,changes,files,previous,*,physical=()):
    """Expand only paths to changed entries and already split branches."""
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
        directory = branch_source(target,prefix,origin)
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
