"""Use verified metadata names in existing role object and field selectors."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from functools import lru_cache

from crs_tools.metadata import compiled_graph
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_commands
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.metadata.native_asset_owners import routes
from crs_tools.changes import role_rights_members as members
from crs_tools.changes import role_rights_native
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references as references
from crs_tools.formats import xml_namespaces

Q = '{' + references.ROLES + '}'


def inline_owners():
    return members.OWNER_KINDS | {'WebService'} | native_commands.owner_profiles().keys()


def stored_paths(records):
    @lru_cache(maxsize=None)
    def path(oid):
        record = records.get(oid)
        if record is None:
            return None
        if record['kind'] == 'Configuration':
            return ''
        prefix = path(record['parent_id'])
        if prefix is None:
            return None
        name = record['kind'] + '.' + record['name']
        return prefix + '.' + name if prefix else name

    return {oid: name for oid in records if (name := path(oid))}


def inline_paths(record, prefix):
    for chain, oid in compiled_graph.named_features(record).items():
        suffix = tuple(part for tag, name in chain for part in (tag.removeprefix(MD), name))
        path = '.'.join((prefix, *suffix))
        operation = record['kind'] == 'WebService' and len(chain) == 1 and chain[0][0] == MD+'Operation'
        command = record['kind'] in native_commands.owner_profiles() and len(chain) == 1 and chain[0][0] == MD+'Command'
        if operation or command or members.owner_path(path):
            yield oid, path, suffix


class Names:
    def __init__(self, source, target, changed_declarations, read, platform):
        old_paths = stored_paths(source)
        new_paths = stored_paths(target)
        self.old = {name: (oid, oid, ()) for oid, name in old_paths.items()}
        name_owners = {name: oid for oid, name in new_paths.items()}
        current = dict(new_paths)
        inline = inline_owners()
        for owner in changed_declarations & old_paths.keys() & new_paths.keys():
            previous, final = source[owner], target[owner]
            if previous['kind'] not in inline:
                continue
            self.old.update({name: (oid, owner, suffix) for oid, name, suffix in inline_paths(previous, old_paths[owner])})
            for oid, name, _ in inline_paths(final, new_paths[owner]):
                name_owners[name] = oid
                current[oid] = name
        self.occupied = {name.casefold(): oid for name, oid in name_owners.items()}
        self.renamed = {name: current[oid] for name, (oid, _, _) in self.old.items()
                        if oid in current and name != current[oid] and self.occupied.get(name.casefold(), oid) == oid}
        self.renamed_ids = {self.old[name][0] for name in self.renamed}

        @lru_cache(maxsize=None)
        def native_members(owner, category):
            record = source[owner]
            raw = read(owner)
            kind = record['kind']
            if category == 'Operation':
                documents = native.Parser(raw.decode('utf-8-sig')).documents()
                operations = native_object_reader.webservice_operations(documents, owner, record['name'], platform)
                return {('Operation', name): oid for name, oid in operations.items()}
            if category == 'Command':
                documents = native.Parser(raw.decode('utf-8-sig')).documents()
                commands = native_commands.owner_names(documents, owner, record['name'], kind, platform)
                return {('Command', name): oid for oid, name in commands.items()}
            fields = members.read_members(raw, dict(record, owner_id=owner))
            return {path: member['id'] for path, member in fields.items()}

        self.native_members = native_members

    def change(self, name, native_ids):
        selected = self.renamed.get(name)
        if selected is None:
            return None
        oid, owner, suffix = self.old[name]
        if oid not in native_ids:
            return None
        if suffix:
            try:
                category = suffix[0] if suffix[0] in ('Command', 'Operation') else None
                confirmed = self.native_members(owner, category).get(suffix)
            except (ValueError, IndexError, UnicodeError):
                return None
            if confirmed != oid:
                return None
        return selected

    def object_name(self, name, native_ids):
        parts = name.split('.')
        if len(parts) == 4 and parts[2] in ('StandardAttribute', 'StandardTabularSection'):
            parent = self.change('.'.join(parts[:2]), native_ids)
            return '.'.join((parent, *parts[2:])) if parent else None
        return self.change(name, native_ids)

    def field_name(self, owner, final_owner, field, native_ids):
        kinds = members.restriction_fields(owner)
        changes = {name for kind in kinds if (name := self.change(owner + '.' + kind + '.' + field, native_ids))}
        if len(changes) != 1:
            return None
        prefix, category, new = changes.pop().rsplit('.', 2)
        shadowed = new.casefold() != field.casefold() and any(
            (final_owner + '.' + kind + '.' + field).casefold() in self.occupied for kind in kinds)
        if prefix == final_owner and category in kinds and not shadowed:
            return new
        return None


def node_text(node):
    return (node.text or '').strip()


def objects(raw, path):
    xml_compare.file_document(path, raw)
    root, _ = xml_namespaces.parse(raw.decode('utf-8-sig'))
    rows = {}
    if root.tag != Q + 'Rights':
        return root, rows
    for row in root.findall(Q + 'object'):
        name = row.find(Q + 'name')
        if name is None or not node_text(name) or node_text(name) in rows:
            return root, {}
        rows[node_text(name)] = (row, name)
    return root, rows


def fields(row):
    """Index typed fields by the right that owns their restriction."""
    result = {}
    for right in row.findall(Q + 'right'):
        name = right.findtext(Q + 'name')
        for condition in right.findall(Q + 'restrictionByCondition'):
            for field in condition.findall(Q + 'field'):
                result.setdefault((name, node_text(field)), []).append((condition, field))
    return result


def compare_selectors(names, native_ids, old_objects, new_objects):
    original, edited = {}, {}
    for scope, (old_row, old_node) in old_objects.items():
        new_scope = names.object_name(scope, native_ids) or scope
        if new_scope != scope and {scope, new_scope} <= new_objects.keys():
            continue
        target = new_objects.get(scope) or new_objects.get(new_scope)
        if target is None:
            continue
        new_row, new_node = target
        if new_scope != scope:
            original[old_node] = new_scope
            if node_text(new_node) == scope:
                edited[new_node] = new_scope
        new_fields = fields(new_row)
        for (right, old_field), candidates in fields(old_row).items():
            new_field = names.field_name(scope, new_scope, old_field, native_ids)
            if not new_field or new_field == old_field:
                continue
            explicit = {condition for condition, _ in new_fields.get((right, new_field), ())}
            original.update((node, new_field) for _, node in candidates)
            edited.update((node, new_field) for condition, node in new_fields.get((right, old_field), ())
                          if condition not in explicit)
    return original, edited


def renamed_native_links(names, native):
    try:
        native_ids = role_rights_native.file_references(native)
    except (ValueError, IndexError, UnicodeError):
        return None
    return native_ids if not names.renamed_ids.isdisjoint(native_ids) else None


def project_file(names, native_ids, old_raw, new_raw, old_path, path):
    old_root, old_objects = objects(old_raw, old_path)
    new_root, new_objects = objects(new_raw, path)
    old_edits, new_edits = compare_selectors(names, native_ids, old_objects, new_objects)
    return (references.replace_values(old_raw, old_root, old_edits),
            references.replace_values(new_raw, new_root, new_edits))


def complete_names(source_records, target_records, operations, read, platform):
    changed_declarations = {row['object_id'] for row in operations
                            if row['object_id'] in source_records and row['object_id'] in target_records
                            and target_records[row['object_id']]['path'] in row.get('changed_files', ())}
    return Names(source_records, target_records, changed_declarations, read, platform) if changed_declarations else None


def project(names, before, bindings, source_records, target_records, baseline_files, target_files):
    old_routes = routes(source_records, codecs={'Rights'})
    comparison, updates = {}, {}
    for key, route in routes(target_records, codecs={'Rights'}).items():
        prior = old_routes.get(key)
        if prior is None or prior['owner_id'] != route['owner_id'] or key not in before:
            continue
        old_path, path = prior['path'], route['path']
        if bindings.get(old_path) != key or path not in target_files:
            continue
        native_ids = renamed_native_links(names, before[key])
        if native_ids is None:
            continue
        old_raw, new_raw = baseline_files[old_path], target_files[path]
        projected_old, projected_new = project_file(names, native_ids, old_raw, new_raw, old_path, path)
        if projected_old != old_raw:
            comparison[old_path] = projected_old
        if projected_new != new_raw:
            updates[path] = projected_new
    return comparison, updates


def partial_records(data):
    rows = {oid: dict(row['definition'], id=oid, parent_id=row['parent_id'])
            for oid, row in data['objects'].items() if row['definition'] is not None}
    rows.setdefault(data['root_id'], dict(kind='Configuration'))
    return rows


def covered_names(data, target, frozen, expected, read, platform):
    from crs_tools.compiler.export_xml import metadata_xml
    from crs_tools.repository.cf_versions import digest
    old, new = partial_records(data), partial_records(target)
    changed = set()
    inline = inline_owners()
    for oid in old.keys() & new.keys():
        old_path, new_path = old[oid].get('path'), new[oid].get('path')
        if new_path not in expected or old_path not in data['files']:
            continue
        prior = data['files'][old_path]
        raw = expected[new_path]
        if old_path == new_path and (old[oid]['kind'] not in inline
                                     or prior['sha256'] == digest(raw)):
            continue
        old[oid]['node'] = metadata_xml(frozen_bytes(frozen, old_path, prior),oid)
        new[oid]['node'] = metadata_xml(raw, oid)
        if new[oid]['node'].tag != old[oid]['node'].tag:
            raise ValueError('Reference projection changed metadata class: ' + new_path)
        changed.add(oid)
    return Names(old, new, changed, read, platform) if changed else None


def project_covered(names, data, target, frozen, raw_rights, read):
    """Project against a verified file inventory and the caller's pinned native records."""
    from crs_tools.changes.partial_role_rights import RIGHTS_STREAM

    rights = {name: raw for name, raw in raw_rights.items() if xml_compare.is_role_rights_file(name)}
    if not rights:
        return {}

    role_class = metadata_identifiers.class_id('Role')
    projected = {}
    for key, entry in data['entries'].items():
        owner = entry['owner_id']
        if owner not in data['objects'] or data['objects'][owner]['class_id'] != role_class or key != owner+RIGHTS_STREAM:
            continue
        current = target['entries'].get(key, {})
        if len(entry['outputs']) != 1 or len(current.get('outputs', ())) != 1:
            continue
        old_path, = entry['outputs']
        path, = current['outputs']
        if path not in rights or not xml_compare.is_role_rights_file(old_path):
            continue
        file = data['files'][old_path]
        if file['owner_ids'] != [owner] or current['owner_id'] != owner:
            raise ValueError('Unverified role resource ownership: ' + path)
        original = frozen_bytes(frozen, old_path, file)
        raw = rights[path]
        native_ids = renamed_native_links(names, read(key))
        if native_ids is None:
            continue
        _, effective = project_file(names, native_ids, original, raw, old_path, path)
        if effective != raw:
            projected[path] = effective
    return projected


def reused_inline_names(old,new,changed):
    """Keep the typed path fixed even when both inline UUIDs survive a name swap."""
    kinds=inline_owners()
    owners={oid for oid in set(changed)&old.keys()&new.keys()
            if old[oid]['kind'] in kinds and old[oid]['path']==new[oid]['path']}
    if not owners:
        return {}
    before,after=map(stored_paths,(old,new))
    result={}
    for owner in owners & before.keys() & after.keys():
        if before[owner]!=after[owner]:
            continue
        previous={name:oid for oid,name,_ in inline_paths(old[owner],before[owner])}
        for oid,name,_ in inline_paths(new[owner],after[owner]):
            if name in previous and previous[name]!=oid:
                result[previous[name]]=(oid,name)
    return result


def named_replacements(source,target,pairs,changed=()):
    """Require the same fully qualified name in both verified native inventories."""
    result={}
    for old,new in pairs.items():
        name=source.metadata_path(old)
        if name==target.metadata_path(new):
            result[old]=(new,name)
    for old,(new,name) in reused_inline_names(source.inventory,target.inventory,changed).items():
        owner=source.owner_for_feature(old)
        if (not owner or owner!=target.owner_for_feature(new)
                or source.metadata_path(owner)!=target.metadata_path(owner)
                or not name.startswith(source.metadata_path(owner)+'.')):
            raise ValueError('Inline replacement differs from its compiled owner: '+name)
        result[old]=(new,name)
    return result
