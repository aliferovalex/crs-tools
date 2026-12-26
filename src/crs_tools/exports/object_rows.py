"""Convert one existing CF declaration from version-bound Config rows."""
from functools import lru_cache
from xml.etree import ElementTree as ET

from crs_tools import ibcmd
from crs_tools.changes import metadata_type_references, partial_cf
from crs_tools.compiler import export_xml
from crs_tools.exports import partial_baseline, partial_rows
from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import compiled_graph, metadata_structure, metadata_type_sets, native_features
from crs_tools.metadata import native_identity, native_object_profiles
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits
from crs_tools.storage.frozen_inputs import frozen_bytes


@lru_cache(maxsize=1)
def _classes():
    return {kind:metadata_structure.profile(kind)['class_id'] for kind in ('Document', 'Catalog')}


def eligible(obj, root):
    return obj.get('parent_id') == root and obj.get('class_id') in _classes().values()


def _children(node, prefix):
    """Match Designer's flat, UUID-sorted registrations, including section columns."""
    record = dict(id=node.get('uuid'), node=node)
    features = compiled_graph.named_features(record)
    if len(features) != len(compiled_graph.features(record)):
        raise ValueError('Missing inline feature path')
    rows = {}
    seen = set()
    for chain, uid in features.items():
        name = prefix
        for tag, label in chain:
            if tag not in (MD+'Attribute', MD+'TabularSection', MD+'Command') or not label.isidentifier():
                raise ValueError('Unsupported inline registration')
            name += '.'+tag.removeprefix(MD)+'.'+label
        if name.casefold() in seen:
            raise ValueError('Ambiguous inline registration')
        seen.add(name.casefold())
        rows[uid] = name
    return rows


def _suffix(rows):
    if not rows:
        return b'"/>\r\n'
    return (b'">\r\n' + b''.join(
        f'\t\t\t<Metadata name="{rows[key]}" id="{key}"/>\r\n'.encode()
        for key in sorted(rows)) + b'\t\t</Metadata>\r\n')


def _stored(node):
    return [(v.tag, v.text) for v in node.findall(MD+'ChildObjects/*') if 'uuid' not in v.attrib]


def _block(record, old, updated, previous, body, platform):
    oid, kind = record['id'], record['kind']
    prefix = kind+'.'+record['name']
    left, right = previous[1][oid]
    if previous[3][oid] != prefix or right != _suffix(_children(old, prefix)):
        raise ValueError('Unverified previous declaration inventory')
    if _stored(old) != _stored(updated):
        raise ValueError('Stored child membership changed')
    rows = _children(updated, prefix)
    layout = native_object_profiles.layout(kind, platform)
    scopes = native_features.scopes(body, layout)
    if set(native_features.features(body, layout)) != rows.keys() or scopes.keys() != rows.keys():
        raise ValueError('Native feature membership differs from XML')
    for key, scope in scopes.items():
        label = native.val(native_identity.common_identity(body, key)[2])
        if scope.startswith('TabularSection.'):
            scope = rows[scope.split('.')[1]]+'.Attribute'
        else:
            scope = prefix+'.'+scope
        if rows[key] != scope+'.'+label:
            raise ValueError('Native feature path differs from XML')
    return left, _suffix(rows)


def _root_header(raw):
    root = ET.fromstring(raw)
    owner, = root
    group, = owner.findall(MD+'ChildObjects')
    owner.remove(group)
    return ET.tostring(root)


def _providers(body, declarations, state, previous, oid, changed):
    """Prove type hints against the pinned declarations, never by name alone."""
    objects = state['objects']
    root = state['root_id']
    wanted = metadata_type_references.type_ids(body) - set(metadata_type_sets.profile().values())
    atoms = native_identity.atoms(body)
    if (atoms & previous[4].keys()) - objects.keys():
        raise ValueError('Dependency absent from the current snapshot')
    keys = atoms & objects.keys()
    keys.update(k for k, item in objects.items() if item['parent_id'] == oid)
    keys.update((root, oid))
    types = {}
    for (kind, label), raw in declarations.items():
        (actual, key, title), node = export_xml.declaration(raw.decode('utf-8-sig'))
        if (actual, title) != (kind, label) or previous[3].get(key) != kind+'.'+label:
            raise ValueError('Provider declaration differs from inventory')
        partial_baseline.register_types(types, key, wanted & partial_baseline.type_ids(node))
    for value in wanted:
        if len(types.get(value, ())) != 1:
            raise ValueError('Missing or ambiguous generated type provider')
        provider, = types[value]
        keys.add(provider)
    for key in keys - {root, oid}:
        item = objects[key]
        if (key in changed or item['parent_id'] not in (root, oid)
                or previous[4].get(key) != repository_metadata.wire_version(item['local'])):
            raise ValueError('Dependency differs from the selected version')
    return keys


def render(config, record, obj, raw, previous, source, files, state, read, changed, *, end=None):
    """Return only the declaration and its validated inventory block. Never export context."""
    oid, kind, path = record['id'], record['kind'], record['path']
    root = state['root_id']
    if (kind not in _classes() or not config.get('ibcmd')
            or obj['parent_id'] != root or obj['class_id'] != _classes()[kind]
            or oid not in previous[4] or path not in files or root in changed):
        return None
    original = frozen_bytes(source, path, files[path])
    # A later registration is irrelevant only if the root properties are identical
    # and every referenced body is available at the selected version.
    if end and previous[4].get(root) != end[0][4].get(root):
        name = 'Configuration.xml'
        if name not in files:
            return None
        start_xml, end_xml = frozen_bytes(source, name, files[name]), end[1](name)
        try:
            if _root_header(start_xml) != _root_header(end_xml):
                return None
        except (ValueError, ET.ParseError):
            return None
    try:
        (family, key, title), old = export_xml.declaration(original.decode('utf-8-sig'))
        if (family, key, title) != (kind, oid, record['name']):
            return None
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        native_identity.common_identity(body, oid, title)
        hints = partial_cf.provider_paths(original)
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None
    declarations = {(kind, title):original}
    for hint in hints:
        if len(hint) == 1 and hint[0] not in declarations:
            family, label = hint[0]
            name = metadata_structure.folder(family)+'/'+label+'.xml'
            if name in files:
                declarations[hint[0]] = frozen_bytes(source, name, files[name])
    try:
        keys = _providers(body, declarations, state, previous, oid, changed)
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None

    budget = resource_limits.ContextBudget()
    try:
        budget.check_index(state, keys)
    except resource_limits.ContextCapacityExceeded:
        return None
    # Keep cache reads outside the converter fallback. An integrity error must abort.
    selected = {k: state['objects'][k] for k in keys}
    selected[oid] = obj
    try:
        image, _ = partial_cf.fragment_image(
            lambda k: (None, raw) if k == oid else read(k), selected, keys, set(), budget=budget)
    except resource_limits.ContextCapacityExceeded:
        return None
    options = dict(compiler=dict(backend='ibcmd', executable=config['ibcmd']),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    try:
        with ibcmd.Driver(options, base_free=True) as driver:
            report, folder = partial_rows._convert(driver, driver.work, image, {oid}, state['platform'])
            result = partial_rows._verify(report, folder, {oid:record}, {path:oid}, image, {}, {}, {oid})
            if result is None:
                return None
            _, updated = export_xml.declaration(result[path].decode('utf-8-sig'))
            block = _block(record, old, updated, previous, body, state['platform'])
            return result[path], block
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None
