"""Convert one existing CF declaration from version-bound Config rows."""
from functools import lru_cache
from xml.etree import ElementTree as ET

from crs_tools import ibcmd
from crs_tools.changes import metadata_type_references, partial_cf, partial_delta_inventory
from crs_tools.changes import metadata_references, native_type_set_export
from crs_tools.metadata import metadata_identifiers, native_values
from crs_tools.repository.cf_versions import digest
from crs_tools.compiler import export_xml
from crs_tools.exports import historical_attributes, historical_subsystem, historical_types, partial_baseline, partial_rows
from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import MD
from crs_tools.metadata import compiled_graph, metadata_structure, metadata_type_sets, native_features
from crs_tools.metadata import native_identity, native_object_profiles
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits
from crs_tools.storage.frozen_inputs import frozen_bytes


@lru_cache(maxsize=1)
def _classes():
    return {native_object_profiles.xml_kind(kind):metadata_structure.profile(kind)['class_id']
            for kind, profile in native_object_profiles.profiles().items() if profile.get('declaration_rows') in ('both','history')}


def supports(kind):
    return kind in _classes()


def inventory_supported(kind):
    # The layout proves feature paths without promising direct XML conversion.
    return (supports(kind) or native_features.has_inventory_layout(kind)
            or kind in ('DataProcessor','Report','ChartOfCharacteristicTypes','AccumulationRegister'))


@lru_cache(maxsize=None)
def _inline(kind):
    if not inventory_supported(kind):
        raise ValueError('Unsupported declaration profile')
    return frozenset(c['xml_name'] for c in metadata_structure.profile(kind)['collections']
                     if c['storage'] == 'inline_xml')


def eligible(obj, root):
    return (obj.get('class_id') == _classes()['Subsystem']
            or obj.get('parent_id') == root and obj.get('class_id') in _classes().values())


def available(config,obj,root):
    return eligible(obj,root) and (obj.get('class_id')==_classes()['Subsystem'] or bool(config.get('ibcmd')))


def _children(node, prefix):
    """Match Designer's flat, UUID-sorted registrations, including section columns."""
    record = dict(id=node.get('uuid'), node=node)
    allowed = _inline(prefix.split('.')[-2])
    features = compiled_graph.named_features(record)
    if set(features.values()) != set(compiled_graph.features(record)):
        raise ValueError('Missing inline feature path')
    rows = {}
    seen = set()
    for chain, uid in features.items():
        name = prefix
        if (len(chain) > 1 and tuple(t for t,_ in chain) != (MD+'TabularSection', MD+'Attribute')):
            raise ValueError('Unsupported nested registration')
        for tag, label in chain:
            if not tag.startswith(MD) or tag[len(MD):] not in allowed or not label.isidentifier():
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
    prefix = names[oid] if kind=='Subsystem' else kind+'.'+record['name']
    if prior_body is not None:
        # Partial coverage proves the old nested paths from the old native body.
        row, = native.Parser(prior_body.decode('utf-8-sig')).documents()
        native_identity.common_identity(row, oid, record['name'])
        left, right = None, native_suffix(row, kind, prefix, platform)
        if sections is not None:
            left, expected = sections[oid]
            if expected != right:
                raise ValueError('Historical native inventory differs from previous XML')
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
    allowed = _inline(kind)
    layout = native_features.inventory_layout(body,kind,platform)
    for group in ('inline_collections','tabular_collections'):
        for profile in layout.get(group,{}).values():
            items = body[profile['slot']]
            if native.render(items[1]) != str(len(items)-2):
                raise ValueError('Invalid native inline count')
    scopes = native_features.scopes(body, layout)
    if set(native_features.features(body, layout)) != scopes.keys():
        raise ValueError('Incomplete native feature scopes')
    labels = {key:native.val(native_identity.common_identity(body, key)[2]) for key in scopes}
    rows = {}
    for key, scope in scopes.items():
        if scope.startswith('TabularSection.'):
            section = scope.split('.')[1]
            if scope.count('.') != 1 or scopes.get(section) != 'TabularSection':
                raise ValueError('Missing tabular section')
            scope = 'TabularSection.'+labels[section]+'.Attribute'
        elif scope not in allowed:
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


def _type_ids(body):
    return metadata_type_references.type_ids(body) - set(metadata_type_sets.profile().values())


def _values(row):
    """Only DesignTimeRef carries a typed value here, unrelated triples are not providers."""
    if not isinstance(row,list):
        return
    if (len(row)==3 and isinstance(row[0],native.Atom) and native.render(row[0])=='"#"' and isinstance(row[1],native.Atom)
            and not row[1].quoted and row[1].value==metadata_identifiers.value_type_id('DesignTimeRef')):
        pair = native_values.native_value_pair(row[2]) if isinstance(row[2],list) else None
        if not pair or pair[0]==native.ZERO:
            raise historical_types.Unavailable('Unsupported design-time value')
        yield pair
    else:
        for child in row:
            yield from _values(child)


def _wanted(body):
    return _type_ids(body) | {t for t,_ in _values(body)}


def _check_types(raw, bindings, body, view):
    """Check pattern types independently from typed default values."""
    text = raw.decode('utf-8-sig')
    wanted = _type_ids(body)
    aliases = {bindings[t].alias for t in wanted}
    names = metadata_type_references.required(text) - metadata_type_sets.profile().keys()
    if len(aliases) != len(wanted) or names != aliases:
        raise ValueError('Historical declaration type names differ from the selected version')
    expected = []
    enums = {}
    for key, value in _values(body):
        item = bindings[key]
        prefix = item.kind+'.'+item.name
        if item.alias != 'cfg:'+item.kind+'Ref.'+item.name:
            raise historical_types.Unavailable('Unsupported design-time reference category')
        if value == native.ZERO:
            expected.append(prefix+'.EmptyRef')
        elif item.kind=='Enum':
            if key not in enums:
                data = historical_types.body_bytes(view,item.owner)
                row, = native.Parser(data.decode('utf-8-sig')).documents()
                enums[key] = native_children(row,item.kind,prefix,view.state['platform'])
            if value not in enums[key]:
                raise ValueError('Unknown historical enum value')
            expected.append(enums[key][value])
        else:
            raise historical_types.Unavailable('Unsupported predefined value in declaration')
    actual = [v for _,v in metadata_references.named_value_nodes(*metadata_references.named_value_document(text))]
    if sorted(expected) != sorted(actual):
        raise ValueError('Historical design-time values differ from the selected version')


def _defined(raw, old, new, before, after):
    """Replace only the canonical sequence of pure references in a DefinedType."""
    def field(body, bindings):
        patterns = list(metadata_type_references.type_patterns(body))
        if len(patterns)!=1:
            return None
        pattern, = patterns
        ids = [native_type_set_export.reference(arm) for arm in pattern[1:]]
        if not ids or not all(t in bindings for t in ids) or len(ids)!=len(set(ids)):
            return None
        pattern[1:] = []
        lines = ''.join('\t\t\t\t<v8:Type>'+bindings[t].alias+'</v8:Type>\r\n' for t in ids)
        return ('\t\t\t<Type>\r\n'+lines+'\t\t\t</Type>').encode()
    left = field(old,before)
    right = field(new,after)
    if left and right and native.render(old)==native.render(new) and raw.count(left)==1:
        return raw.replace(left,right)


def _owner(context, record, source, versions, raw, obj):
    left, right, index = context
    oid = record['id']
    old = left.state['objects'][oid]
    current = right.state['objects'][oid]
    historical_types.require_binding(index,source,left,right)
    if (obj != current or any(old[k] != current[k] for k in ('class_id','parent_id'))
            or old['externals'].keys() != current['externals'].keys()
            or versions[oid] != repository_metadata.wire_version(old['local'])
            or raw != historical_types.body_bytes(right,oid)):
        raise ValueError('Historical declaration differs from selected native owner')
    prior = historical_types.body_bytes(left,oid)
    if prior != raw and old['local'] == current['local']:
        raise ValueError('Historical declaration changed under the same token')
    definition = record['kind'],record['name'],record['path']
    for view, data in ((left,prior),(right,raw)):
        # Subsystems verify the complete path together with affected members.
        if record['kind']!='Subsystem' and historical_types.registered(view,{oid}).get(oid) != definition:
            raise ValueError('Historical declaration registration changed')
        partial_delta_inventory.registered(oid,record['kind'],data,view.state['objects'],view.state['platform'])
    row = index['entries'][oid]
    if (row['owner_id'] != oid or row['outputs'] != [record['path']]
            or index['files'][record['path']]['owner_ids'] != [oid]
            or row['version'] != old['local']):
        raise ValueError('Historical declaration differs from file coverage')
    return prior


def _history(context, source, original, prior, body, changed, versions):
    left,right,index = context
    previous, = native.Parser(prior.decode('utf-8-sig')).documents()
    before, after = historical_types.resolve(index,source,left,right,changed,_wanted(previous),_wanted(body))
    _check_types(original,before,previous,left)
    verified = {item.owner for item in after.values()}
    for item in (*before.values(),*after.values()):
        key = item.owner
        prior_obj = left.state['objects'][key]
        current_obj = right.state['objects'][key]
        if (versions.get(key) != repository_metadata.wire_version(prior_obj['local'])
                or (key not in changed and (prior_obj['local'] != current_obj['local']
                    or left.state['entries'][key] != right.state['entries'][key]))):
            raise ValueError('Unverified historical type owner version')
    return after, verified, before, previous


def _providers(body, declarations, state, names, versions, oid, changed, *, indexed=None, wanted=None, resolved=None):
    """Prove type hints against the pinned declarations, never by name alone."""
    objects = state['objects']
    root = state['root_id']
    if wanted is None:
        wanted = _type_ids(body)
    atoms = native_identity.atoms(body)
    if (atoms & versions.keys()) - objects.keys():
        raise ValueError('Dependency absent from the current snapshot')
    keys = atoms & objects.keys()
    keys.update(k for k, item in objects.items() if item['parent_id'] == oid)
    keys.update((root, oid))
    types = {v:[item.owner] for v,item in (resolved or {}).items()}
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
    confirmed = {item.owner for item in (resolved or {}).values()}
    for key in keys - {root, oid} - confirmed:
        item = objects[key]
        if (key in changed or item['parent_id'] not in (root, oid)
                or versions.get(key) != repository_metadata.wire_version(item['local'])):
            raise ValueError('Dependency differs from the selected version')
    return keys


def render(config, record, obj, raw, previous, source, files, state, read, changed, *, end=None, type_owners=None, history=None):
    return _render(config, record, obj, raw, previous[3], previous[4], source, files, state, read,
                   changed, sections=previous[1], end=end, type_owners=type_owners, history=history)


def render_partial(config, record, obj, raw, names, versions, source, files, state, read, changed,
                   *, prior_body, type_owners, history=None):
    result = _render(config, record, obj, raw, names, versions, source, files, state, read, changed,
                     prior_body=prior_body, type_owners=type_owners, history=history)
    return result[0] if result else None


def _render(config, record, obj, raw, names, versions, source, files, state, read, changed,
            *, sections=None, prior_body=None, end=None, type_owners=None, history=None):
    """Return only the declaration and its validated inventory block. Never export context."""
    oid, kind, path = record['id'], record['kind'], record['path']
    root = state['root_id']
    if (kind not in _classes() or not available(config,obj,root)
            or obj['class_id'] != _classes()[kind]
            or oid not in versions or path not in files or root in changed):
        return None
    if history is None:
        runtime = metadata_structure.profile(kind)['runtime_name']
        if native_object_profiles.profiles()[runtime]['declaration_rows'] != 'both':
            return None
    original = frozen_bytes(source, path, files[path])
    # A later registration is irrelevant only if the root properties are identical
    # and every referenced body is available at the selected version.
    if history is None and end and versions.get(root) != end[0][4].get(root):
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
            if history is not None:
                raise ValueError("Historical declaration owner mismatch")
            return None
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        native_identity.common_identity(body, oid, title)
        hints = partial_cf.provider_paths(original) if history is None else ()
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        if history is not None:
            raise
        return None
    declarations = {(kind, title):original}
    indexed = {}
    wanted = None
    resolved = None
    if history is not None:
        if history[1].state is not state:
            raise ValueError('Foreign historical declaration state')
        prior = _owner(history,record,source,versions,raw,obj)
        if prior_body is not None and prior_body != prior:
            raise ValueError('Foreign previous declaration body')
        try:
            if kind=='Subsystem':
                updated = historical_subsystem.project(history,record,original,prior,raw,names)
                if updated is None:
                    return None
                _, node = export_xml.declaration(updated.decode('utf-8-sig'))
                return updated, _block(record,old,node,names,sections,body,state['platform'],prior)
            resolved, confirmed, previous_types, previous = _history(
                history, source, original, prior, body, changed, versions)
        except historical_types.Unavailable:
            return None
        prior_body = prior
        declarations = {}
        wanted = _wanted(body)
        # A receipt for an external stream alone does not change the child declaration.
        # Its stream is verified separately by the owner projection.
        prior_state = history[0].state
        changed = {key for key in changed if key not in prior_state['objects'] or key not in state['objects']
                   or prior_state['entries'][key] != state['entries'][key]
                   or any(prior_state['objects'][key][k] != state['objects'][key][k]
                          for k in ('local','parent_id','class_id'))}
    elif type_owners is not None:
        try:
            wanted = _type_ids(body)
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
        keys = _providers(body, declarations, state, names, versions, oid, changed, indexed=indexed, wanted=wanted, resolved=resolved)
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None

    if history is not None:
        left, right, _ = history
        for key in keys - {oid} - confirmed:
            if left.state['entries'][key] != state['entries'][key]:
                return None
        if raw == prior_body and previous_types == resolved and not (keys - {oid}) & changed:
            block = _block(record, old, old, names, sections, body, state['platform'], prior_body)
            return original, block

        if kind == 'DefinedType' and not obj['externals']:
            current, = native.Parser(raw.decode('utf-8-sig')).documents()
            updated = _defined(original, previous, current, previous_types, resolved)
            if updated is not None:
                _check_types(updated,resolved,body,right)
                _, node = export_xml.declaration(updated.decode('utf-8-sig'))
                return updated, _block(record, old, node, names, sections, body, state['platform'], prior_body)

    # The selected body may belong to an intermediate commit. Never substitute the end body.
    cached = {oid: (None, raw)}

    def fetch(key):
        if key not in cached:
            cached[key] = history[1].fragment_record(key) if history is not None else read(key)
            if history is not None and key in state['entries'] and digest(cached[key][1]) != state['entries'][key]:
                raise ValueError('Foreign historical dependency body')
        return cached[key]

    verified = set(keys)  # Initial providers were checked against this commit by _providers.

    def verify(ids):
        for key in ids - verified:
            if history is not None and left.state['entries'][key] != state['entries'][key]:
                raise partial_cf.ProjectionError('Unverified indirect historical dependency')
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
    if history is not None:
        _check_types(result[path], resolved, body, right)
        identity, updated = export_xml.declaration(result[path].decode('utf-8-sig'))
        if identity != (kind,oid,title):
            raise ValueError('Foreign converted declaration')
        block = _block(record, old, updated, names, sections, body, state['platform'], prior_body)
        return result[path], block
    try:
        _, updated = export_xml.declaration(result[path].decode('utf-8-sig'))
        block = _block(record, old, updated, names, sections, body, state['platform'], prior_body)
        return result[path], block
    except (IndexError, KeyError, TypeError, ET.ParseError, ValueError):
        return None


def document_owners(objects, owners):
    return all(objects[k]['class_id'] == _classes()['Document'] for k in owners)


def document_additions(config, source, index, left, right, owners, touched):
    """Project a stable set of document owners in the same receipt as the support list."""
    state = right.state
    root, platform = state['root_id'], state['platform']
    if (not config.get('ibcmd') or not platform.startswith('8.3.27.') or not owners
            or owners | {root} != set(touched) or left.state['entries'][root] != state['entries'][root]
            or not document_owners(state['objects'], owners)):
        return None
    layout = native_object_profiles.layout('Document', platform)
    dump = index.get('prior_dump')
    versions = dump[4] if dump else {oid:repository_metadata.wire_version(left.state['objects'][oid]['local'])
                                     for oid in owners}
    outputs = {}
    for oid in sorted(owners):
        definition = index['objects'][oid]['definition']
        if not definition or definition['kind'] != 'Document':
            raise ValueError('Missing historical document owner')
        record = dict(definition, id=oid)
        path, title = record['path'], record['name']
        old_xml = frozen_bytes(source,path,index['files'][path])
        identity, old = export_xml.declaration(old_xml.decode('utf-8-sig'))
        if identity != ('Document',oid,title):
            raise ValueError('Foreign historical document declaration')
        raw = historical_types.body_bytes(right,oid)
        prior = _owner((left,right,index),record,source,versions,raw,state['objects'][oid])
        before, = native.Parser(prior.decode('utf-8-sig')).documents()
        body, = native.Parser(raw.decode('utf-8-sig')).documents()
        plan = historical_attributes.compact(before, body, layout)
        if plan is None:
            return None
        section, _, fields, temporary = plan
        types = [historical_attributes.profile(field,section is not None,layout) for field in fields]
        wanted = set(types) - {None}
        _, resolved = historical_types.resolve(index,source,left,right,touched,wanted,wanted)
        for binding in resolved.values():
            if binding.kind != 'Enum' or binding.alias != 'cfg:EnumRef.'+binding.name or binding.owner in touched:
                raise ValueError('Unverified added document type')
        aliases = [resolved[t].alias if t else 'xs:boolean' for t in types]
        keys = {oid,root} | {item.owner for item in resolved.values()}

        def read(key):
            if key == oid:
                return None,temporary
            if key in keys:
                return None,historical_types.body_bytes(right,key)
            return right.fragment_record(key)

        image, _ = partial_cf.fragment_image(read,state['objects'],keys,set())
        files = convert_rows(config,platform,image,{oid:record},{path:oid})
        if files is None:
            raise ValueError('Incomplete addressed document export')
        xml = historical_attributes.insert(old_xml,files[path],plan,aliases)
        _, updated = export_xml.declaration(xml.decode('utf-8-sig'))
        names = dump[3] if dump else {oid:'Document.'+title}
        _block(record,old,updated,names,dump[1] if dump else None,body,platform,prior)
        outputs[path] = xml
    return outputs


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
