"""Compile a verified dynamic list settings storage assignment from whole XML."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional
from uuid import UUID, uuid4

from crs_tools.metadata import native_identity
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import platform_profiles
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.formats.native_storage_file import publish_new
from crs_tools.exports.root_prefix_projection import DYNAMIC_STORAGE, Q, RootExport, source_stamp
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


ROOT_XML = 'Configuration.xml'
STORAGE_CLASS = 'SettingsStorage'
INDEX = '.ibcmd/index.tsv'


@dataclass(frozen=True)
class IndexedRoot:
    root: str
    stamp: tuple
    base_line: str
    xml_digest: str
    masked_xml: bytes
    projection: Optional[RootExport]


def project_xml(path, *, include_empty=False):
    if not path.is_file():
        return None
    if path.is_symlink() or path.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Unsafe Configuration compiler input')
    return project_declaration(path.read_bytes(), include_empty=include_empty)


def project_declaration(raw, *, include_empty=False):
    if DYNAMIC_STORAGE.encode() not in raw:
        return None
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    tree, scopes = xml_namespaces.parse(text)
    fields = tree.findall(f'{Q}Configuration/{Q}Properties/{Q}{DYNAMIC_STORAGE}')
    if not fields:
        return None
    if len(fields) != 1 or fields[0].attrib or len(fields[0]):
        raise ValueError('Invalid Configuration '+DYNAMIC_STORAGE)
    reference = (fields[0].text or '').strip()
    if not reference and not include_empty:
        return None
    if tree.tag != Q+'MetaDataObject' or len(tree) != 1:
        raise ValueError('Invalid Configuration '+DYNAMIC_STORAGE+' declaration')
    root = str(UUID(tree[0].get('uuid', '')))
    if not reference:
        return root, None, raw
    category, _, name = reference.partition('.')
    if category != STORAGE_CLASS or not name.isidentifier():
        raise ValueError('Invalid Configuration '+DYNAMIC_STORAGE+' reference')
    fields[0].text = None
    return root, name, xml_namespaces.render(tree, text, scopes).encode('utf-8')


def retain_indexed_files(proof, target):
    """Keep the original exported bytes for unchanged declarations in a masked load."""
    if proof is None:
        return False
    if proof.projection is not None and proof.projection.dynamic_storage is not None:
        return True
    return bool(target and project_declaration(target))


def compiled_assignment(read, root, name, platform):
    """Resolve the target in the final compiled registry and return the checked slot."""
    from crs_tools.formats.cf_records import root_identity

    if str(root_identity(read('root')[1])) != root:
        raise ValueError('Compiler changed the Configuration UUID')
    original = read(root)[1]
    text = original.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    slot = reader.dynamic_list_settings_storage_field(documents, root, platform)
    if slot is None or native.val(slot) != native.ZERO:
        raise ValueError('Compiler did not produce the verified empty '+DYNAMIC_STORAGE+' slot')
    if name is None:
        return original, text, slot, native.ZERO
    classes = reader.stored_collections(documents, root, platform)
    registered = classes.get(metadata_identifiers.class_id(STORAGE_CLASS), ())
    targets = []
    for oid in registered:
        body = native.Parser(read(oid)[1].decode('utf-8-sig')).documents()
        common = native_identity.common_identity(body, oid)
        if native.val(common[2]) == name:
            targets.append(oid)
    if len(targets) != 1:
        raise ValueError('Dynamic list settings storage must be uniquely registered: '+name)
    return original, text, slot, targets[0]


def compiled_root(read, root, name, platform):
    original, text, slot, identity = compiled_assignment(read, root, name, platform)
    return splice(original, text, [(slot.start, slot.end, identity)])


def bootstrap(execute, args):
    """Apply the native assignment after bootstrap has proved the object identities."""
    from crs_tools.changes.graphical_template_compile import stage
    from crs_tools.formats.cf_records import open_cf_records, replace_records

    platform = str(args[args.index('--platform')+1])
    if not platform_profiles.legacy(platform):
        return None
    source, output = Path(args[2]).resolve(), Path(args[3])
    projection = project_xml(source/ROOT_XML)
    if projection is None:
        return None
    root, name, projected = projection
    if output.exists() or output.is_symlink():
        raise ValueError('Dynamic list settings compiler output already exists')
    with TemporaryDirectory(prefix='dynamic-settings-compile-', dir=output.parent) as temporary:
        folder = Path(temporary)
        staged = folder/'xml'
        stage(source, staged, {ROOT_XML: projected})
        candidate, result = folder/('stock'+output.suffix), folder/('bound'+output.suffix)
        report = execute(*args[:2], staged, candidate, *args[4:])
        if (report.get('command') != 'bootstrap' or Path(report.get('source_dir', '')).resolve() != staged.resolve()
                or Path(report.get('output', '')).resolve() != candidate.resolve()):
            raise ValueError('Dynamic list settings compilation belongs to another source or output')
        with open_cf_records(candidate, file_backed=True) as read:
            body = compiled_root(read, root, name, platform)
            versions = cf_versions.versions(read('versions')[1])
        if root not in versions:
            raise ValueError('Compiler omitted the Configuration version')
        versions[root] = str(uuid4())
        replace_records(candidate, result, {root: body, 'versions': cf_versions.version_bytes(versions)},
                        file_backed=True)
        report['source_dir'] = str(source)
        report['output'] = str(output.resolve())
        report['publication']['bytes_written'] = result.stat().st_size
        publish_new(result, output)
    return report


def indexed_source(source, directory, masked_xml, projection):
    """Remember the exact stock root XML and its index binding before staging."""
    directory = Path(directory)
    path, index = directory/ROOT_XML, directory/INDEX
    if any(item.is_symlink() or not item.is_file() or item.stat().st_size > limits.get('export_file_bytes')
           for item in (path, index)):
        return None
    submission = project_xml(path, include_empty=True)
    if submission is None:
        return None
    root = submission[0]
    original = path.read_bytes()
    digest = sha256(original).hexdigest()
    lines = index.read_text(encoding='utf-8').splitlines()
    if len(lines) < 4 or lines[0] != '# ibcmd-rs tree index 2' or not lines[1].startswith('base\t'):
        return None
    rows = [line.split('\t') for line in lines[4:] if line.endswith('\t'+ROOT_XML)]
    if len(rows) != 1 or len(rows[0]) != 4 or rows[0][:2] != [digest, root]:
        return None
    return IndexedRoot(root, source_stamp(source), lines[1], digest, masked_xml or original, projection)


def staged_index(directory, source, proof, base):
    """Change only the base digest and the previously checked root entry."""
    index = directory/INDEX
    if (source_stamp(source) != proof.stamp or index.is_symlink() or index.parent.is_symlink()
            or not index.is_file() or index.stat().st_size > limits.get('export_file_bytes')):
        raise ValueError('Dynamic list settings index source changed')
    lines = index.read_text(encoding='utf-8').splitlines()
    positions = [position for position, line in enumerate(lines) if line.endswith('\t'+ROOT_XML)]
    if len(lines) < 4 or lines[0] != '# ibcmd-rs tree index 2' or lines[1] != proof.base_line or len(positions) != 1:
        raise ValueError('Dynamic list settings index belongs to another export')
    position, = positions
    fields = lines[position].split('\t')
    if len(fields) != 4 or fields[:2] != [proof.xml_digest, proof.root]:
        raise ValueError('Dynamic list settings index root entry changed')
    lines[1] = 'base\t'+limits.file_digest(base) if base != source else proof.base_line
    lines[position] = f'{sha256(proof.masked_xml).hexdigest()}\t{proof.root}\t0.0\t{ROOT_XML}'
    return '\n'.join(lines)+'\n'


def indexed_load(execute, directory, output, source, platform, proof):
    """Load the original indexed changes against a private, masked source CF."""
    from crs_tools.changes.graphical_template_compile import stage
    from crs_tools.formats.cf_records import open_cf_records, replace_records
    from crs_tools.compiler.compiler_report import CompilationRejected, ExportMismatch

    if proof is None:
        return False
    directory, output, source = Path(directory), Path(output), Path(source)
    submitted = project_xml(directory/ROOT_XML, include_empty=True)
    if submitted is None:
        return False
    root, name, masked_xml = submitted
    prior = proof.projection
    if name is None and (prior is None or prior.dynamic_storage is None):
        return False
    if root != proof.root or output.exists() or output.is_symlink():
        raise ExportMismatch('Dynamic list settings indexed input has a different root or output')
    if xml_compare.file_equal(ROOT_XML, proof.masked_xml, masked_xml):
        masked_xml = proof.masked_xml
    with TemporaryDirectory(prefix='dynamic-settings-load-', dir=output.parent) as temporary:
        folder = Path(temporary)
        base = source
        if prior is not None:
            base = folder/'base.cf'
            replace_records(source, base, {root: prior.body}, file_backed=True)
        try:
            index = staged_index(directory, source, proof, base)
        except ValueError as error:
            raise ExportMismatch(str(error)) from error
        staged = folder/'xml'
        stage(directory, staged, {ROOT_XML: masked_xml})
        (staged/INDEX).parent.mkdir()
        (staged/INDEX).write_bytes(index.encode('utf-8'))
        candidate = folder/'stock.cf'
        unchanged = None
        try:
            report = execute('cf','load',staged,candidate,'--base',base,'--platform',platform)
        except CompilationRejected as error:
            if error.codes != {'no_changes'}:
                raise
            unchanged = error
            candidate = base
        else:
            paths = {'source_dir': staged, 'base': base, 'output': candidate}
            if (report.get('command') != 'load' or report.get('base_export') != 'index'
                    or any(Path(report.get(key,'')).resolve() != path.resolve() for key,path in paths.items())):
                raise ExportMismatch('Dynamic list settings indexed report belongs to another load')
        with open_cf_records(source, file_backed=True) as read:
            original = read(root)[1]
            old_versions = cf_versions.versions(read('versions')[1])
        try:
            with open_cf_records(candidate, file_backed=True) as read:
                body, text, slot, identity = compiled_assignment(read, root, name, platform)
                versions = cf_versions.versions(read('versions')[1])
        except (ValueError, KeyError) as error:
            raise ExportMismatch(str(error)) from error
        if root not in versions or root not in old_versions:
            raise ExportMismatch('Missing Configuration version in dynamic list settings load')
        if prior is not None and body == prior.body:
            text = original.decode('utf-8-sig')
            slot = reader.dynamic_list_settings_storage_field(native.Parser(text).documents(),root,platform)
            body = original
        final = splice(body,text,[(slot.start,slot.end,identity)])
        if final == original and unchanged is not None:
            raise unchanged
        versions[root] = old_versions[root] if final == original else str(uuid4())
        result = folder/'bound.cf'
        replace_records(candidate,result,{root:final,'versions': cf_versions.version_bytes(versions)},file_backed=True)
        publish_new(result,output)
    return True
