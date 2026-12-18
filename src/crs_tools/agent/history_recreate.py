"""Recreate deleted branches using historical whole files and current owners."""
from collections import defaultdict, deque
from hashlib import sha256
import json
from xml.etree import ElementTree

from crs_tools.agent.history_entries import HistoricalRestoreError, historical_entry
from crs_tools.agent.preparation import HistoricalPreparation
from crs_tools.exports import configuration_export
from crs_tools.formats import native_metadata
from crs_tools.exports import object_xml_changes
from crs_tools.changes.native_owner_paths import child_paths
from crs_tools.changes import root_registration_edits
from crs_tools.formats import xml_namespaces


def register_children(path, raw, owner_id, additions):
    """Keep the live declaration and its existing order, adding named children."""
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    if len(root) != 1 or root[0].get('uuid') != owner_id:
        raise HistoricalRestoreError('Current registration declaration differs from its owner UUID')
    node = root[0]
    q = configuration_export.Q
    children = node.find(q + 'ChildObjects')
    if children is None:
        children = ElementTree.SubElement(node, q + 'ChildObjects')
    prior = child_paths(node, path)
    names = {(kind, name.casefold()) for kind, name in prior}
    for kind, name, _, _ in additions:
        key = kind, name.casefold()
        if key in names:
            raise HistoricalRestoreError(f'Current owner already registers {kind}.{name}')
        names.add(key)
        child = ElementTree.Element(q + kind)
        child.text = name
        siblings = [i for i, existing in enumerate(children) if existing.tag == child.tag]
        children.insert(siblings[-1] + 1 if siblings else len(children), child)
    registrations = child_paths(node, path)
    for kind, name, class_id, expected_path in additions:
        target, rule = registrations.get((kind, name), (None, {}))
        if target != expected_path or rule.get('item_class_id') != class_id:
            raise HistoricalRestoreError(f'Historical location for {kind}.{name} differs from its current owner')
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def historical_branches(boundary, selected):
    history = boundary.history
    old = history.descriptions_at(selected, boundary.number, boundary.numbers, cache=False)
    if old.keys() != selected:
        raise HistoricalRestoreError('Selected objects are absent from the historical version: ' +
                                     ', '.join(sorted(selected - old.keys())))
    pending = deque(sorted(old))
    declarations, files, entries = {}, {}, []
    while pending:
        oid = pending.popleft()
        row = old[oid]
        if row['parent_id'] == native_metadata.ZERO:
            raise HistoricalRestoreError('The configuration root cannot be recreated from history')
        owned = boundary.files_at(row, boundary.number, 'historical')
        path, node = object_xml_changes.metadata_declaration(owned, oid)
        kind = node.tag.removeprefix(configuration_export.Q)
        if owned.keys() & files.keys():
            raise HistoricalRestoreError('Historical branches claim the same XML export path')
        files.update(owned)
        declarations[oid] = (kind, row['name'], row['class_id'], path)
        entries.append(historical_entry(oid, row, owned))
        members = {child: group['class_id'] for group in boundary.collections(row) for child in group['ids']}
        new_ids = members.keys() - old.keys()
        new_rows = history.descriptions_at(new_ids, boundary.number, boundary.numbers)
        if new_rows.keys() != new_ids:
            raise HistoricalRestoreError('Stored descendants are missing from the historical version')
        old.update(new_rows)
        for child, class_id in members.items():
            item = old[child]
            if (item['parent_id'], item['class_id']) != (oid, class_id):
                raise HistoricalRestoreError('Historical child identity differs from its owner collection')
        pending.extend(sorted(new_ids))
    return old, declarations, files, entries


def root_registration_plan(boundary, owner, ids, additions):
    groups = boundary.native_root_collections(owner)
    classes = root_registration_edits.classes()
    collections = {}
    for oid in ids:
        kind, _, class_id, _ = additions[oid]
        if classes.get(kind) != class_id or class_id not in groups:
            raise HistoricalRestoreError('Native root lacks the required collection: '+kind)
        row = collections.setdefault(kind, dict(before=groups[class_id], after=list(groups[class_id])))
        row['after'].append(oid)
    before = {kind:dict(before=row['before'],after=row['before']) for kind,row in collections.items()}

    def encode(changes):
        return (json.dumps(dict(schema=1,collections=changes),ensure_ascii=False,indent=2)+'\n').encode('utf-8')

    return root_registration_edits.PLAN_FILE, encode(before), encode(collections)


def prepare(repository, params, config):
    boundary = HistoricalPreparation(repository, params['version'], config)
    selected = set(params['object_ids'])
    old, additions, files, entries = historical_branches(boundary, selected)
    recreated = set(old)
    owners = defaultdict(list)
    for oid, row in old.items():
        if row['parent_id'] not in recreated:
            owners[row['parent_id']].append(oid)
    if not owners:
        raise HistoricalRestoreError('Recreated branches need a surviving registration owner')
    tracked = recreated | owners.keys()
    current = boundary.current(tracked)
    latest = boundary.history.descriptions_at(recreated, boundary.current_number, boundary.numbers,
                                               cache=False, include_deleted=True)
    invalid = {oid for oid in recreated if not latest.get(oid, {}).get('deleted') or oid in current}
    if invalid:
        raise HistoricalRestoreError('Selected UUIDs are not currently deleted: ' + ', '.join(sorted(invalid)))
    if current.keys() != owners.keys():
        raise HistoricalRestoreError('Historical owner is missing. Include the deleted owner in the selection: ' +
                                     ', '.join(sorted(owners.keys() - current.keys())))

    historical_owners = boundary.history.descriptions_at(owners, boundary.number, boundary.numbers)
    if historical_owners.keys() != owners.keys():
        raise HistoricalRestoreError('Historical registration owners are incomplete')
    registrations = []
    for owner_id, ids in sorted(owners.items()):
        historical_groups = boundary.collections(historical_owners[owner_id])
        selected_ids = set(ids)
        ordered_ids = [oid for group in historical_groups for oid in group['ids'] if oid in selected_ids]
        if set(ordered_ids) != selected_ids:
            raise HistoricalRestoreError('Historical registration is absent from its original owner collection')
        owner = current[owner_id]
        if owner['parent_id'] == native_metadata.ZERO:
            path, before, after = root_registration_plan(boundary, owner, ordered_ids, additions)
        else:
            (path, before), = boundary.files_at(owner, boundary.current_number, 'current-owner',declaration_only=True).items()
            after = register_children(path, before, owner_id, [additions[oid] for oid in ordered_ids])
        if path in files:
            raise HistoricalRestoreError('Historical object path collides with its current owner')
        files[path] = after
        registrations.append(dict(object_id=owner_id, file=path, registered_ids=ordered_ids,
                                  before_sha256=sha256(before).hexdigest(), after_sha256=sha256(after).hexdigest()))
    source = dict(boundary.source(), selected_ids=sorted(selected), objects=entries,
                  registration_owners=registrations)
    anchor = next((row for row in registrations if row['file']==root_registration_edits.PLAN_FILE),registrations[0])
    return boundary.prepare(params, anchor['object_id'], current, tracked, files, source, recreated)
