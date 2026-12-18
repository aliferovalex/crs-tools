"""Compile selected owner properties while retaining other native fields."""

from crs_tools.storage.frozen_inputs import frozen_bytes
from dataclasses import dataclass
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.changes.bootstrap_ancestors import root_context_inputs
from crs_tools.repository import cf_versions

from crs_tools.exports import export_coverage
from crs_tools.exports import legacy_exchange_plan_export
from crs_tools.metadata.forms import native_form_profiles
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_metadata import splice
from crs_tools.exports import owner_declaration_export as presentations
from crs_tools.compiler import owner_type_links
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


COMPILER = 'ibcmd-owner-presentations'
Q = export_coverage.Q
SUPPORTED_KINDS = frozenset((*presentations.PROFILES, 'ExchangePlan', 'DataProcessor'))
SCALAR = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|[+-]?[0-9]+')


@dataclass(frozen=True)
class Edit:
    oid: str
    kind: str
    name: str
    path: str
    fields: dict
    compiler_xml: bytes


def xml_owners(owner, ancestors=()):
    kind = owner.tag.removeprefix(Q)
    properties = owner.find(Q+'Properties')
    if properties is None:
        raise ValueError('Missing owner declaration properties')
    location = (*ancestors, (kind, owner.get('uuid'), properties.findtext(Q+'Name')))
    if not ancestors and kind == 'ExchangePlan':
        names, children = ('Comment', 'Synonym', *presentations.PRESENTATIONS), ()
    elif not ancestors and kind == 'DataProcessor':
        names, children = ('Comment',), ()
    elif not ancestors:
        names, children = ('Synonym', *presentations.PRESENTATIONS), ('Attribute', 'TabularSection')
    elif kind == 'Attribute':
        names, children = (*presentations.ATTRIBUTE_FIELDS, owner_type_links.PROPERTY), ()
    else:
        names, children = presentations.SECTION_FIELDS, ('Attribute',)
    yield location, owner, properties, names
    for child_kind in children:
        for child in owner.findall(Q+'ChildObjects/'+Q+child_kind):
            yield from xml_owners(child, location)


def xml_fields(owners):
    result = {}
    for location, _, props, names in owners:
        for name in names:
            nodes = props.findall(Q+name)
            key = location, name
            if len(nodes) > 1 or key in result:
                raise ValueError('Ambiguous owner declaration field')
            node = nodes[0] if nodes else None
            if name == 'Comment':
                if node is not None and (len(node) or node.attrib):
                    raise ValueError('Invalid native owner comment')
                values = (node.text or '') if node is not None else ''
            elif name == owner_type_links.PROPERTY:
                values = owner_type_links.xml_value(node)
            else:
                values = presentations.xml_pairs(node) if node is not None else ()
            result[key] = (props, node, values)
    return result


def masked_xml(root, text, scopes, fields, edits):
    saved = {}
    for key in edits:
        props, node, _ = fields[key]
        if node is not None:
            saved.setdefault(props, list(props))
            props.remove(node)
    result = xml_namespaces.render(root, text, scopes).encode('utf-8')
    for props, children in saved.items():
        props[:] = children
    return result


def compiler_source(root, text, scopes, owners, edits):
    locations = {location for location, _ in edits}
    locations.update(target.target for (_, name), (_, target) in edits.items()
                     if name == owner_type_links.PROPERTY and target.target)
    required = {location[:size] for location in locations for size in range(1, len(location)+1)}
    selected = {node for location, node, _, _ in owners if location in required}
    for location, node, props, _ in owners:
        if location not in required:
            continue
        props[:] = [prop for prop in props if (location, prop.tag.removeprefix(Q)) in edits
                    or prop.tag == Q+'Name' or not prop.attrib and not len(prop) and SCALAR.fullmatch(prop.text or '')]
        nested = node.find(Q+'ChildObjects')
        if nested is not None:
            nested[:] = [child for child in nested if child in selected]
        if node.tag == Q+'Attribute':
            field_type = ET.SubElement(props, Q+'Type')
            ET.SubElement(field_type, presentations.CORE+'Type').text = 'xs:string'
            field_type.set('xmlns:xs', 'http://www.w3.org/2001/XMLSchema')
    return xml_namespaces.render(root, text, scopes).encode('utf-8')


def plan(oid, definition, before, after):
    kind = definition['kind']
    if kind not in SUPPORTED_KINDS:
        return None
    name, path = definition['name'], definition['path']
    old_text, new_text = (raw.decode('utf-8-sig') for raw in (before, after))
    old, old_scopes = xml_namespaces.parse(old_text)
    new, new_scopes = xml_namespaces.parse(new_text)
    try:
        old_owner = export_coverage.declaration_node(old, oid, kind, name)
        new_owner = export_coverage.declaration_node(new, oid, kind, name)
        old_fields = xml_fields(xml_owners(old_owner))
        new_owners = tuple(xml_owners(new_owner))
        new_fields = xml_fields(new_owners)
    except ValueError:
        return None
    if old_fields.keys() != new_fields.keys():
        return None
    edits = {key: (row[2], new_fields[key][2]) for key, row in old_fields.items() if row[2] != new_fields[key][2]}
    if not edits:
        return None
    links = {key for key in edits if key[1] == owner_type_links.PROPERTY}
    has_repeat = any(len(presentations.first_entries(items)) != len(items)
                     for fields in (old_fields, new_fields) for (_, name), (_, _, items) in fields.items()
                     if name not in (owner_type_links.PROPERTY, 'Comment'))
    if not (kind in ('ExchangePlan', 'DataProcessor') or links or has_repeat or presentations.needs_whole_owner(old_owner)
            or presentations.needs_whole_owner(new_owner)):
        return None
    left = masked_xml(old, old_text, old_scopes, old_fields, edits)
    right = masked_xml(new, new_text, new_scopes, new_fields, edits)
    if not xml_compare.file_equal(path, left, right):
        return None
    if links:
        attributes = {}
        for location, node, _, _ in new_owners:
            if node.tag != Q+'Attribute' or not all(child_name and child_name.isidentifier() for _, _, child_name in location):
                continue
            reference = '.'.join(part for child_kind, _, child_name in location for part in (child_kind, child_name))
            if reference in attributes:
                return None
            attributes[reference] = location
        for key in links:
            before_link, after_link = edits[key]
            try:
                edits[key] = (owner_type_links.local_link(before_link, attributes), owner_type_links.local_link(after_link, attributes))
            except ValueError:
                return None
    return Edit(oid, kind, name, path, edits, compiler_source(new, new_text, new_scopes, new_owners, edits))


def workspace_plan(data, frozen, owners, expected):
    edits = {}
    for oid in owners:
        definition = data['objects'][oid]['definition']
        if definition is None or definition['kind'] not in SUPPORTED_KINDS:
            return {}
        path = definition['path']
        if path not in expected:
            return {}
        original = frozen_bytes(frozen, path, data['files'][path])
        edit = plan(oid, definition, original, expected[path])
        if edit is None:
            return {}
        edits[oid] = edit
    return edits


def selected_slots(text, edit, *, compiling=False):
    if edit.kind == 'ExchangePlan':
        available = legacy_exchange_plan_export.owner_fields(text, edit.oid, allow_current=compiling)
    elif edit.kind == 'DataProcessor':
        documents = native.Parser(text).documents()
        if len(documents) != 1:
            raise ValueError('Unsupported native declaration for property edit')
        common = native_form_profiles.owner_common(documents[0], edit.kind)
        identity = presentations.inline_identity(common, edit.kind)
        available = (((identity,), {'Comment': common[4]}),)
    else:
        owner = presentations.owner_parts(text, edit.oid, edit.kind)
        if owner is None or native.val(owner[2][2]) != edit.name:
            raise ValueError('Unsupported native declaration for property edit')
        available = presentations.native_fields(owner, edit.oid, edit.kind)
    slots, locations = {}, set()
    for location, fields in available:
        if location in locations:
            raise ValueError('Ambiguous native declaration identity')
        locations.add(location)
        for name, value in fields.items():
            key = location, name
            if key in edit.fields:
                if key in slots:
                    raise ValueError('Ambiguous native owner field')
                slots[key] = value
    if slots.keys() != edit.fields.keys():
        raise ValueError('Missing native owner field')
    required = {link.target for (_, name), links in edit.fields.items() if name == owner_type_links.PROPERTY
                for link in (links[1:] if compiling else links) if link.target}
    if not required <= locations:
        raise ValueError('Missing native type link destination')
    return slots


def supported(source, edit):
    try:
        slots = selected_slots(source.decode('utf-8-sig'), edit)
        return all(matches_field(key[1], slots[key], original) for key, (original, _) in edit.fields.items())
    except ValueError:
        return False


def matches_field(name, slot, expected):
    if name == 'Comment':
        return isinstance(slot, native.Atom) and slot.quoted and slot.value == expected
    if name == owner_type_links.PROPERTY:
        return owner_type_links.native_value(slot) == expected.native_value()
    return presentations.pairs(slot) == expected


def transplant(source, compiled, edit):
    text = source.decode('utf-8-sig')
    old = selected_slots(text, edit)
    new = selected_slots(compiled.decode('utf-8-sig'), edit, compiling=True)
    replacements = []
    for key, (original, target) in edit.fields.items():
        if not matches_field(key[1], old[key], original) or not matches_field(key[1], new[key], target):
            raise ValueError('Native owner fields differ from whole declarations')
        replacements.append((old[key].start, old[key].end, native.render(new[key])))
    return splice(source, text, replacements)


def verify(source, target, edit):
    if transplant(source, target, edit) != target:
        raise ValueError('Owner property compilation changed other native fields')


def compile_records(compiler, data, platform, source, edits):
    from crs_tools.formats import cf_records
    from crs_tools.exports.export_snapshot import write_bootstrap_source

    root = data['root_id']
    _, files = root_context_inputs(data, source[root], platform, {}, with_dependencies=False)
    configuration = ET.fromstring(files['Configuration.xml'])
    children = configuration[0].find(Q+'ChildObjects')
    for edit in sorted(edits.values(), key=lambda row: row.path):
        ET.SubElement(children, Q+edit.kind).text = edit.name
        files[edit.path] = edit.compiler_xml
    files['Configuration.xml'] = ET.tostring(configuration, encoding='utf-8', xml_declaration=True)
    with TemporaryDirectory(prefix='owner-presentations-', dir=compiler.work) as temporary:
        directory, candidate = Path(temporary)/'source', Path(temporary)/'owner.cf'
        write_bootstrap_source(directory, files)
        compiler.execute('cf','bootstrap',directory,candidate,'--platform',platform,'--base-free')
        compiled = cf_records.read_records(candidate, set(edits) | {'versions'})
    updates = {oid: transplant(source[oid], compiled[oid], edit) for oid, edit in edits.items()}
    return updates, cf_versions.versions(compiled['versions'])


def compile_cf(compiler, data, platform, source, output, entries, edits):
    from crs_tools.formats import cf_records

    original = cf_records.read_records(source, set(edits) | {data['root_id'], 'versions'}, expected_names=entries)
    updates, versions = compile_records(compiler, data, platform, original, edits)
    updates['versions'] = cf_versions.updated_record_versions(original['versions'],
        cf_versions.version_bytes(versions), updates)
    cf_records.replace_records(source, output, updates, expected_source=entries, file_backed=True)
