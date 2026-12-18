"""Resolve and read a reported output without escaping the export directory."""
from pathlib import PurePosixPath, PureWindowsPath

from crs_tools.metadata import native_asset_owners
from crs_tools.runtime import resource_limits as limits


def export_path(directory, name):
    relative = PurePosixPath(name)
    if relative.is_absolute() or not relative.parts or relative.as_posix() != name:
        raise ValueError('Unsafe module export path: '+name)
    path = directory
    for part in relative.parts:
        if (native_asset_owners.asset_component(part) != part.rstrip(' .')
                or PureWindowsPath(part).is_reserved()):
            raise ValueError('Unsafe module export path: '+name)
        path /= part
        if path.is_symlink():
            raise ValueError('Unsafe module export path: '+name)
    if directory not in path.resolve().parents:
        raise ValueError('Unsafe module export path: '+name)
    return path


def output_bytes(output, name):
    file = export_path(output, name)
    if not file.is_file() or file.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Missing or oversized recovered output')
    return file.read_bytes()


def export_paths(base, *, exclude=()):
    """Git worktrees and the local CRS cache are not configuration files."""
    def walk(directory):
        for path in sorted(directory.iterdir()):
            if path.name in excluded or directory==base and path.name in root_excluded:continue
            if path.is_symlink() or base not in path.resolve().parents:raise ValueError('Export path escapes its directory')
            if path.is_dir():yield from walk(path)
            elif path.is_file():yield path
    excluded=set(exclude)
    root_excluded={'.git','.gitignore','.crs-cache'}
    return walk(base)


def write_selected(directory,files,names):
    for name in sorted(names):
        destination=directory/name
        destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(files[name])
