"""Verify common-attribute form paths against compiled metadata and registration."""
from crs_tools.compiler import common_attribute_references
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_object_reader
from crs_tools.formats import xml_namespaces


MD = '{http://v8.1c.ru/8.3/MDClasses}'
XR = '{http://v8.1c.ru/8.3/xcf/readable}'
FORM = '{http://v8.1c.ru/8.3/xcf/logform}'
CLASS = metadata_identifiers.class_id('CommonAttribute')
USE = common_attribute_references.USE


def direct_paths(root, main):
    """Return direct members of this attribute, excluding its local columns."""
    alias = main.get('name')
    if not alias:
        return {}
    prefix = alias + '.'
    columns = {node.get('name') for node in main.findall(FORM + 'Columns/' + FORM + 'Column')}
    paths = [*root.iter(FORM + 'DataPath'), *main.findall(FORM + 'UseAlways/' + FORM + 'Field')]
    result = {}
    for node in paths:
        path = node.text or ''
        name = path.removeprefix(prefix)
        if path.startswith(prefix) and name and '.' not in name and name not in columns:
            result[path] = name
    return result


def candidate_names(xml):
    """Collect candidates for an addressed CF or bootstrap dependency closure."""
    root, _ = xml_namespaces.parse(xml)
    if root.tag != FORM + 'Form':
        return set()
    return {name for main in root.findall(FORM + 'Attributes/' + FORM + 'Attribute')
            if main.findtext(FORM + 'MainAttribute') == 'true' for name in direct_paths(root, main).values()}


def _native_attributes(raw):
    docs = s.Parser(raw.decode('utf-8-sig')).documents()
    descriptor = common_attribute_references.descriptor(docs)
    members = {owner:use for owner,(use,_) in common_attribute_references.composition(descriptor).items()}
    modes = [descriptor[position] for position in (5, 6, 12)]
    if not all(isinstance(node, s.Atom) and s.val(node) in ('0', '1') for node in modes):
        raise ValueError('Invalid native common attribute modes')
    return tuple(s.val(node) for node in modes), members


def records(index):
    inventory = getattr(index, 'inventory', None)
    if not isinstance(inventory, dict):
        return {}
    if not hasattr(index, '_common_form_attributes'):
        index._common_form_attributes = {oid: row for oid, row in inventory.items()
                                         if row['kind'] == 'CommonAttribute'}
    return index._common_form_attributes


def _descriptor(index, oid):
    if not hasattr(index, '_common_form_descriptors'):
        index._common_form_descriptors = {}
        index._common_form_registrations = {}
    if oid not in index._common_form_descriptors:
        facts = index.facts(oid)
        root = facts.parent_id
        if root not in index._common_form_registrations:
            record = index.inventory.get(root)
            if record is not None:
                if record['kind'] != 'Configuration' or record['parent_id'] != s.ZERO:
                    raise ValueError('Common attribute parent is not the configuration root')
            elif (index.context is None or root not in index.context
                    or s.val(index.context[root][0][2]) != metadata_identifiers.class_id('Configuration')
                    or s.val(index.context[root][0][3]) != s.ZERO):
                raise ValueError('Common attribute requires a verified configuration root')
            if root not in index.image:
                raise ValueError('Common attribute requires the native root body')
            body = s.Parser(index.image[root].decode('utf-8-sig')).documents()
            members = native_object_reader.stored_collections(body, 'Configuration').get(CLASS, ())
            index._common_form_registrations[root] = set(members)
        if facts.class_id != CLASS or oid not in index._common_form_registrations[root]:
            raise ValueError('Common attribute is absent from the native root collection')
        index._common_form_descriptors[oid] = _native_attributes(index.image[oid])
    return index._common_form_descriptors[oid]


def available(index, oid, owner):
    """Compare XML and CF availability for this exact owner."""
    native_modes, members = _descriptor(index, oid)
    props = index.inventory[oid]['node'].find(MD + 'Properties')
    separated = props.findtext(MD + 'DataSeparation')
    automatic = props.findtext(MD + 'AutoUse')
    mode = props.findtext(MD + 'SeparatedDataUse')
    declared_modes = ({'Separate': '0', 'DontUse': '1'}.get(separated),
                      {'Use': '0', 'DontUse': '1'}.get(automatic),
                      {'Independently': '0', 'IndependentlyAndSimultaneously': '1'}.get(mode))
    if declared_modes != native_modes:
        raise ValueError('Common attribute native modes differ from its XML declaration')
    owner_path = index.metadata_path(owner)
    rules = [node.findtext(XR + 'Use') for node in props.findall(MD + 'Content/' + XR + 'Item')
             if node.findtext(XR + 'Metadata') == owner_path]
    native_use = members.get(owner, '0')
    if len(rules) > 1 or native_use != USE.get(rules[0] if rules else 'Auto'):
        raise ValueError('Common attribute native content differs from its XML declaration')
    record = index.inventory[owner]
    kind = record['kind']
    if separated == 'Separate' and kind != 'ExchangePlan':
        if mode == 'Independently':
            return False
        if kind == 'DocumentJournal' and not record['node'].findall(MD + 'Properties/' + MD + 'RegisteredDocuments/*'):
            return False
    return kind != 'Enum' and (native_use == '1' or (native_use == '0' and automatic == 'Use'))


def declared_bindings(root, main, fields, index, owner):
    """Resolve direct XML members with a common-attribute fallback."""
    candidates = records(index)
    if not candidates or owner not in index.inventory:
        return {}
    result = {}
    for path, name in direct_paths(root, main).items():
        matches = [oid for oid, row in candidates.items() if row['name'] == name]
        if not matches:
            continue
        if fields is None:
            from crs_tools.changes import form_reference_paths
            fields = form_reference_paths.Resolver(index).fields(owner)
        if fields is not None and fields.resolves('Object.' + name):
            continue
        if len(matches) != 1 or not available(index, matches[0], owner):
            raise ValueError('Unavailable common attribute in form: ' + path)
        result[path] = ('{0,' + matches[0] + '}',)
    return result


def verify(bindings, form, type_id):
    if bindings and form is not None:
        missing = set(bindings.values()) - native_form_reader.bound_chains(form, {type_id})
        if missing:
            path = next(path for path, chain in bindings.items() if chain in missing)
            raise ValueError('Compiled form is missing a native common attribute binding: ' + path)


def verify_xml_paths(xml, form, index):
    """Check common paths even when a form is bound to a different object."""
    if not records(index):
        return
    from crs_tools.changes import form_attribute_types
    root, scopes = xml_namespaces.parse(xml)
    for main in root.findall(FORM + 'Attributes/' + FORM + 'Attribute'):
        if main.findtext(FORM + 'MainAttribute') != 'true':
            continue
        alias = form_attribute_types.single_reference_type(main.find(FORM + 'Type'), scopes)
        if alias in index.aliases:
            type_id, owner = index.aliases[alias]
            verify(declared_bindings(root, main, None, index, owner), form, type_id)


def binding_types(form, attributes):
    """Group exact common-attribute paths by their native main type UUID."""
    signatures = {('{0,' + oid + '}',): oid for oid in attributes}
    if not signatures:
        return {}
    result = {}
    for entry in native_form_reader.attribute_entries(form):
        if s.val(entry[10]) != '1':
            continue
        type_id = native_form_reader.single_reference_id(entry[5])
        if type_id is None:
            continue
        chains = native_form_reader.bound_chains(form, {type_id}) & signatures.keys()
        if chains:
            result[type_id] = {signatures[chain] for chain in chains}
    return result


def bound_links(form, index, *, check_availability=True, attributes=None):
    """Return common-attribute UUIDs from exact native main-attribute chains."""
    candidates = records(index)
    selected = candidates.keys() if attributes is None else candidates.keys() & attributes
    result = set()
    for type_id, bindings in binding_types(form, selected).items():
        owner = index.owner_for_generated(type_id)
        if owner is None:
            raise ValueError('Missing verified owner for a native common attribute binding')
        for oid in bindings:
            if check_availability:
                if not available(index, oid, owner):
                    raise ValueError('Unavailable native common attribute in form: ' + candidates[oid]['name'])
            else:
                _descriptor(index, oid)
            result.add(oid)
    return result


def changed_rules(before, after, attributes):
    """Select changes that can affect binding availability."""
    return {oid for oid in attributes if before[oid] != after[oid]
            and _native_attributes(before[oid]) != _native_attributes(after[oid])}


def retained_watchers(objects, attributes, excluded):
    """Locate candidate form streams using the repository dependency graph."""
    result = {}
    if not attributes:
        return result
    labels = metadata_identifiers.class_labels()
    for oid, docs in objects.items():
        if oid in excluded or not labels.get(s.val(docs[0][2]), '').endswith('Form'):
            continue
        related = attributes & s.metadata_relations(docs[0][14]).keys()
        if related:
            result[oid + '.0'] = related
    return result


def retained_owners(forms, watchers, objects, declaration):
    """Find participating type owners for a sparse dependency index."""
    result = set()
    for stream, attributes in watchers.items():
        header = objects[stream.partition('.')[0]][0]
        types = set(binding_types(native_form_reader.interface(forms[stream]), attributes))
        if not types:
            continue
        parent = s.val(header[3])
        related = [parent, *sorted(s.metadata_relations(header[14]).keys() - {parent})]
        for candidate in related:
            node = declaration(candidate)
            if node is None:
                continue
            matched = types & {entry.findtext(XR + 'TypeId') for entry in node.iter(XR + 'GeneratedType')}
            if matched:
                result.add(candidate)
                types.difference_update(matched)
                if not types:
                    break
    return result


def verify_retained(index, forms, watchers):
    for stream, attributes in watchers.items():
        if stream not in forms:
            raise ValueError('Missing native interface for a dependent form: ' + stream)
        form = native_form_reader.interface(forms[stream])
        bound_links(form, index, attributes=attributes)
