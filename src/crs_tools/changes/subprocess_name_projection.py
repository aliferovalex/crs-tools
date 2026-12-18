"""Project readable subprocess links for verified stable-UUID renames."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_streams
from crs_tools.metadata import native_resource_references
from crs_tools.metadata.native_asset_owners import routes
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces


KIND = 'BusinessProcess'


def resource_codec(name):
    parts = str(name).replace('\\', '/').split('/')
    if len(parts) == 4 and parts[0] == 'BusinessProcesses' and parts[-2:] == ['Ext', 'Flowchart.xml']:
        return 'Flowchart'
    if len(parts) >= 4 and parts[-4] in ('CommonTemplates', 'Templates') and parts[-2:] == ['Ext', 'Template.xml']:
        return 'Template'
    return None


def points(raw):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root, _ = xml_namespaces.parse(text)
    result = {}
    for point, link in xml_metadata_references.subprocess_slots(root):
        identity = point.get('uuid')
        if not identity:
            continue
        if identity in result:
            raise ValueError('Duplicate graphical subprocess point UUID: ' + identity)
        result[identity] = link
    return root, result


def renamed_processes(source_records, target_records):
    target_names = {row['name'].casefold(): oid for oid, row in target_records.items() if row['kind'] == KIND}
    renames = {}
    for oid in source_records.keys() & target_records.keys():
        source, target = source_records[oid], target_records[oid]
        old, new = source['name'], target['name']
        if (source['kind'] == target['kind'] == KIND and old != new
                and target_names.get(old.casefold(), oid) == oid):
            renames[KIND + '.' + old] = (oid, KIND + '.' + new)
    return renames


def project_file(renames, old_raw, new_raw, codec, read):
    old_root, old_points = points(old_raw)
    candidates = {point: renames[value] for point, node in old_points.items()
                  if (value := (node.text or '').strip()) in renames}
    if not candidates:
        return old_raw, new_raw
    native = read()
    try:
        links = (native_resource_references.flowchart(native) if codec == 'Flowchart'
                 else native_resource_references.graphical_template_links(native)[0])
    except (ValueError, IndexError, UnicodeError):
        return old_raw, new_raw
    eligible = {point: new for point, (oid, new) in candidates.items() if oid in links}
    if not eligible:
        return old_raw, new_raw
    new_root, new_points = points(new_raw)
    edits = {new_points[point]: new for point, new in eligible.items() if point in new_points
             and (new_points[point].text or '').strip() == old_points[point].text.strip()}
    # Compare with the original readable names projected too. Reverse export
    # proves that retaining any byte-identical native references was valid.
    original = {old_points[point]: new for point, new in eligible.items()}
    return (xml_metadata_references.replace_values(old_raw, old_root, original),
            xml_metadata_references.replace_values(new_raw, new_root, edits))


def project(before, bindings, source_records, target_records, baseline_files, target_files):
    renames = renamed_processes(source_records, target_records)
    if not renames:
        return {}, {}

    originals = routes(source_records, codecs={'Flowchart', 'Template'})
    comparison = {}
    updates = {}
    for key, route in routes(target_records, codecs={'Flowchart', 'Template'}).items():
        old_route = originals.get(key)
        if not old_route or route['codec'] != old_route['codec'] or route['owner_id'] != old_route['owner_id']:
            continue
        flowchart = route['codec'] == 'Flowchart'
        if not flowchart and {old_route.get('template_type'), route.get('template_type')} != {'GraphicalSchema'}:
            continue
        old_path, path = old_route['path'], route['path']
        if path not in target_files or bindings.get(old_path) != key or key not in before:
            continue
        old_raw, new_raw = baseline_files[old_path], target_files[path]
        original, effective = project_file(renames, old_raw, new_raw, route['codec'], lambda: before[key])
        if original != old_raw:
            comparison[old_path] = original
        if effective != new_raw:
            updates[path] = effective
    return comparison, updates


def process_declarations(data):
    return {oid: definition for oid, row in data['objects'].items()
            if (definition := row['definition']) is not None and definition['kind'] == KIND}


def project_covered(data, target, frozen, originals, read):
    """Use only the bound existing graphical records in a scoped submission."""
    candidates = {name: codec for name in originals if (codec := resource_codec(name))}
    if not candidates:
        return {}
    renames = renamed_processes(process_declarations(data), process_declarations(target))
    if not renames:
        return {}

    labels = metadata_identifiers.class_labels()
    updates = {}
    for key, entry in data['entries'].items():
        existing = target['entries'].get(key, {})
        paths = candidates.keys() & set(existing.get('outputs', ()))
        if not paths:
            continue
        owner, _, suffix = key.partition('.')
        row = data['objects'].get(owner)
        if row is None or entry['owner_id'] != owner or existing['owner_id'] != owner:
            continue
        kind = labels.get(row['class_id'])
        if kind is None:
            continue
        codec = native_streams.routes(kind).get('.'+suffix, {}).get('codec')
        if codec not in ('Flowchart', 'Template'):
            continue
        old_paths = [name for name in entry['outputs'] if resource_codec(name) == codec]
        if len(old_paths) != 1 or len(paths) != 1:
            continue
        old_path, = old_paths
        path, = paths
        if candidates[path] != codec:
            continue
        file = data['files'][old_path]
        if file['owner_ids'] != [owner]:
            raise ValueError('Unverified graphical resource ownership: ' + path)
        old_raw = frozen_bytes(frozen, old_path, file)
        new_raw = originals[path]
        _, effective = project_file(renames, old_raw, new_raw, codec, lambda: read(key))
        if effective != new_raw:
            updates[path] = effective
    return updates
