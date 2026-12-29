"""Prove an incoming inventory change against native owner collections and frozen XML."""
from collections import Counter
from dataclasses import dataclass
from crs_tools.exports import xml_inventory
from crs_tools.storage import workspace_index
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.changes.partial_cf import ProjectionError
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_collections, native_identity
from crs_tools.formats import native_metadata
from crs_tools.compiler.export_xml import metadata_xml
from crs_tools.exports.export_coverage import covered_object
from crs_tools.repository import cf_versions as native
from crs_tools.formats.xml_qnames import DUMP_INFO as D, MD as Q


def prior_records(data):
    return {oid: dict(local=row['local_version'], class_id=row['class_id'],
                      parent_id=row['parent_id'], externals={
                          k: data['entries'][k]['version'] for k in row['entries'] if k != oid})
            for oid, row in data['objects'].items()}


def prior_index(data, old_cf, previous):
    entries = data['entries']
    index = old_cf.with_name('repository-state.json')
    if not index.is_file():
        if data.get('cache_index_sha256'):
            raise ValueError('Frozen CF index is missing')
        # Legacy imports without a saved index must compare all common records.
        return None
    raw = index.read_bytes()
    if data.get('cache_index_sha256') and native.digest(raw) != data['cache_index_sha256']:
        raise ValueError('Frozen CF index was modified')
    prior = workspace_index.decode(index,raw)
    if 'entries' not in prior:
        return None
    if (prior['generation'] != data['cache_generation'] or prior['entries'].keys() != entries.keys()
            or any(prior[k] != data[k] for k in ('cf_sha256','repository_version','repository_id','root_id'))
            or prior['objects'].keys() != previous.keys()
            or any(any(prior['objects'][oid][k] != v for k,v in obj.items()) for oid,obj in previous.items())):
        raise ValueError('Previous CF index does not match coverage')
    return prior


def candidates(data, old_cf, state, previous, prior=None):
    """The index only adds candidates. Version changes are always checked independently."""
    entries = data['entries']
    current = state['entries']
    shared = entries.keys() & current.keys()
    prior = prior or prior_index(data, old_cf, previous)
    if not prior:
        return shared - {'versions'}
    versions = native.record_versions(state['objects'])
    return {k for k in shared - {'versions'} if entries[k]['version'] != versions.get(k)
            or prior['entries'][k] != current[k]}


@dataclass(frozen=True)
class Dependencies:
    before: dict
    after: dict
    parents: set

    def groups(self, keys, *, previous=False):
        """Group only requested records. Dependencies never become export targets."""
        bindings = self.before if previous else self.after
        result = {}
        for key in keys:
            if key not in bindings:
                raise ProjectionError('Missing native record owner: ' + key)
            result.setdefault(bindings[key], set()).add(key)
        return result


def dependencies(previous, current, root, entries=None):
    """Only whole object trees may enter or leave. Surviving streams keep their owner."""
    shared = previous.keys() & current.keys()
    if root not in shared:
        raise ValueError('Missing configuration root')
    for oid in shared:
        before, after = previous[oid], current[oid]
        if before['class_id'] != after['class_id'] or before['parent_id'] != after['parent_id']:
            raise ProjectionError('Changed object ownership or class: ' + oid)
    # A new or removed stream has only one producer. A surviving stream cannot move,
    # including between two objects which are themselves added and removed.
    left, right = xml_inventory.owners(previous), xml_inventory.owners(current)
    for key, oid in left.items():
        if entries is not None and (key not in entries or entries[key]['owner_id'] != oid):
            raise ProjectionError('Invalid source record owner: ' + key)
        if key in right and right[key] != oid:
            raise ProjectionError('Changed stream ownership: ' + key)
    parents = set()
    for objects in (previous, current):
        for oid in objects.keys() - shared:
            seen = set()
            while oid not in shared:
                if oid in seen or oid not in objects:
                    raise ValueError('Invalid native parent chain')
                seen.add(oid)
                oid = objects[oid]['parent_id']
            parents.add(oid)
    return Dependencies(left, right, parents)


def _registered_classes(kind):
    return {r['item_class_id']:r['xml_name'] for r in metadata_structure.profile(kind)['collections']
            if r['storage']=='stored_name' and r.get('item_class_id')}


def registered(oid, kind, raw, objects, platform):
    expected = {key:r['class_id'] for key,r in objects.items() if r['parent_id']==oid}
    return verify_registered(oid, kind, raw, expected, platform)


def verify_registered(oid, kind, raw, expected, platform):
    """Compare every native collection with the child classes indexed for this owner."""
    groups = native_collections.groups(raw, oid, kind, platform, expected.values())[1]
    pairs = [(child, cls) for cls, children in groups.items() for child in children]
    if len(pairs) != len(expected) or dict(pairs) != expected:
        raise ValueError('Incomplete native registration for ' + oid)
    return groups


def reordered(left, right, previous, current):
    """Compare only surviving identities, never labels or positions of new members."""
    return [i for i in left if i in current] != [i for i in right if i in previous]


def registrations(oid, kind, before, after, previous, current, platform, *, compact_root=False, renamed=()):
    """Account for all incoming or removed children, including their order."""
    classes = _registered_classes(kind)
    left = registered(oid, kind, before, previous, platform)
    right = registered(oid, kind, after, current, platform)
    result = {}
    for cls in left.keys() | right.keys():
        a,b = left.get(cls,[]),right.get(cls,[])
        if a == b and not any(child in renamed for child in a):
            continue
        # The compact root writer verifies both full lists against their XML.
        # Other routes still require stable relative order of surviving children.
        if cls not in classes or (not (compact_root and kind == 'Configuration')
                                  and reordered(a, b, previous, current)):
            raise ValueError('Unverified registration class or reorder')
        result[classes[cls]] = a,b
    if not result:
        raise ValueError('No verified registration change')
    return result


# Only transitions with an independently verified representation belong here.
_FIELD_UPGRADES = {
    'InformationRegister': {'Resource': (7, 8), 'Attribute': (4, 5)},
}


def equivalent_body(oid, record, old, new):
    """Replay known field upgrades on a copy. No other byte may change."""
    definition = record.get('definition')
    rules = definition and _FIELD_UPGRADES.get(definition['kind'])
    if not rules:
        return None
    profile = metadata_structure.profile(definition['kind'])
    if record['class_id'] != profile['class_id']:
        return None
    layouts = {c['xml_name']: c['native'] for c in profile['collections']}
    raw = old(oid)[1]
    try:
        body, = native_metadata.Parser(raw.decode('utf-8-sig')).documents()
        native_identity.common_identity(body, oid, definition['name'])
        writer = native_metadata.matching_body_writer(raw, [body])
        if writer([body]) != raw:
            return None
        atom = native_metadata.atom
        for kind, (source, target) in rules.items():
            layout = layouts[kind]
            slot, = layout['path']
            if slot >= len(body):
                continue
            rows = body[slot]
            if (native_metadata.render(rows[0]) != layout['collection_id']
                    or native_metadata.render(rows[1]) != str(len(rows) - 2)):
                return None
            for row in rows[2:]:
                props = row[0]
                if len(row) != 2:
                    return None
                version = native_metadata.render(props[0])
                if version == str(target) and len(props) == 7:
                    continue
                if version != str(source) or len(props) != 5:
                    return None
                props[0] = atom(target)
                props.extend([atom(0), [atom(1), atom(native_metadata.ZERO)]])
        projected = writer([body])
    except (ValueError, IndexError, TypeError):
        return None
    return projected if projected != raw and projected == new(oid)[1] else None


def verify_inline_additions(oid, added, actual, old, new, records):
    """An XML addition must be a new native declaration inside the same stored object."""
    before, = native_metadata.Parser(old(oid)[1].decode('utf-8-sig')).documents()
    after, = native_metadata.Parser(new(oid)[1].decode('utf-8-sig')).documents()
    for body in (before, after):
        native_identity.common_identity(body, oid)
    identities = native_identity.atoms(before)
    for key in added:
        name = actual[key][2]
        if not name or native_identity.identifier(key) in identities or key in records:
            raise ValueError('Unverified new inline identity: ' + key)
        native_identity.common_identity(after, key, name)


def _native_name(read, oid):
    """Read one identity, without promoting an opaque record to XML coverage."""
    try:
        body, = native_metadata.Parser(read(oid)[1].decode('utf-8-sig')).documents()
        name = native_metadata.val(native_identity.common_identity(body, oid)[2])
    except (KeyError, IndexError, ValueError) as error:
        raise ValueError('Cannot read registered child name: ' + oid) from error
    if not name.isidentifier():
        raise ValueError('Invalid native registered child name: ' + oid)
    return name


def names(objects, kind, ids, *, parent=None, read=None):
    result = []
    classes = None
    for oid in ids:
        row = objects[oid]
        definition = row['definition']
        if definition is None and read is not None and parent is not None:
            if classes is None:
                classes = _registered_classes(objects[parent]['definition']['kind'])
            if row['parent_id'] != parent or classes.get(row['class_id']) != kind:
                raise ValueError('Unexpected registered child owner or class: ' + oid)
            result.append(_native_name(read, oid))
        elif not definition or definition.get('kind') != kind or not definition.get('name'):
            raise ValueError('Missing registered child definition: ' + oid)
        else:
            result.append(definition['name'])
    if len(set(n.casefold() for n in result)) != len(result):
        raise ValueError('Duplicate registration names')
    return result


def verify_registration(node, kind, values):
    children = node.find(Q+'ChildObjects')
    actual = [] if children is None else [e.text for e in children.findall(Q+kind)]
    if actual != values:
        raise ValueError('XML registration differs from native order: ' + kind)


def verify_subtrees(records, selection, read, objects, outputs, platform):
    """Prove links inside whole branches, not just the link at their boundary."""
    nested = {}
    for oid in selection & records.keys():
        parent = records[oid]['parent_id']
        if parent in selection:
            nested.setdefault(parent, {})[oid] = records[oid]['class_id']
    for oid, children in nested.items():
        definition = objects[oid]['definition']
        kind = definition['kind']
        groups = native_collections.groups(read(oid)[1],oid,kind,platform,children.values())[1]
        pairs = [(child,cls) for cls, members in groups.items() for child in members]
        if len(pairs) != len(children) or dict(pairs) != children:
            raise ValueError('Inconsistent nested registration: ' + oid)
        node = metadata_xml(outputs[definition['path']],oid)
        for cls, members in groups.items():
            if members:
                child_kind = objects[members[0]]['definition']['kind']
                verify_registration(node,child_kind,names(objects,child_kind,members))


def root_xml(source, data, target, changes, *, read_before=None, read_after=None):
    """Replace only contiguous, proven name rows in the original root declaration."""
    oid = data['root_id']
    name = data['objects'][oid]['definition']['path']
    raw = frozen_bytes(source,name,data['files'][name])
    return name, replace_registrations(raw, oid, data['objects'], target, changes,
                                       read_before=read_before, read_after=read_after)


def replace_registrations(raw, oid, previous, target, changes, *, read_before=None, read_after=None):
    """Preserve the frozen XML outside proven root collections."""
    original = metadata_xml(raw,oid)
    eol = b'\r\n' if b'\r\n' in raw else b'\n'
    for kind,(old,new) in changes.items():
        prior = names(previous,kind,old,parent=oid,read=read_before)
        wanted = names(target,kind,new,parent=oid,read=read_after)
        verify_registration(original,kind,prior)
        def block(values):
            return b''.join((f'\t\t\t<{kind}>{escape(value)}</{kind}>'.encode()+eol) for value in values)
        before = block(prior)
        if not before or raw.count(before)!=1:
            raise ValueError('No unique root registration block: ' + kind)
        raw = raw.replace(before, block(wanted), 1)
        verify_registration(metadata_xml(raw,oid),kind,wanted)
    return raw


def update_dump(original, incoming, added, removed):
    """Use compiler rows for added version IDs, preserving nested metadata."""
    root = ET.fromstring(original)
    rows = root.find(D+'ConfigVersions')
    for row in list(rows):
        if row.get('id') in removed:
            rows.remove(row)
    if added:
        if not incoming:
            raise ValueError('Missing incremental dump index')
        for row in ET.fromstring(incoming).find(D+'ConfigVersions'):
            if row.get('id') in added:
                rows.append(row)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def merge(data, target, added, removed, deleted_files, current):
    objects = data['objects']
    affected = {data['entries'][k]['owner_id'] for k in removed}
    for k in removed:
        data['entries'].pop(k)
        objects.pop(k,None)
    for name in deleted_files:
        del data['files'][name]
    for k in added:
        row = target['entries'][k]
        data['entries'][k] = row
        oid = row['owner_id']
        if oid not in added and (not objects[oid]['definition']
                or target['objects'][oid]['definition'] != objects[oid]['definition']):
            raise ValueError('New stream lacks a verified owner: ' + k)
        affected.add(oid)
        for name in row['outputs']:
            if name in data['files'] or name in deleted_files:
                raise ValueError('Incoming file shadows an existing path: ' + name)
            data['files'][name] = target['files'][name]
    for oid in affected & current.keys():
        # The compiler fragment may omit unchanged siblings. Use the complete inventory.
        definition = (target['objects'] if oid in added else objects)[oid]['definition']
        objects[oid] = covered_object(oid, current[oid], data['entries'], definition)
    recount(data)


def recount(data):
    counts = Counter(row['status'] for row in data['entries'].values())
    data['counts'] = {k: counts[k] for k in data['counts']}
