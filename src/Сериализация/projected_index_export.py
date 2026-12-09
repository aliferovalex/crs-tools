"""Read additional index resources of owners requiring compiler projection."""

from collections import Counter
from pathlib import Path, PurePosixPath
from typing import NamedTuple, Optional
from xml.etree import ElementTree as ET

import compiled_graph
import configuration_export
import module_asset_export
import native_metadata
import native_object_profiles
import native_object_reader
import native_resource_references
import native_streams
import repository_cache
import resource_limits
import role_rights_members
import xml_compare
from export_snapshot import write_files


NAMESPACE = 'http://v8.1c.ru/8.3/xcf/extrnprops'
REGISTER_FIELDS = {-2: 'Period', -3: 'Recorder', -4: 'LineNumber', -5: 'Active'}
STANDARD_FIELDS = {
    'Catalog': {-2:'Code', -3:'Description', -4:'Parent', -5:'Owner', -6:'IsFolder',
                -7:'DeletionMark', -8:'Ref', -10:'Predefined', -13:'PredefinedDataName'},
    'Document': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'Posted'},
    'AccumulationRegister': REGISTER_FIELDS | {-9:'RecordType'},
    'InformationRegister': REGISTER_FIELDS,
    'AccountingRegister': REGISTER_FIELDS,
    'ChartOfAccounts': {-2:'Ref', -4:'DeletionMark', -5:'Predefined', -6:'Parent', -7:'Code',
                        -8:'Description', -10:'Type', -11:'OffBalance', -28:'PredefinedDataName'},
    'BusinessProcess': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'Completed', -9:'Started'},
    'Task': {-2:'Number', -3:'Date', -4:'DeletionMark', -5:'Ref', -7:'BusinessProcess', -8:'RoutePoint',
             -9:'Description', -10:'Executed'},
    'ExchangePlan': {-2:'Code', -3:'Description', -4:'DeletionMark', -6:'Ref', -9:'SentNo',
                     -10:'ReceivedNo', -13:'ThisNode', -14:'ExchangeDate'},
    'ChartOfCalculationTypes': {-2:'Code', -3:'Description', -6:'Ref'},
    'ChartOfCharacteristicTypes': {-2:'Ref', -4:'DeletionMark', -5:'Predefined',
                                   -8:'Code', -9:'Description', -14:'PredefinedDataName'},
    'CalculationRegister': {-2:'Recorder', -3:'LineNumber', -4:'CalculationType', -10:'Active',
                            -11:'ReversingEntry', -13:'RegistrationPeriod'},
    'DocumentJournal': {-2:'Number', -4:'DeletionMark', -7:'Posted', -100:'Date', -101:'Ref'},
    'Sequence': {-2:'Recorder', -3:'Period'},
}
ROUTES = {kind: next((suffix, rule) for suffix, rule in native_streams.routes(kind).items()
                    if rule['codec'] == 'AdditionalIndexes') for kind in STANDARD_FIELDS}
ATTRIBUTE_WRAPPERS = {
    'ChartOfAccounts': ('3',), 'ChartOfCharacteristicTypes': ('3',), 'ChartOfCalculationTypes': ('4',),
    'BusinessProcess': ('3',), 'Task': ('3',), 'ExchangePlan': ('4',),
}
LAYOUT_FIELDS = frozenset(('BusinessProcess', 'Task', 'ExchangePlan'))
CALCULATION_PLAN_ATTRIBUTES = dict(path=[4], collection_id='0dc22ad2-476a-4794-afae-cfa7ed251752')
# Designer 8.5.1.1529 native selectors for an ordinary tabular table.
TABULAR_LINE_NUMBER = {
    'Catalog':-10, 'Document':-10,
    'BusinessProcess':-10, 'Task':-10, 'ExchangePlan':-10, 'ChartOfCharacteristicTypes':-10,
    'ChartOfAccounts':-16, 'ChartOfCalculationTypes':-100,
}


class IndexTable(NamedTuple):
    identity: str
    label: str
    section: Optional[dict]
    fields: dict[str, str]
    standard: dict[int, str]


def members(owner, body, *, include_tabular=False):
    kind = owner['kind']
    if kind in native_object_reader.DOCUMENT_COLLECTION_CHILDREN:
        docs = native_metadata.Parser(body.decode('utf-8-sig')).documents()
        compiled_graph.common_identity(docs, owner['owner_id'], owner['name'])
        _, _, rows = native_object_reader.document_collection_rows(docs, owner['owner_id'], kind)
        field_kind = native_object_reader.DOCUMENT_COLLECTION_CHILDREN[kind]
        selected = {(field_kind, name):dict(id=oid, kind=field_kind, name=name) for oid, (name, _) in rows.items()}
        if len(selected) != len(rows):
            raise ValueError('Duplicate index field name in ' + owner['name'])
        return selected
    fields = {'Attribute':ATTRIBUTE_WRAPPERS[kind]} if kind in ATTRIBUTE_WRAPPERS else None
    collection = None
    if kind in LAYOUT_FIELDS:
        rule = native_object_profiles.layout(kind)['inline_collections']['Attribute']
        collection = dict(path=[rule['slot']], collection_id=rule['class_id'])
    elif kind == 'ChartOfCalculationTypes':
        collection = CALCULATION_PLAN_ATTRIBUTES
    return role_rights_members.read_members(
        body, owner, field_wrappers=fields, field_collections={'Attribute':collection} if collection else None,
        tabular_wrappers=('6','8') if include_tabular and kind in role_rights_members.TABULAR_OWNERS
        else ('8',) if include_tabular and kind in TABULAR_LINE_NUMBER else ())


def index_tables(owner, body, *, include_tabular):
    """Resolve selectors in the table identified by each index."""
    kind = owner['kind']
    label = kind + '.' + owner['name']
    root = IndexTable(owner['owner_id'], label, None, {}, STANDARD_FIELDS[kind])
    tables = {'':root}
    for chain, member in members(owner, body, include_tabular=include_tabular).items():
        if member['id'] == root.identity:
            raise ValueError('Additional index member reuses the owner identity: ' + root.label)
        if member['kind'] == 'TabularSection':
            name = member['name']
            tables[name] = IndexTable(member['id'], label+'.'+name, member, {},
                                      {TABULAR_LINE_NUMBER[kind]:'LineNumber'})
        else:
            table = tables[chain[1]] if len(chain) > 2 else root
            table.fields[member['id']] = member['name']
    return {table.identity:table for table in tables.values()}


def render(owner, body, raw, version):
    """Resolve UUID selectors from the original owner, preserving field order."""
    rows = native_resource_references.additional_index_rows(raw)
    include_tabular = any(row.table != owner['owner_id'] for row in rows)
    tables = index_tables(owner, body, include_tabular=include_tabular)
    root = ET.Element('AdditionalIndexes', {'xmlns': NAMESPACE, 'version': version})
    for row in rows:
        table = tables.get(row.table)
        if table is None:
            raise ValueError('AdditionalIndexes table differs from its owner: ' + row.table)
        index = ET.SubElement(root, 'AdditionalIndex', id=row.identity)
        ET.SubElement(index, 'Name').text = row.name
        ET.SubElement(index, 'Table').text = table.label
        for group, fields in (('IndexedFields', row.indexed_fields), ('AdditionalFields', row.additional_fields)):
            node = ET.SubElement(index, group)
            for identity in fields:
                name = table.standard.get(identity) if isinstance(identity, int) else table.fields.get(identity)
                if name is None:
                    raise ValueError('Unrepresented additional index field: ' + table.label)
                ET.SubElement(node, 'Field').text = name
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def routes_for_paths(definitions, paths):
    """Select canonical index files of represented owners requiring projection."""
    routes = {}
    for oid, definition in definitions.items():
        if definition is None or definition['kind'] not in ROUTES:
            continue
        kind = definition['kind']
        suffix, stream_route = ROUTES[kind]
        path = native_streams.export_path(definition, stream_route)
        if path in paths:
            routes[oid + suffix] = dict(owner_id=oid, kind=kind, name=definition['name'], path=path,
                                       definition=definition['path'])
    return routes


def workspace_routes(data, owners, paths):
    return routes_for_paths({oid: data['objects'][oid]['definition'] for oid in owners}, paths)


def changed_structure_routes(data, structure, changed_paths, frozen, read_source):
    """Select whole index files changed directly or by their resolved UUIDs."""
    import object_resources
    import partial_resource_files

    plan = structure['plan']
    files = structure['files']
    routes = workspace_routes(structure['data'], plan['object_ids'], files)
    changed = {key: route for key, route in routes.items() if route['path'] in changed_paths}
    changed.update((key, routes[key]) for key in routes.keys() & plan.get('resource_reference_retargets', {}).keys())
    retained = (routes.keys() & data['entries'].keys()) - changed.keys()
    if retained:
        targets = object_resources.xml_records(files)
        removed = set(plan['removed_ids'])
        owners = {routes[key]['owner_id'] for key in retained}
        owners.update(oid for oid, row in targets.items() if row['path'] in changed_paths)
        prior = partial_resource_files.frozen_declarations(data, frozen, (owners | removed) & data['objects'].keys())
        rebound = object_resources.retargeted(prior, targets, data['entries'], retained, read_source, removed)
        changed.update((key, routes[key]) for key in rebound)
    return changed


def compiler_files(data, owners, files):
    """Leave index encoding to the verified standalone index route."""
    excluded = {route['path'] for route in workspace_routes(data, owners, files).values()}
    return {path: raw for path, raw in files.items() if path not in excluded} if excluded else files


def verify_target(route, body, raw, target, *, label):
    path = route['path']
    xml_compare.file_document(path, target)
    version = ET.fromstring(target).get('version')
    if version not in ('2.20', '2.21', '2.22'):
        raise ValueError('Unsupported additional index XML version: ' + path)
    rendered = render(route, body, raw, version)
    if not xml_compare.file_equal(path, target, rendered):
        raise ValueError(label + ' index differs from the whole target file: ' + path)


def read_donor(source, root, platform, routes, files):
    """Verify whole input files and return only their original streams."""
    import ibcmd_backend
    import metadata_identifiers
    import native_collections

    owners = {route['owner_id'] for route in routes.values()}
    bodies = ibcmd_backend.read_records(source, {'root', 'versions', root} | owners | routes.keys())
    if str(ibcmd_backend.root_identity(bodies['root'])) != root:
        raise ValueError('resource_cf belongs to another configuration root')
    classes = {metadata_identifiers.class_id(route['kind']) for route in routes.values()}
    _, registrations, _ = native_collections.groups(bodies[root], root, 'Configuration', platform, classes)
    if any(route['owner_id'] not in registrations.get(metadata_identifiers.class_id(route['kind']), ())
           for route in routes.values()):
        raise ValueError('resource_cf did not register a selected index owner')
    versions = repository_cache.versions(bodies['versions'])
    if not routes.keys() <= versions.keys():
        raise ValueError('resource_cf omitted a selected index version')
    for key, route in routes.items():
        verify_target(route, bodies[route['owner_id']], bodies[key], files[route['path']], label='resource_cf')
    return {key: bodies[key] for key in routes}, {key: versions[key] for key in routes}


def supplement(source, directory, report, *, indexed=False, failed_only=False):
    from calculation_form_export import replace_index
    from ibcmd_backend import open_cf_records

    exported = report.get('export', {})
    storage = exported.get('storage', {})
    rows = storage.get('entries', ())
    declarations = {}
    candidates = {}
    folders = {configuration_export.folder(kind): kind for kind in ROUTES}
    for row in rows:
        key = row['logical_key']
        if row['logical_name'] != key or row['part_count'] != 1:
            continue
        outputs = row['outputs']
        if row['disposition'] == 'supported' and len(outputs) == 1:
            path = PurePosixPath(outputs[0])
            if len(path.parts) == 2 and path.parts[0] in folders and path.suffix == '.xml':
                declarations[key] = outputs[0]
        disposition = row['disposition']
        failed = (disposition == 'failed' and not outputs
                  and (row.get('message') or '').startswith('failed to extract additional indexes from source asset '))
        represented = (disposition == 'supported' and len(outputs) == 1 and outputs[0].endswith('/Ext/AdditionalIndexes.xml')
                       and row.get('message') != 'Recovered native additional indexes')
        if key.partition('.')[2] and (failed or not failed_only and (represented or disposition == 'opaque' and not outputs)):
            candidates[key] = row
    owners = {}
    for oid, name in declarations.items():
        kind = folders[PurePosixPath(name).parts[0]]
        suffix, route = ROUTES[kind]
        if oid + suffix in candidates:
            owners[oid] = (name, kind, suffix, route)
    if not owners:
        return report

    directory = Path(directory).resolve()
    if (report.get('schema_version') != 1 or storage.get('schema_version') != 1
            or report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Additional index export belongs to another CF or directory')
    claims = Counter(name.casefold() for row in rows for name in row['outputs'])
    edits = {}
    with open_cf_records(source, file_backed=True) as read:
        versions = repository_cache.versions(read('versions')[1])
        for oid, (name, kind, suffix, route) in sorted(owners.items()):
            key = oid + suffix
            if key not in versions or oid not in versions:
                continue
            if claims[name.casefold()] != 1:
                raise ValueError('Index owner declaration has competing native owners: ' + name)
            declaration = module_asset_export.export_path(directory, name)
            if declaration.stat().st_size > resource_limits.get('export_file_bytes'):
                raise ValueError('Oversized index owner declaration: ' + name)
            raw = declaration.read_bytes()
            text = raw.decode('utf-8-sig')
            xml_compare.document(text)
            root = ET.fromstring(text)
            q = configuration_export.Q
            if (root.tag != q + 'MetaDataObject' or len(root) != 1 or root[0].tag != q + kind
                    or root[0].get('uuid') != oid
                    or root[0].findtext(q + 'Properties/' + q + 'Name') != declaration.stem):
                raise ValueError('Index owner declaration differs from its native record: ' + name)
            if root.get('version') not in ('2.20', '2.21', '2.22'):
                continue
            owner = dict(kind=kind, owner_id=oid, name=declaration.stem, path=name)
            path = native_streams.export_path(owner, route)
            try:
                content = render(owner, read(oid)[1], read(key)[1], root.get('version'))
            except (ValueError, UnicodeError):
                continue
            if len(content) > resource_limits.get('export_file_bytes'):
                raise ValueError('Oversized additional index: ' + path)
            output = module_asset_export.export_path(directory, path)
            row = candidates[key]
            old = None
            if row['disposition'] == 'supported':
                if row['outputs'] != [path] or claims[path.casefold()] != 1 or not output.is_file():
                    raise ValueError('Original index export differs from its verified route: ' + path)
                if output.stat().st_size > resource_limits.get('export_file_bytes'):
                    raise ValueError('Oversized additional index: ' + path)
                old = output.read_bytes()
                if xml_compare.file_equal(path, old, content):
                    continue
            elif claims[path.casefold()] or output.exists():
                raise ValueError('Recovered index conflicts with the original export: ' + path)
            edits[path] = key, old, content
    if not edits:
        return report
    if indexed:
        index, contents = replace_index(directory, source, edits, versions=versions)
    write_files(directory, {name:new for name, (_, old, new) in edits.items() if old is None},
                exclusive=True, file_backed=True)
    write_files(directory, {name:new for name, (_, old, new) in edits.items() if old is not None}, file_backed=True)
    if indexed:
        with index.open('w', encoding='utf-8', newline='\n') as output:
            output.write(contents)
    failed = False
    for path, (key, old, _) in edits.items():
        row = candidates[key]
        if old is None:
            failed |= row['disposition'] == 'failed'
            storage[row['disposition']] -= 1
            storage['supported'] += 1
            exported['files_written'] += 1
        row.update(disposition='supported', outputs=[path], message='Recovered native additional indexes')
    if failed:
        errors = [error for error in report.get('errors', ()) if error['code'] != 'entry_export_failed']
        if storage['failed']:
            errors.append(dict(code='entry_export_failed',
                               message=f"{storage['failed']} CF storage entries could not be exported"))
        report.update(ok=not errors, errors=errors)
    return report
