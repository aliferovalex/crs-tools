"""Compile whole graphical templates with verified legacy native values."""

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

import configuration_export
import graphical_template_export as scheme
import native_collections
import repository_cache
import resource_limits as limits
import native_export_recovery
import xml_namespaces
from native_storage_file import publish_new


SHAPE_CODES = {value: key for key, value in scheme.SHAPES.items()}
Q = configuration_export.Q


def project_xml(raw):
    """Make the submitted shape and group values readable by stock bootstrap."""
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Unsafe graphical template XML')
    root, scopes = xml_namespaces.parse(text)
    if root.tag != scheme.Q+'GraphicalSchema':
        raise ValueError('Expected whole graphical template XML')
    properties = []
    items = root.findall(scheme.Q+'Items/*')
    for item in items:
        if item.tag == scheme.Q+'Decoration':
            kind, tag, projected, accepted = 'Decoration', 'Shape', 'None', SHAPE_CODES
        elif item.tag == scheme.Q+'ConnectionLine':
            kind, tag, projected, accepted = 'ConnectionLine', 'GroupNumber', '0', ('1',)
        else:
            continue
        fields = item.findall(scheme.Q+'Properties/'+scheme.Q+tag)
        if not any(field.text in accepted for field in fields):
            continue
        names = item.findall(scheme.Q+'Properties/'+scheme.Q+'Name')
        identity = item.get('id', '')
        if (len(item.findall(scheme.Q+'Properties')) != 1 or len(fields) != 1
                or len(fields[0]) or fields[0].attrib or len(names) != 1 or len(names[0])
                or not identity.isdecimal()):
            raise ValueError('Invalid graphical template property owner')
        properties.append(scheme.Property(identity, names[0].text or '', kind, tag, projected, fields[0].text))
        fields[0].text = projected
    if not properties:
        return None
    ids = {item.get('id') for item in items}
    if len(root.findall(scheme.Q+'Items')) != 1 or None in ids or len(ids) != len(items):
        raise ValueError('Ambiguous graphical template item identity')
    return xml_namespaces.render(root, text, scopes).encode('utf-8'), properties


def restore_native(raw, properties):
    """Apply just the witnessed slots after verifying the compiler's projection."""
    layout = scheme.native_slots(raw)
    if layout is None:
        raise ValueError('Unsupported compiled graphical template layout')
    text, slots = layout
    patches = []
    for prop in properties:
        item = slots.get(prop.item_id)
        if item is None or item[:3] != (prop.item_name, prop.kind, prop.tag):
            raise ValueError('Compiled graphical template item identity differs')
        token = item[3]
        if scheme.scalar(token) != '0':
            raise ValueError('Compiled graphical template projected slot differs')
        value = SHAPE_CODES[prop.original] if prop.kind == 'Decoration' else prop.original
        patches.append((token.start, token.end, value))
    return native_collections.splice(raw, text, patches)


def inputs(source):
    """Bind staged graphical resources to declarations in the compiler input."""
    substitutions, expected = {}, {}
    for path in source.rglob('Template.xml'):
        if path.parent.name != 'Ext':
            continue
        owner_dir = path.parent.parent
        owner = owner_dir.with_name(owner_dir.name+'.xml')
        if not owner.is_file():
            continue
        raw = native_export_recovery.output_bytes(source, owner.relative_to(source).as_posix())
        if b'GraphicalSchema' not in raw:
            continue
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
            raise ValueError('Unsafe graphical template declaration')
        root = ET.fromstring(raw)
        if (root.tag != Q+'MetaDataObject' or len(root) != 1 or root[0].tag not in (Q+'Template', Q+'CommonTemplate')
                or root[0].findtext(Q+'Properties/'+Q+'TemplateType') != 'GraphicalSchema'):
            continue
        name = path.relative_to(source).as_posix()
        projected = project_xml(native_export_recovery.output_bytes(source, name))
        if projected is None:
            continue
        if root[0].findtext(Q+'Properties/'+Q+'Name') != owner_dir.name:
            raise ValueError('Graphical template declaration differs from its path')
        key = str(UUID(root[0].get('uuid', '')))+'.0'
        if key in expected:
            raise ValueError('Duplicate graphical template stream: '+key)
        substitutions[name], expected[key] = projected
    return substitutions, expected


def stage(source, directory, substitutions):
    """Build the private compiler tree, copying only changed files where possible."""
    directory.mkdir()
    space = limits.OutputSpace(directory, purpose='graphical template compiler input')
    for file in configuration_export.export_paths(source, exclude=('.ibcmd',)):
        relative = file.relative_to(source)
        destination = directory/relative
        destination.parent.mkdir(exist_ok=True, parents=True)
        if relative.as_posix() in substitutions:
            raw = substitutions[relative.as_posix()]
            space.consume(len(raw))
            destination.write_bytes(raw)
        else:
            try:
                os.link(file, destination)
            except OSError:
                space.consume(file.stat().st_size)
                shutil.copyfile(file, destination)


def bootstrap(execute, args):
    """Run stock bootstrap with staged values and publish a bound native image."""
    from ibcmd_backend import open_cf_records, replace_records

    source, output = Path(args[2]).resolve(), Path(args[3])
    substitutions, expected = inputs(source)
    if not expected:
        return None
    if output.exists() or output.is_symlink():
        raise ValueError('Graphical template compiler output already exists')
    with TemporaryDirectory(prefix='graphical-compile-', dir=output.parent) as temporary:
        folder = Path(temporary)
        staged = folder/'xml'
        candidate, result = folder/('stock'+output.suffix), folder/('bound'+output.suffix)
        stage(source, staged, substitutions)
        report = execute(*args[:2], staged, candidate, *args[4:])
        if (report.get('command') != 'bootstrap' or Path(report.get('source_dir', '')).resolve() != staged.resolve()
                or Path(report.get('output', '')).resolve() != candidate.resolve()):
            raise ValueError('Graphical template compilation report belongs to another source or output')
        updates = {}
        with open_cf_records(candidate, file_backed=True) as read:
            versions = repository_cache.versions(read('versions')[1])
            if not expected.keys() <= versions.keys():
                raise ValueError('Compiler omitted a graphical template stream version')
            for key, properties in expected.items():
                updates[key] = restore_native(read(key)[1], properties)
                versions[key] = str(uuid4())
        updates['versions'] = repository_cache.version_bytes(versions)
        replace_records(candidate, result, updates, file_backed=True)
        report['source_dir'] = str(source)
        report['output'] = str(output.resolve())
        report['publication']['bytes_written'] = result.stat().st_size
        publish_new(result, output)
    return report
