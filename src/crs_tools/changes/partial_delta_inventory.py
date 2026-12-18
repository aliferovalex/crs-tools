"""Prove an incoming inventory change against native owner collections and frozen XML."""
from collections import Counter
from crs_tools.storage import workspace_index
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_collections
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


def owners(previous, current, root, entries):
    """Only whole object trees may enter or leave. Surviving streams keep their owner."""
    shared = previous.keys() & current.keys()
    if root not in shared:
        raise ValueError('Missing configuration root')
    for oid in shared:
        before, after = previous[oid], current[oid]
        if before['class_id'] != after['class_id'] or before['parent_id'] != after['parent_id']:
            raise ValueError('Changed object ownership or class: ' + oid)
    # A new or removed stream has only one producer. A surviving stream cannot move,
    # including between two objects which are themselves added and removed.
    for oid, obj in current.items():
        for key in obj['externals']:
            if key in entries and entries[key]['owner_id'] != oid:
                raise ValueError('Changed stream ownership: ' + key)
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
    return parents


def registrations(oid, kind, before, after, previous, current, platform, *, compact_root=False):
    """Account for all incoming or removed children, including their order."""
    classes = {r['item_class_id']:r['xml_name'] for r in metadata_structure.profile(kind)['collections']
               if r['storage']=='stored_name' and r.get('item_class_id')}
    def read(raw, objects):
        expected = {key:r['class_id'] for key,r in objects.items() if r['parent_id']==oid}
        groups = native_collections.groups(raw, oid, kind, platform, expected.values())[1]
        pairs = [(child, cls) for cls, children in groups.items() for child in children]
        if len(pairs) != len(expected) or dict(pairs) != expected:
            raise ValueError('Incomplete native registration for ' + oid)
        return groups
    left, right = read(before, previous), read(after, current)
    result = {}
    for cls in left.keys() | right.keys():
        a,b = left.get(cls,[]),right.get(cls,[])
        if a == b:
            continue
        # The compact root writer verifies both full lists against their XML.
        # Other routes still require stable relative order of surviving children.
        if cls not in classes or (not (compact_root and kind == 'Configuration')
                and [i for i in a if i in current] != [i for i in b if i in previous]):
            raise ValueError('Unverified registration class or reorder')
        result[classes[cls]] = a,b
    if not result:
        raise ValueError('No verified registration change')
    return result


def names(objects, kind, ids):
    result = []
    for oid in ids:
        definition = objects[oid]['definition']
        if not definition or definition['kind'] != kind or not definition['name']:
            raise ValueError('Missing registered child definition: ' + oid)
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


def root_xml(source, data, target, changes):
    """Replace only contiguous, proven name rows in the original root declaration."""
    oid = data['root_id']
    name = data['objects'][oid]['definition']['path']
    raw = frozen_bytes(source,name,data['files'][name])
    original = metadata_xml(raw,oid)
    eol = b'\r\n' if b'\r\n' in raw else b'\n'
    for kind,(old,new) in changes.items():
        prior = names(data['objects'],kind,old)
        wanted = names(target,kind,new)
        verify_registration(original,kind,prior)
        def block(values):
            return b''.join((f'\t\t\t<{kind}>{escape(value)}</{kind}>'.encode()+eol) for value in values)
        before = block(prior)
        if not before or raw.count(before)!=1:
            raise ValueError('No unique root registration block: ' + kind)
        raw = raw.replace(before, block(wanted), 1)
        verify_registration(metadata_xml(raw,oid),kind,wanted)
    return name,raw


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
    counts = Counter(row['status'] for row in data['entries'].values())
    data['counts'] = {k: counts[k] for k in data['counts']}
