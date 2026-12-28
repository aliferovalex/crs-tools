"""Generated types and native bindings for complete Git exports."""
from crs_tools.compiler import export_xml
from crs_tools.exports import partial_baseline as partial
from crs_tools.exports import xml_inventory
from crs_tools.metadata import native_asset_owners
from crs_tools.repository.cf_versions import digest
from crs_tools.storage import workspace_index


def from_records(records):
    index = {}
    for oid, record in records.items():
        partial.register_types(index, oid, partial.type_ids(record['node']))
    return index


def declaration(path):
    return path.endswith('.xml') and path != 'ConfigDumpInfo.xml' and 'Ext' not in path.split('/')[:-1:2]


class Declarations:
    """Extract type aliases and compact routes while a declaration is in memory."""
    def __init__(self, objects):
        self.objects = objects
        self.definitions = {}
        self.types = {}
        self.routes = {}

    def collect(self, path, raw):
        if b'MetaDataObject' not in raw:
            return
        (kind, oid, title), node = export_xml.declaration(raw.decode('utf-8-sig'))
        if oid not in self.objects or oid in self.definitions:
            raise ValueError('Unexpected type owner: '+oid)
        self.types[oid] = partial.type_ids(node)
        self.definitions[oid] = dict(path=path, kind=kind, name=title)
        if self.objects[oid]['externals']:
            self.routes[oid] = native_asset_owners.routes({oid:dict(self.definitions[oid], node=node)})

    def finish(self, state, files, vendor):
        assets = files.keys() - {d['path'] for d in self.definitions.values()} - {'ConfigDumpInfo.xml'}
        selected = xml_inventory.companions(state, self.definitions, assets)
        bindings = dict(vendor)
        xml_inventory.bind_streams(state, selected, self.routes, bindings)
        return xml_inventory.complete(state, files, self.definitions, bindings)


def update(index, objects, changes, files, *, parsed=None):
    parsed = parsed or Declarations(objects)
    for path, raw in changes.items():
        if not declaration(path):
            continue
        if digest(raw) != files[path]['sha256']:
            raise ValueError('Changed type declaration checksum: '+path)
        parsed.collect(path, raw)
    return partial.replace_types(index, objects, parsed.types)


def advance(source, prior, state, changes, files):
    """Reuse unchanged bindings. Resolve new streams with their pinned owner XML."""
    objects = state['objects']
    parsed = Declarations(objects)
    types = update(prior['type_owners'], objects, changes, files, parsed=parsed)
    definitions = {oid:row['definition'] for oid,row in prior['objects'].items() if oid in objects}
    for oid, row in parsed.definitions.items():
        if oid in definitions and definitions[oid]['path'] != row['path']:
            raise ValueError('Changed complete declaration identity')
        definitions[oid] = row
    bindings = {}
    for key, entry in prior['entries'].items():
        oid = entry['owner_id']
        if key == oid:
            continue
        if oid not in objects or key not in objects[oid]['externals']:
            raise ValueError('Changed native stream owner: '+key)
        for path in entry['outputs']:
            if path in files:
                bindings[path] = key
    bind_new(source, state, files, definitions, parsed, bindings)
    return types, xml_inventory.complete(state, files, definitions, bindings)


def bind_new(source, state, files, definitions, parsed, bindings):
    """Resolve unbound companions using the declaration from this exact tree."""
    added = files.keys() - bindings.keys() - {d['path'] for d in definitions.values()} - {'ConfigDumpInfo.xml'}
    if added:
        selected = xml_inventory.companions(state, definitions, added)
        missing = {definitions[oid]['path'] for oid in selected if oid not in parsed.definitions}
        if missing:
            source.read_files({p:files[p] for p in missing}, parsed.collect)
        xml_inventory.bind_streams(state, selected, parsed.routes, bindings)


def _binding(manifest):
    link = manifest['git_xml']
    return dict(kind='complete-types', type_scope=partial.type_scope(manifest),
                environment=link['environment'], tree=link['tree'], index_sha256=link['index_sha256'],
                **{k:manifest[k] for k in ('repository_id','root_id','platform','repository_version',
                                           'cache_generation','cache_index_sha256')})


def save(folder, manifest, index, *, inventory=None):
    """The authenticated inline manifest pins the small SQLite reference, never a file copy."""
    data = dict(_binding(manifest), type_owners=index)
    if inventory is not None:
        data.update(inventory)
        manifest['inventory_schema'] = 1
    ref = workspace_index.write_coverage(folder, data, inline=True)
    manifest['type_index_ref'] = ref.decode()


def read(folder, manifest, *, keyed=()):
    if 'type_index_ref' not in manifest:
        if 'inventory_schema' in manifest:
            raise ValueError('Missing complete inventory reference')
        return None
    data = workspace_index.decode(folder/workspace_index.XML, manifest['type_index_ref'].encode(), keyed=keyed)
    sections = {'type_owners'}
    if 'inventory_schema' in manifest:
        if manifest['inventory_schema'] != 1:
            raise ValueError('Unsupported complete inventory schema')
        sections.update(('files','objects','entries'))
    if not sections <= data.keys() or {k:v for k,v in data.items() if k not in sections} != _binding(manifest):
        raise ValueError('Complete index differs from the frozen baseline')
    return data


def load(folder, manifest, *, keyed=True):
    data = read(folder, manifest, keyed=('objects','entries','files','type_owners') if keyed else ())
    return data['type_owners'] if data is not None else None
