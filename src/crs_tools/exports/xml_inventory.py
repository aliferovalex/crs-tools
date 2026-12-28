"""Shared file identities and object -> native record -> output links for CF snapshots."""
import re
from crs_tools.exports.export_coverage import covered_object
from crs_tools.exports import configuration_inventory
from crs_tools.metadata import native_asset_owners as assets
from crs_tools.repository import cf_versions


class BindingMismatch(ValueError):
    """Keep arbitrary file names out of exception text and durable telemetry."""
    fields = ('unbound_files', 'missing_files')

    @staticmethod
    def safe(path):
        return (isinstance(path, str) and len(path) <= 180 and
                re.fullmatch(r'(?:[\w-]+/)*[\w-]+\.(?:xml|bsl|bin|png|jpg|gif|svg|html|mxl)', path, re.I))

    def __init__(self, actual, expected):
        super().__init__('Incomplete native file bindings')
        self.details = {field: dict(count=len(paths), paths=sorted(p for p in paths if self.safe(p))[:3])
                        for field, paths in zip(self.fields, (actual - expected, expected - actual))}

    @classmethod
    def valid(cls, item):
        return (isinstance(item, dict) and item.keys() == {'count', 'paths'}
                and type(item['count']) is int and isinstance(item['paths'], list)
                and len(item['paths']) <= min(3, item['count']) and all(map(cls.safe, item['paths'])))


def identities(files):
    return {path:dict(bytes=row['bytes'], sha256=row['sha256']) for path,row in files.items()}


def owners(objects):
    result = {oid:oid for oid in objects}
    for oid, row in objects.items():
        for key in row['externals']:
            if key in result:
                raise ValueError('Ambiguous native stream owner: '+key)
            result[key] = oid
    return result


def build(objects, entries, definitions, files):
    """Preserve many-to-one partial outputs and records without a file."""
    claims = {path:set() for path in files}
    for entry in entries.values():
        for path in entry['outputs']:
            if path not in files:
                raise ValueError('Reported partial output is missing: '+path)
            if entry['owner_id']:
                claims[path].add(entry['owner_id'])
    for name,row in files.items():
        row['owner_ids'] = sorted(claims[name])
    records = {oid:covered_object(oid, record, entries, definitions.get(oid))
               for oid,record in objects.items()}
    return dict(objects=records, entries=entries, files=files)


def complete(state, files, definitions, bindings):
    """Only proven native claims may introduce links. Dump info is administrative."""
    objects = state['objects']
    keys = owners(objects)
    versions = cf_versions.record_versions(objects)
    outputs = {key:[] for key in keys}
    if definitions.keys() != objects.keys():
        raise ValueError('Complete declarations differ from native objects')
    claimed = set()
    for oid, definition in definitions.items():
        path = definition['path']
        if path in claimed or path in bindings:
            raise ValueError('Ambiguous complete XML declaration: '+path)
        claimed.add(path)
        outputs[oid].append(path)
    for path,key in sorted(bindings.items()):
        if key not in outputs or key in objects:
            raise ValueError('Unknown native stream: '+key)
        outputs[key].append(path)
    expected = claimed | bindings.keys()
    actual = files.keys() - {'ConfigDumpInfo.xml'}
    if expected != actual:
        raise BindingMismatch(actual, expected)
    entries = {key:dict(owner_id=owner, version=versions[key], outputs=outputs[key],
                        status='supported' if outputs[key] else 'opaque', reason='')
               for key,owner in keys.items()}
    return build(objects, entries, definitions, files)


def companions(state, definitions, paths):
    records = {oid:dict(path=d['path'], files=[]) for oid,d in definitions.items()}
    configuration_inventory.bind_companions(records, paths, root=records[state['root_id']])
    return {oid:r['files'] for oid,r in records.items() if r['files']}


def bind_streams(state, selected, routes, bindings):
    """Use the declared owner, including root feature and inline UUIDs."""
    for oid, paths in selected.items():
        streams = state['objects'][oid]['externals']
        for path in paths:
            candidates = {key for key,route in routes.get(oid, {}).items() if key in streams
                          and (assets.matches(route, path) or
                               route['codec']=='ManagedForm' and path==assets.module_binary_path(route['path']))}
            if path in bindings:
                candidates.add(bindings[path])
            if len(candidates) != 1 or not candidates <= streams.keys():
                raise ValueError('Unverified stream ownership: '+path)
            bindings[path], = candidates
