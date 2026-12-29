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
    return {kind:metadata_structure.profile(kind)['class_id'] for kind in ('Document', 'Catalog', 'CommonModule')}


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


def _block(record, old, updated, names, sections, body, platform, prior_body):
    oid, kind = record['id'], record['kind']
    prefix = kind+'.'+record['name']
    if sections is None:
        # Partial coverage proves the old nested paths from the old native body.
        row, = native.Parser(prior_body.decode('utf-8-sig')).documents()
        native_identity.common_identity(row, oid, record['name'])
        left, right = None, native_suffix(row, kind, prefix, platform)
    else:
        left, right = sections[oid]
    if names[oid] != prefix or right != _suffix(_children(old, prefix)):
        raise ValueError('Unverified previous declaration inventory')
    if _stored(old) != _stored(updated):
        raise ValueError('Stored child membership changed')
    suffix = native_suffix(body, kind, prefix, platform)
    if suffix != xml_suffix(updated, prefix):
        raise ValueError('Native feature path differs from XML')
    return (left, suffix) if sections is not None else None


def xml_suffix(node, prefix):
    return _suffix(_children(node, prefix))


def native_suffix(body, kind, prefix, platform):
    """Derive the same flat registrations before XML conversion is available."""
    return _suffix(native_children(body, kind, prefix, platform))


def native_children(body, kind, prefix, platform):
    """Keep the UUID paths available for streams owned by inline commands."""
    layout = native_object_profiles.layout(kind, platform)
    scopes = native_features.scopes(body, layout)
    if set(native_features.features(body, layout)) != scopes.keys():
        raise ValueError('Incomplete native feature scopes')
    labels = {key:native.val(native_identity.common_identity(body, key)[2]) for key in scopes}
    rows = {}
    for key, scope in scopes.items():
        if scope.startswith('TabularSection.'):
            section = scope.split('.')[1]
            if scopes.get(section) != 'TabularSection':
                raise ValueError('Missing tabular section')
            scope = 'TabularSection.'+labels[section]+'.Attribute'
        elif scope not in ('TabularSection', 'Command', 'Attribute'):
            raise ValueError('Unsupported native feature')
        if not labels[key].isidentifier() or native_identity.identifier(key) != key:
            raise ValueError('Invalid native feature')
        rows[key] = prefix+'.'+scope+'.'+labels[key]
    if len(set(v.casefold() for v in rows.values())) != len(rows):
        raise ValueError('Ambiguous native feature path')
    return rows


def _root_header(raw):
    root = ET.fromstring(raw)
    owner, = root
    group, = owner.findall(MD+'ChildObjects')
    owner.remove(group)
    return ET.tostring(root)


def _providers(body, declarations, state, names, versions, oid, changed, *, indexed=None, wanted=None):
    """Prove type hints against the pinned declarations, never by name alone."""
    objects = state['objects']
    root = state['root_id']
    if wanted is None:
        wanted = metadata_type_references.type_ids(body) - set(metadata_type_sets.profile().values())
    atoms = native_identity.atoms(body)
    if (atoms & versions.keys()) - objects.keys():
        raise ValueError('Dependency absent from the current snapshot')
    keys = atoms & objects.keys()
    keys.update(k for k, item in objects.items() if item['parent_id'] == oid)
    keys.update((root, oid))
    types = {}
    for (kind, label), raw in declarations.items():
        (actual, key, title), node = export_xml.declaration(raw.decode('utf-8-sig'))
        if (actual, title) != (kind, label) or names.get(key) != kind+'.'+label:
            raise ValueError('Provider declaration differs from inventory')
        partial_baseline.register_types(types, key, wanted & partial_baseline.type_ids(node))
    for value in wanted:
        if len(types.get(value, ())) != 1:
            raise ValueError('Missing or ambiguous generated type provider')
        provider, = types[value]
        if indexed and value in indexed and indexed[value] != provider:
            raise ValueError('Different generated type provider in frozen declaration')
        keys.add(provider)
    for key in keys - {root, oid}:
        item = objects[key]
        if (key in changed or item['parent_id'] not in (root, oid)
                or versions.get(key) != repository_metadata.wire_version(item['local'])):
            raise ValueError('Dependency differs from the selected version')
    return keys


def render(config, record, obj, raw, previous, source, files, state, read, changed, *, end=None, type_owners=None):
    return _render(config, record, obj, raw, previous[3], previous[4], source, files, state, read,
                   changed, sections=previous[1], end=end, type_owners=type_owners)


def render_partial(config, record, obj, raw, names, versions, source, files, state, read, changed,
                   *, prior_body, type_owners):
    result = _render(config, record, obj, raw, names, versions, source, files, state, read, changed,
                     prior_body=prior_body, type_owners=type_owners)
    return result[0] if result else None


def _render(config, record, obj, raw, names, versions, source, files, state, read, changed,
            *, sections=None, prior_body=None, end=None, type_owners=None):
    """Return only the declaration and its validated inventory block. Never export context."""
    oid, kind, path = record['id'], record['kind'], record['path']
    root = state['root_id']
    if (kind not in _classes() or not config.get('ibcmd')
            or obj['parent_id'] != root or obj['class_id'] != _classes()[kind]
            or oid not in versions or path not in files or root in changed):
        return None
    original = frozen_bytes(source, path, files[path])
    # A later registration is irrelevant only if the root properties are identical
    # and every referenced body is available at the selected version.
    if end and versions.get(root) != end[0][4].get(root):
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
    indexed = {}
    wanted = None
    if type_owners is not None:
        try:
            wanted = metadata_type_references.type_ids(body) - set(metadata_type_sets.profile().values())
            indexed = partial_baseline.unique_type_owners(type_owners, (v for v in wanted if v in type_owners))
            for provider in set(indexed.values()) - {oid}:
                family, label = names[provider].split('.')
                hints.add(((family, label),))
        except (IndexError, KeyError, TypeError, ValueError):
            return None
    for hint in hints:
        if len(hint) == 1 and hint[0] not in declarations:
            family, label = hint[0]
            name = metadata_structure.folder(family)+'/'+label+'.xml'
            if name in files:
                declarations[hint[0]] = frozen_bytes(source, name, files[name])
    try:
        keys = _providers(body, declarations, state, names, versions, oid, changed, indexed=indexed, wanted=wanted)
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None

    # The selected body may belong to an intermediate commit. Never substitute the end body.
    cached = {oid: (None, raw)}

    def fetch(key):
        if key not in cached:
            cached[key] = read(key)
        return cached[key]

    verified = set(keys)  # Initial providers were checked against this commit by _providers.

    def verify(ids):
        for key in ids - verified:
            version = repository_metadata.wire_version(state['objects'][key]['local'])
            if key in changed or versions.get(key) != version:
                raise partial_cf.ProjectionError('Dependency differs from the selected version')
        verified.update(ids)
        budget.check_index(state, verified)

    budget = resource_limits.ContextBudget()
    try:
        keys = partial_cf.dependency_context(state['objects'], root, keys, fetch, state['platform'],
                                             ensure=verify)
    except (resource_limits.ContextCapacityExceeded, partial_cf.ProjectionError):
        return None
    # Keep cache reads outside the converter fallback. An integrity error must abort.
    selected = {k: state['objects'][k] for k in keys}
    selected[oid] = obj
    try:
        image, _ = partial_cf.fragment_image(
            fetch, selected, keys, set(), budget=budget)
    except resource_limits.ContextCapacityExceeded:
        return None
    result = convert_rows(config, state['platform'], image, {oid:record}, {path:oid})
    if result is None:
        return None
    try:
        _, updated = export_xml.declaration(result[path].decode('utf-8-sig'))
        block = _block(record, old, updated, names, sections, body, state['platform'], prior_body)
        return result[path], block
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None


def convert_rows(config, platform, image, records, paths):
    options = dict(compiler=dict(backend='ibcmd', executable=config['ibcmd']),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    try:
        with ibcmd.Driver(options, base_free=True) as driver:
            return partial_rows.verified_conversion(driver, driver.work, image, set(paths.values()), platform,
                                                    records, paths, {}, {}, set(records))
    except partial_rows.ContentMismatch:
        raise
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None
