"""Check headers of external data source owners independently of form compilation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.changes import xml_metadata_references

from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.formats.native_metadata import splice
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import native_identity
from crs_tools.repository import cf_versions


EDITABLE_KINDS = frozenset(('Table', 'Cube', 'DimensionTable'))
BODY_KINDS = EDITABLE_KINDS|{'ExternalDataSource'}
CREATION_OWNERS = {
    'ExternalDataSource': 'Configuration',
    'Cube': 'ExternalDataSource',
    'Table': 'ExternalDataSource',
    'DimensionTable': 'Cube',
}
DEFAULT_FORM_FIELDS = frozenset(('DefaultObjectForm', 'DefaultRecordForm', 'DefaultListForm', 'DefaultChoiceForm'))
EXTERNAL_OWNER_PATHS = {
    ('ExternalDataSources', 'Tables'): ('ExternalDataSource', 'Table'),
    ('ExternalDataSources', 'Cubes'): ('ExternalDataSource', 'Cube'),
    ('ExternalDataSources', 'Cubes', 'DimensionTables'): ('ExternalDataSource', 'Cube', 'DimensionTable'),
}

HEADER_PROPERTIES = {'Name': 2, 'Synonym': 3, 'Comment': 4}


def owner_xml(raw, *, rename=False, retained_defaults=()):
    """Compare registrations and the supported header fields independently."""
    text = raw.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    owner = root[0]
    children = owner.find(Q+'ChildObjects')
    names = []
    if children is not None:
        names = [child.text for child in children.findall(Q+'Form')]
        children[:] = [child for child in children if child.tag != Q+'Form']
    properties = owner.find(Q+'Properties')
    for name in retained_defaults:
        properties.remove(properties.find(Q+name))
    values = {}
    for name in HEADER_PROPERTIES:
        if name == 'Name' and not rename:
            continue
        nodes = properties.findall(Q+name)
        if len(nodes) > 1:
            raise ValueError('Duplicate external owner header property: '+name)
        if not nodes:
            continue
        node, = nodes
        if name == 'Synonym':
            q = '{'+xml_namespaces.CORE+'}'
            values[name] = [[item.findtext(q+'lang'), item.findtext(q+'content') or '']
                            for item in node.findall(q+'item')]
        else:
            values[name] = node.text or ''
        properties.remove(node)
    return xml_namespaces.render(root, text, scopes).encode(), names, values


def header_value(name, node):
    def quoted(value):
        if not isinstance(value, native.Atom) or not value.quoted:
            raise ValueError('Invalid native external owner header text')
        return native.val(value).replace('\r\n', '\n').replace('\r', '\n')

    if name != 'Synonym':
        return quoted(node)
    if not isinstance(node, list) or not node or not isinstance(node[0], native.Atom) or node[0].quoted:
        raise ValueError('Invalid native external owner synonyms')
    if len(node) % 2 != 1 or native.val(node[0]) != str((len(node)-1)//2):
        raise ValueError('Invalid native external owner synonym count')
    return [[quoted(lang), quoted(text)] for lang, text in zip(node[1::2], node[2::2])]


def bind_owner_patch(projected, compiled, owner, changes):
    """Take only the selected compiler-written header values."""
    if not changes:
        if projected != compiled:
            raise ValueError('External form registrations changed other native owner bytes: '+owner)
        return projected
    before = projected.decode('utf-8-sig')
    after = compiled.decode('utf-8-sig')
    source = native_identity.common_identity(native.Parser(before).documents(), owner)
    target = native_identity.common_identity(native.Parser(after).documents(), owner)
    restore = []
    selected = []
    for name, slot in HEADER_PROPERTIES.items():
        old, new = source[slot], target[slot]
        expected = changes[name] if name in changes else header_value(name, old)
        if header_value(name, new) != expected:
            raise ValueError('Compiled external owner header differs from the intended '+name+': '+owner)
        restore.append((new.start, new.end, before[old.start:old.end]))
        if name in changes:
            selected.append((old.start, old.end, after[new.start:new.end]))
    if splice(compiled, after, restore) != projected:
        raise ValueError('Compiler changed other native external owner bytes: '+owner)
    return splice(projected, before, selected)


def overlay_headers(compiler, platform, fragment, files, settings):
    """Compile selected headers and prove that every other native byte survived."""
    from crs_tools.formats import cf_records

    edits = {oid: ('--metadata-xml', oid+'.xml') for oid in settings}
    with TemporaryDirectory(prefix='external-owner-edits-',dir=compiler.work) as temporary:
        stage = Path(temporary)
        for oid, (_, name) in edits.items():
            (stage/name).write_bytes(files[settings[oid]['path']])
        base = stage/'projected.cf'
        compiled = stage/'compiled.cf'
        cf_records.write_fragment(base, fragment)
        if not compiler.overlay_records(stage, base, compiled, platform, edits):
            raise ValueError('Compiler cannot address every changed external owner')
        patched = cf_records.read_records(compiled, edits.keys() | {'versions'})
    built = cf_versions.versions(patched['versions'])
    return ({oid: bind_owner_patch(fragment[oid], patched[oid], oid, settings[oid]['properties']) for oid in edits},
            {oid: built[oid] for oid in edits})


def default_form_names(path, raw, *, include_empty=False):
    """Resolve typed default form references against the full external owner path."""
    parts = path.split('/')
    owners = EXTERNAL_OWNER_PATHS.get(tuple(parts[::2]))
    if owners is None or len(parts) != len(owners)*2 or not parts[-1].endswith('.xml'):
        return {}
    parts[-1] = parts[-1].removesuffix('.xml')
    prefix = '.'.join(f'{kind}.{name}' for kind,name in zip(owners,parts[1::2]))+'.Form.'
    kind = owners[-1]
    properties = ET.fromstring(raw).find(f'{Q}{kind}/{Q}Properties')
    if properties is None or properties.findtext(Q+'Name') != parts[-1]:
        return {}
    selectors = {}
    for rule in xml_metadata_references.schema()['classes'][kind]:
        field_path = rule['path']
        if rule['kind'] != 'MDObjectRef' or len(field_path) != 2 or field_path[0] != Q+'Properties':
            continue
        name = field_path[1].removeprefix(Q)
        if name not in DEFAULT_FORM_FIELDS:
            continue
        nodes = properties.findall(Q+name)
        if len(nodes) != 1:
            continue
        node, = nodes
        value = node.text or ''
        if node.attrib or len(node):
            continue
        if not value and include_empty:
            selectors[name] = None
        if not value.startswith(prefix):
            continue
        form = value.removeprefix(prefix)
        if form and '.' not in form:
            selectors[name] = form
    return selectors


def default_form_rebindings(source, target, files, new, removed):
    """Resolve the old and new UUIDs for each retained named default form."""

    retired = {(source[oid]['parent_id'], definition['path']):oid for oid in removed
               if (definition := source[oid]['definition']) and definition['kind'] == 'Form'}
    result = {}
    for oid in new:
        row = target[oid]
        parent, definition = row['parent_id'], row['definition']
        if not definition or definition['kind'] != 'Form':
            continue
        former = retired.get((parent, definition['path']))
        if former is None:
            continue
        previous = source[parent]['definition']
        current = target[parent]['definition']
        if not current or current != previous or current['kind'] not in EDITABLE_KINDS:
            continue
        path = current['path']
        if path in files:
            for role,name in default_form_names(path,files[path]).items():
                if definition['name']==name:
                    result.setdefault(parent,{})[role] = former,oid
    return result
