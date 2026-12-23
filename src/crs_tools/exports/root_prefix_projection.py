"""Project verified Configuration fields at the ibcmd export boundary."""

from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_collections
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import platform_profiles
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


PROPERTY = 'NamePrefix'
INTERFACE_MODE = 'InterfaceCompatibilityMode'
DYNAMIC_STORAGE = 'DynamicListsUserSettingsStorage'
Q = '{http://v8.1c.ru/8.3/MDClasses}'


@dataclass(frozen=True)
class RootExport:
    root: str
    prefix: str
    dynamic_storage: Optional[str]
    packed_size: int
    body: bytes
    stamp: tuple


def fields(body, root, platform):
    text = body.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    reader.structural_common_properties(documents, root, platform)
    properties = reader.reference_properties(documents, root, platform)
    prefix = properties[reader.PROPERTY_SLOTS[PROPERTY]]
    compiler = properties[reader.COMPILER_NAME_PREFIX_SLOT]
    if not all(isinstance(node, native.Atom) and node.quoted for node in (prefix, compiler)):
        raise ValueError('Unsupported native Configuration NamePrefix fields')
    return text, prefix, compiler


def export_body(source, platform):
    """Return one temporary root body for all verified export adjustments."""
    from crs_tools.formats.cf_records import open_cf_records, root_identity

    if not platform_profiles.legacy(platform) or not Path(source).is_file():
        return None
    stamp = source_stamp(source)
    with ExitStack() as stack:
        try:
            read = stack.enter_context(open_cf_records(source, file_backed=True))
            root = str(root_identity(read('root')[1]))
            packed, body = read(root)
            text, prefix, compiler = fields(body, root, platform)
        except (ValueError, KeyError, IndexError):
            # The compiler still owns diagnostics for other root layouts.
            return None
        edits = []
        if native.val(prefix) or native.val(compiler):
            edits.extend((native_collections.scalar_edit(compiler, prefix, text),
                          (prefix.start, prefix.end, '""')))
        documents = native.Parser(text).documents()
        dynamic = reader.dynamic_list_settings_storage_field(documents, root, platform)
        assignment = None
        if dynamic is not None and native.val(dynamic) != native.ZERO:
            oid = native.val(dynamic).lower()
            assignment = storage_reference(read, documents, root, oid, platform)
            edits.append((dynamic.start, dynamic.end, native.ZERO))
    if not edits:
        return None
    return RootExport(root, native.val(prefix), assignment, len(packed), splice(body, text, edits), stamp)


def storage_reference(read, documents, root, oid, platform):
    from crs_tools.metadata.native_identity import common_identity
    from crs_tools.metadata.metadata_identifiers import class_id

    collections = reader.stored_collections(documents, root, platform)
    if oid not in collections.get(class_id('SettingsStorage'), ()):
        raise ValueError('DynamicListsUserSettingsStorage is outside the native SettingsStorage collection')
    try:
        body = read(oid)[1]
    except KeyError:
        raise ValueError('Missing native DynamicListsUserSettingsStorage declaration') from None
    target = native.Parser(body.decode('utf-8-sig')).documents()
    common = common_identity(target, oid)
    label = native.val(common[2])
    if not label.isidentifier():
        raise ValueError('Invalid native settings storage name')
    return 'SettingsStorage.' + label


def source_stamp(source):
    observed = Path(source).stat()
    return observed.st_size, observed.st_mtime_ns, observed.st_ino


def xml_value(raw, root):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    document = ET.fromstring(text)
    if (document.tag != Q+'MetaDataObject' or len(document) != 1
            or document[0].tag != Q+'Configuration' or document[0].get('uuid', '').lower() != root):
        raise ValueError('Configuration NamePrefix belongs to a different root UUID')
    nodes = document[0].findall(Q+'Properties/'+Q+PROPERTY)
    if len(nodes) > 1 or any(len(node) for node in nodes):
        raise ValueError('Configuration NamePrefix must contain one text value')
    return (nodes[0].text or '') if nodes else ''


def project_interface(body, root, platform):
    """Project only the Designer-confirmed v76 pair for a scoped CF declaration."""
    text = body.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    field = reader.version85_interface_field(documents, root, platform)
    if field is None:
        return None
    return splice(body, text, [(field.start, field.end, '3')])


def restore_property(raw, root, name, temporary, expected):
    text = raw.decode('utf-8-sig')
    tree, scopes = xml_namespaces.parse(text)
    fields = tree.findall(f'{Q}Configuration[@uuid="{root}"]/{Q}Properties/{Q}{name}')
    if (len(fields) != 1 or fields[0].attrib or len(fields[0])
            or (fields[0].text or '').strip() != temporary):
        raise ValueError('Unexpected temporary Configuration property: ' + name)
    fields[0].text = expected
    return xml_namespaces.render(tree, text, scopes).encode('utf-8')


def bind_export(report, source, projection, directory, proof, *, indexed):
    """Verify the root output and rebind the index to the original native CF."""
    directory = Path(directory).resolve()
    if (report.get('command') != 'export'
            or Path(report.get('input', '')).resolve() != projection.resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Configuration export belongs to another CF or directory')
    root = proof.root
    entries = report['export']['storage']['entries']
    rows = [row for row in entries if row['logical_key'] == root]
    if len(rows) != 1 or rows[0]['logical_name'] != root or rows[0]['part_count'] != 1:
        raise ValueError('Configuration export changed the native root identity')
    row = rows[0]
    declaration = directory/'Configuration.xml'
    replacement = None
    if row['disposition'] == 'supported':
        if (row['outputs'] != [declaration.name] or declaration.is_symlink() or not declaration.is_file()
                or declaration.stat().st_size > limits.get('export_file_bytes')):
            raise ValueError('Invalid temporary Configuration export')
        original = declaration.read_bytes()
        if xml_value(original, root) != reader.normalize_text_property(proof.prefix):
            raise ValueError('Exported Configuration NamePrefix differs from the native root')
        if proof.dynamic_storage is not None:
            replacement = restore_property(original, root, DYNAMIC_STORAGE, '', proof.dynamic_storage)
    elif row['outputs'] or declaration.exists():
        raise ValueError('Configuration export returned an ambiguous root declaration')
    if indexed:
        index = directory/'.ibcmd/index.tsv'
        if (index.is_symlink() or index.parent.is_symlink() or not index.is_file()
                or index.stat().st_size > limits.get('export_file_bytes')):
            raise ValueError('Missing or invalid Configuration export index')
        if replacement is None:
            lines = index.read_text(encoding='utf-8').splitlines(keepends=True)
            if len(lines) < 2 or lines[1].rstrip() != 'base\t'+limits.file_digest(projection):
                raise ValueError('Configuration export index belongs to another projected CF')
        else:
            from crs_tools.exports.calculation_form_export import replace_index

            _, updated = replace_index(directory, projection, {declaration.name: (root, original, replacement)})
            lines = updated.splitlines(keepends=True)
            for position, line in enumerate(lines):
                fields = line.rstrip('\r\n').split('\t')
                if len(fields) == 4 and fields[1] == root and fields[3] == declaration.name:
                    fields[2] = '0.0'
                    lines[position] = '\t'.join(fields)+'\n'
        lines[1] = 'base\t'+limits.file_digest(source)+'\n'
        index.write_bytes(''.join(lines).encode('utf-8'))
    if replacement is not None:
        declaration.write_bytes(replacement)
    row['packed_bytes'] = proof.packed_size
    report['input'] = str(Path(source).resolve())
    return original if replacement is not None else None


def restore_body(before, candidate, root, platform, expected):
    """Map a verified compiled value back to the real layout and retain the other slot."""
    if not platform_profiles.legacy(platform):
        return candidate
    old_text, old_prefix, old_compiler = fields(before, root, platform)
    if not (native.val(old_prefix) or expected):
        return candidate
    text, prefix, compiler = fields(candidate, root, platform)
    normalize = reader.normalize_text_property
    edits = []
    if normalize(native.val(prefix)) != expected:
        if (normalize(native.val(compiler)) != expected
                or native.val(prefix) and native.val(compiler) == native.val(old_compiler)):
            raise ValueError('Compiler did not produce the requested Configuration NamePrefix')
        edits.append(native_collections.scalar_edit(prefix, compiler, text))
    edits.append(native_collections.scalar_edit(compiler, old_compiler, old_text))
    return splice(candidate, text, edits)


def restore_xml_body(before, candidate, root, platform, declaration):
    if not platform_profiles.legacy(platform):
        return candidate
    return restore_body(before, candidate, root, platform, xml_value(declaration, root))
