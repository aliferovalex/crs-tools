"""Prove the ownership, versions and file inventory of restored objects."""
import hashlib


class HistoricalRestoreError(ValueError):
    """The selected historical files cannot safely restore this object."""


def historical_entry(oid, row, files):
    return dict(object_id=oid, object_version=row['version'],
                files={name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(files.items())})


def restore_entry(boundary, row, current, files, original, target_path, original_path, retained):
    oid = row['id']
    def relative_files(bundle, declaration):
        if declaration=='Configuration.xml':
            paths = {name:name for name in bundle if name==declaration or name.startswith('Ext/')}
        else:
            prefix = declaration.removesuffix('.xml')
            paths = {name[len(prefix):]: name for name in bundle
                     if name == declaration or name.startswith(prefix+'/')}
        if len(paths) != len(bundle):
            raise HistoricalRestoreError('Historical restore found a file outside the selected owner: '+oid)
        return paths

    before = relative_files(original, original_path)
    after = relative_files(files, target_path)
    entry = historical_entry(oid, row, files)
    if retained:
        if original_path != target_path:
            raise HistoricalRestoreError('An unexportable historical stream requires an unchanged owner path: '+oid)
        entry['retained_streams'] = retained
    if before.keys() != after.keys():
        entry['file_inventory'] = dict(
            added=sorted(after[key] for key in after.keys()-before.keys()),
            removed=sorted(before[key] for key in before.keys()-after.keys()))
    removed = entry.get('file_inventory', {}).get('removed')
    if removed:
        removals = absent_resources(boundary, row, current, files, original, removed)
        if removals:
            entry['resource_removals'] = removals
    return entry


def absent_resources(boundary, historical, current, files, original, removed):
    from crs_tools.changes import object_resources
    from crs_tools.exports import object_xml_changes

    before = boundary.external_versions(current)
    absent = before.keys()-boundary.external_versions(historical).keys()
    if not absent:
        return {}
    oid = current['id']

    def routes(bundle):
        path, node = object_xml_changes.metadata_declaration(bundle, oid)
        return object_resources.routes({oid: dict(id=oid, kind=node.tag.split('}')[-1], path=path, node=node)})

    source, target = routes(original), routes(files)
    removals = {}
    removed = set(removed)
    for key in sorted(absent & source.keys() & target.keys()):
        previous, wanted = source[key], target[key]
        if (previous != dict(wanted, path=previous['path'])
                or not object_resources.clears_as_removal(previous)):
            continue
        paths = sorted(path for path in original if object_resources.matches(previous, path))
        if (previous['path'] in paths and set(paths) <= removed
                and not any(object_resources.matches(wanted, path) for path in files)):
            removals[key] = dict(owner_id=oid, version=before[key], files=paths)
    return removals
