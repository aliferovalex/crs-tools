"""Update readable metadata type names while retaining proven TypeIds."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from collections import defaultdict

from crs_tools.metadata import compiled_graph
from crs_tools.changes import form_attribute_types
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.changes import metadata_targets
from crs_tools.changes import metadata_type_references
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_references
from crs_tools.metadata import native_asset_owners
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_type_text


def native_binding(record, alias, platform, raw):
    kind, owner, category, *section = metadata_type_references.reference_definition(alias)
    if (kind != metadata_structure.profile(record['kind'])['runtime_name']
            or owner.rsplit('.', 1)[-1] != record['name']):
        return None
    oid = record['id']
    identity = metadata_targets.Target(oid, metadata_identifiers.class_id(kind), record['parent_id'], native.ZERO, record['name'])
    entry = native_references.Entry(identity, raw, frozenset(compiled_graph.features(record)))
    return native_references.reference_type_id(entry, kind, platform, category, *section)


def renamed_aliases(pairs, occupied, platform, read):
    result = {}
    for previous, final in pairs:
        aliases = form_attribute_types.renamed_type_aliases(previous, final)
        if not aliases:
            continue
        identifiers = compiled_graph.generated_type_aliases(previous)
        raw = read(previous['id'])
        for former, current in aliases.items():
            old, new = 'cfg:'+former, 'cfg:'+current
            if old in occupied:
                continue
            identity = identifiers[old]
            try:
                proven = native_binding(previous, old, platform, raw)
            except (ValueError, KeyError, IndexError, UnicodeError):
                continue
            if proven == identity:
                result[old] = (current, identity)
    return result


def declarations(raw):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root, scopes = xml_namespaces.parse(text)
    slots = defaultdict(list)
    q = form_attribute_types.Q

    def visit(owner, location):
        indexes = defaultdict(int)
        for node in owner:
            if node.tag in (xml_type_text.Q+'Type', xml_type_text.Q+'TypeSet'):
                if alias := metadata_type_references.declared_type(node, scopes):
                    slots[(location, node.tag, alias)].append(node)
            else:
                identity = node.get('uuid') or node.get('id')
                if node.tag == q+'AdditionalColumns':
                    identity = node.get('table')
                if node.tag == q+'Parameter':
                    identity = node.get('name')
                if identity is None:
                    identity = indexes[node.tag]
                    indexes[node.tag] += 1
                visit(node, (*location, (node.tag, identity)))

    visit(root, ())
    return root, slots


def value(node, name):
    prefix, separator, _ = node.text.strip().rpartition(':')
    return prefix+separator+name


def form_type_bindings(root, body):
    from crs_tools.metadata.forms import native_form_reader

    q = form_attribute_types.Q
    attributes = {node.get('id'): node for node in root.findall(f'{q}Attributes/{q}Attribute')}
    verified = {}

    def bind(node, pattern):
        field = node.find(q+'Type')
        if field is not None:
            ids = metadata_type_references.type_ids(pattern)
            verified.update((child, ids) for child in field)

    form = native_form_reader.bundle(body)
    entries = native_form_reader.attribute_entries(form)
    for entry in entries:
        identifier = entry[1]
        if not isinstance(identifier, list) or len(identifier) != 1 or not isinstance(identifier[0], native.Atom):
            continue
        attribute = attributes.get(native.val(identifier[0]))
        if attribute is None or attribute.get('name') != native.val(entry[3]):
            continue
        bind(attribute, entry[5])
        columns = attribute.find(q+'Columns')
        if columns is not None:
            bind_columns(columns, attribute, form, entry, len(entries), bind)

    try:
        rows = native_form_reader.parameter_entries(form)
    except ValueError:
        return verified
    parameters = defaultdict(list)
    for row in rows:
        if len(row) == 4 and isinstance(row[0], native.Atom) and native.val(row[0]) == '0' and isinstance(row[1], native.Atom):
            parameters[native.val(row[1])].append(row[2])
    for parameter in root.findall(f'{q}Parameters/{q}Parameter'):
        matches = parameters.get(parameter.get('name'), ())
        if len(matches) == 1:
            bind(parameter, matches[0])
    return verified


def bind_columns(columns, attribute, form, entry, attribute_count, bind):
    from crs_tools.metadata.forms import native_form_reader

    q = form_attribute_types.Q
    native_columns = defaultdict(list)
    try:
        for additional, row in native_form_reader.column_entries(form, entry, attribute_count):
            if (len(row) == 10 and all(isinstance(row[index], native.Atom) for index in (0, 1, 3))
                    and native.val(row[0]) == '5'):
                native_columns[(additional, native.val(row[1]), native.val(row[3]))].append(row[5])
    except ValueError:
        return
    xml_columns = defaultdict(list)
    for column in columns.findall(q+'Column'):
        xml_columns[(False, column.get('id'), column.get('name'))].append(column)
    for group in columns.findall(q+'AdditionalColumns'):
        if group.get('table', '').startswith(attribute.get('name')+'.'):
            for column in group.findall(q+'Column'):
                xml_columns[(True, column.get('id'), column.get('name'))].append(column)
    for identity, nodes in xml_columns.items():
        matches = native_columns.get(identity, ())
        if len(nodes) == len(matches) == 1:
            bind(nodes[0], matches[0])


def project_file(aliases, old_raw, new_raw, read, *, managed_form=False):
    old_root, old_slots = declarations(old_raw)
    identities = {aliases[key[2]][1] for key in old_slots if key[2] in aliases}
    if not identities:
        return old_raw, new_raw
    body = read()
    if not any(identity.encode() in body for identity in identities):
        return old_raw, new_raw
    if managed_form:
        try:
            form_types = form_type_bindings(old_root, body)
        except ValueError:
            return old_raw, new_raw
    else:
        native_types = metadata_type_references.type_ids(native.Parser(body.decode('utf-8-sig')).documents())
    new_root, new_slots = declarations(new_raw)
    comparison, projected = {}, {}
    for key, nodes in old_slots.items():
        location, tag, alias = key
        binding = aliases.get(alias)
        if binding is None:
            continue
        if managed_form:
            if not all(binding[1] in form_types.get(node, ()) for node in nodes):
                continue
        elif binding[1] not in native_types:
            continue
        name, _ = binding
        existing = new_slots.get((location, tag, 'cfg:'+name), ())
        prior = new_slots.get(key, ())
        if existing and prior:
            continue
        comparison.update((node, value(node, name)) for node in nodes)
        projected.update((node, value(node, name)) for node in prior)
    return (xml_metadata_references.replace_values(old_raw, old_root, comparison),
            xml_metadata_references.replace_values(new_raw, new_root, projected))


def changed_owners(source, target, operations):
    return {row['object_id'] for row in operations
            if row['object_id'] in source and row['object_id'] in target
            and target[row['object_id']]['path'] in row.get('changed_files', ())}


def project(before, bindings, source_records, target_records, baseline_files, target_files, operations, platform):
    owners = changed_owners(source_records, target_records, operations)
    pairs = [(source_records[oid], target_records[oid]) for oid in owners
             if form_attribute_types.renamed_type_aliases(source_records[oid], target_records[oid])]
    if not pairs:
        return {}, {}
    occupied = {alias for row in target_records.values() for alias in compiled_graph.generated_type_aliases(row)}
    aliases = renamed_aliases(pairs, occupied, platform, before.__getitem__)
    if not aliases:
        return {}, {}
    old_names = {alias.removeprefix('cfg:') for alias in aliases}
    old_names_utf8 = tuple(name.encode('utf-8') for name in old_names)
    tags = {xml_type_text.Q+'Type', xml_type_text.Q+'TypeSet'}
    comparison, updates = {}, {}

    def project_path(key, old_path, path, *, managed_form=False):
        old_raw = baseline_files[old_path]
        if managed_form and not any(name in old_raw for name in old_names_utf8):
            return
        new_raw = target_files[path]
        old_xml, new_xml = project_file(aliases, old_raw, new_raw, lambda: before[key], managed_form=managed_form)
        if old_xml != old_raw:
            comparison[old_path] = old_xml
        if new_xml != new_raw:
            updates[path] = new_xml

    for oid in source_records.keys() & target_records.keys():
        old_path, path = source_records[oid]['path'], target_records[oid]['path']
        if path not in target_files or oid not in before:
            continue
        if not any((node.text or '').strip().rpartition(':')[2] in old_names
                   for node in source_records[oid]['node'].iter() if node.tag in tags):
            continue
        project_path(oid, old_path, path)
    if not bindings:
        return comparison, updates
    source_forms = native_asset_owners.routes(source_records, codecs={'ManagedForm'})
    for key, route in native_asset_owners.routes(target_records, codecs={'ManagedForm'}).items():
        old_route = source_forms.get(key)
        if old_route is None or old_route['owner_id'] != route['owner_id']:
            continue
        old_path, path = old_route['path'], route['path']
        if bindings.get(old_path) == key and path in target_files and key in before:
            project_path(key, old_path, path, managed_form=True)
    return comparison, updates


def project_covered(data, target, frozen, expected, originals, read, platform, *, incoming=False):
    from crs_tools.compiler.export_xml import metadata_xml
    from crs_tools.repository.cf_versions import digest
    previous, final, pairs = {}, {}, []
    occupied_paths = {row['definition']['path']: oid for oid, row in target['objects'].items() if row['definition']}
    for oid in data['objects'].keys() & target['objects'].keys():
        source, selected = data['objects'][oid], target['objects'][oid]
        old, new = source['definition'], selected['definition']
        if old is None or new is None or old['kind'] != new['kind']:
            continue
        old_path, path = old['path'], new['path']
        # An incoming rename has no submitted copy of an unchanged consumer.
        # Its old declaration is an input to projection, never a type provider.
        if incoming and path in originals and path == old_path and path not in expected:
            previous[path] = (oid, frozen_bytes(frozen, old_path, data['files'][old_path]))
            continue
        if path not in expected or data['entries'].get(oid, {}).get('outputs') != [old_path]:
            continue
        file = data['files'].get(old_path)
        if file is None or file['owner_ids'] != [oid]:
            continue
        raw = expected[path]
        if old_path == path and file['sha256'] == digest(raw):
            continue
        old_raw = frozen_bytes(frozen, old_path, file)
        before = dict(old, id=oid, parent_id=source['parent_id'], node=metadata_xml(old_raw, oid))
        after = dict(new, id=oid, parent_id=selected['parent_id'], node=metadata_xml(raw, oid))
        previous[path] = (oid, old_raw)
        final[path] = after
        if occupied_paths.get(old_path, oid) == oid:
            pairs.append((before, after))
    if not pairs:
        return {}
    occupied = {alias for row in final.values() for alias in compiled_graph.generated_type_aliases(row)}
    aliases = renamed_aliases(pairs, occupied, platform, read)
    if not aliases:
        return {}
    updates = {}
    for path in previous.keys() & originals.keys():
        oid, old_raw = previous[path]
        new_raw = originals[path]
        _, effective = project_file(aliases, old_raw, new_raw, lambda: read(oid))
        if effective != new_raw:
            updates[path] = effective
    if any(name.endswith('/Ext/Form.xml') for name in originals):
        from crs_tools.changes import native_owner_paths

        old_forms = native_owner_paths.form_layouts(data)
        for key,(owner,path) in native_owner_paths.form_layouts(target).items():
            if key not in old_forms or path not in originals:
                continue
            old_owner, old_path = old_forms[key]
            row = data['files'].get(old_path)
            if owner != old_owner or row is None or row['owner_ids'] != [owner]:
                continue
            old_raw = frozen_bytes(frozen, old_path, row)
            new_raw = originals[path]
            _, effective = project_file(aliases, old_raw, new_raw, lambda: read(key), managed_form=True)
            if effective != new_raw:
                updates[path] = effective
    return updates
