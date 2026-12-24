"""Compile a verified existing owner's property edit to one Config row."""
import re
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache as cache
from crs_tools.changes import compiled_metadata, partial_dependencies, partial_form_files, serialization_context
from crs_tools.compiler import export_xml, ibcmd_runtime, platform_export
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.exports import cf_projection, partial_baseline, partial_rows
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.formats import cf_records, native_metadata as native, xml_namespaces
from crs_tools.ibcmd import Driver
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.metadata.forms import native_form_reader
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage.frozen_inputs import frozen_bytes

_Q = export_xml.Q
_FORM = native_form_reader.Q
_PROPERTIES = {
    'Constant': {'FillChecking', 'Explanation'},
    'CommonForm': {'IncludeHelpInContents', 'UseStandardCommands'},
}
_LAYOUT = {
    'AutoCommandBar': {'Autofill'},
    'SpreadSheetDocumentField': {'Width', 'VerticalScrollBar', 'HorizontalScrollBar',
                                 'TitleLocation', 'Visible'},
    'Attribute': {'Title'},
}


def _parse(text):
    if '<!DOCTYPE' in text.upper():
        raise ValueError('Unsafe XML declaration')
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError('Malformed direct XML input') from exc


def _scope(raw, kind):
    """Split allowed values from the immutable XML structure, including owner identity."""
    root = _parse(raw.decode('utf-8-sig'))
    values = {}
    if kind == 'Form':
        if root.tag != _FORM+'Form':
            raise ValueError('Expected managed form')
        owners = [(node, _FORM, _LAYOUT[node.tag[len(_FORM):]]) for node in root.iter()
                  if node.tag.startswith(_FORM) and node.tag[len(_FORM):] in _LAYOUT]
        owners.append((root, _FORM, {'AutoTitle'}))
    else:
        props = root.find(_Q+kind+'/'+_Q+'Properties')
        if props is None:
            raise ValueError('Missing XML properties')
        owners = [(props, _Q, _PROPERTIES[kind] | {'Synonym', 'Comment', 'UseStandardCommands'})]
    for i, (owner, prefix, names) in enumerate(owners):
        for child in list(owner):
            name = child.tag.removeprefix(prefix)
            if child.tag != prefix+name or name not in names:
                continue
            if (i, name) in values:
                raise ValueError('Duplicate XML property: '+name)
            values[i, name] = ET.tostring(child).rstrip()
            owner.remove(child)
        if not (owner.text or '').strip():
            owner.text = None
        for child in owner:
            if not (child.tail or '').strip():
                child.tail = None
    return ET.tostring(root), values


def supports(kind, original, edited):
    before, old = _scope(original, kind)
    after, new = _scope(edited, kind)
    triggers = _PROPERTIES.get(kind) or set().union(*_LAYOUT.values())
    return before == after and any(key[1] in triggers and old.get(key) != new.get(key)
                                   for key in old.keys() | new.keys())


def _root(raw, root_id, definition):
    """Limit the compiler context only. Never take the generated root as an edit."""
    text = raw.decode('utf-8-sig')
    doc = _parse(text)
    if doc.tag != _Q+'MetaDataObject' or len(doc) != 1 or doc[0].get('uuid') != root_id:
        raise ValueError('Configuration differs from direct XML root')
    config = doc[0]
    children = config.find(_Q+'ChildObjects')
    if (config.tag != _Q+'Configuration' or children is None
            or config.find(_Q+'Properties/'+_Q+'ConfigurationExtensionPurpose') is not None):
        raise ValueError('Expected configuration registration')
    registered = [n for n in children if n.tag == _Q+definition['kind'] and n.text == definition['name']]
    if len(registered) != 1:
        raise ValueError('Missing or ambiguous XML registration')
    children[:] = registered
    for name in ('DefaultLanguage', 'DefaultRoles', 'ReportsVariantsStorage', 'DefaultReportForm',
                 'DefaultReportVariantForm', 'DefaultReportSettingsForm'):
        prop = config.find(_Q+'Properties/'+_Q+name)
        if prop is not None:
            prop.clear()
    return xml_namespaces.render(doc, text).encode('utf-8-sig')


def _read_row(folder, report, key):
    manifest = export_xml.read(folder/'rows.tsv').splitlines()
    if (report.get('failures') != 0 or report.get('failure_reasons') != {} or not manifest
            or Path(report.get('root') or '') != folder/'input'
            or Path(report.get('rows') or '') != folder/'stored'
            or manifest[0] != 'file_name\tfamily\tbytes\tblob_sha256\tplain_sha256'
            or report.get('produced_rows') != len(manifest)-1):
        raise ValueError('Incomplete direct XML compilation')
    rows = folder/'native'
    expected = set()
    selected = None
    budget = limits.ContextBudget(folder)
    total = 0
    for line in manifest[1:]:
        name, _, size, packed_hash, plain_hash = line.split('\t')
        path = rows/(name+'__part0.bin')
        if (not re.fullmatch('[a-z0-9._-]+', name) or path in expected
                or path.is_symlink() or not path.is_file() or path.stat().st_size != int(size)):
            raise ValueError('Invalid direct XML row: '+name)
        expected.add(path)
        budget.require(total+int(size), len(expected))
        packed = path.read_bytes()
        try:
            plain = native.inflate(packed)
        except zlib.error as exc:
            raise ValueError('Invalid compressed XML row: '+name) from exc
        total += len(plain)
        budget.require(total)
        if cache.digest(packed) != packed_hash.lower() or cache.digest(plain) != plain_hash.lower():
            raise ValueError('Direct XML row checksum mismatch: '+name)
        if name == key:
            selected = plain
    if not selected or expected != set(rows.iterdir()):
        raise ValueError('Unverified direct XML row inventory')
    return selected


def _unsupported_property(report, work, kind):
    if (not isinstance(report, dict) or report.get('root') != str(work/'input')
            or report.get('rows') != str(work/'stored') or report.get('errors') or 'ok' in report
            or report.get('failures') != 1 or report.get('stored_rows') != 1
            or report.get('multipart_rows') != [] or not isinstance(report.get('totals'), dict)
            or report['totals'].get('failed') != 1):
        return False
    reasons = report.get('failure_reasons')
    if not isinstance(reasons, dict) or len(reasons) != 1:
        return False
    reason, count = next(iter(reasons.items()))
    return isinstance(reason, str) and count == 1 and bool(re.fullmatch(
        re.escape(kind) + r' \| descriptor \| ' + re.escape(kind) +
        r'@V8_3_27: unrecognized XML property <\w+>', reason))


def _platform_record(driver, image, key, path, original, edited, root, platform):
    """Only import one existing property edit, then still require normal CRS readback."""
    work = driver.work
    source, result = work/'source.cf', work/'result.cf'
    image = cf_projection.scoped_members(image, platform, root=root)
    cf_records.write_cf(source, image)
    name = Path(path)
    if name.is_absolute() or '..' in name.parts or name.drive:
        raise ValueError('Unsafe platform XML path')
    with platform_export.database(source, work, platform_export.fallback_tool(),
                                  driver.timeout_seconds or 240) as config:
        for folder, expected in ((work/'before', original), (work/'after', edited)):
            folder.mkdir()
            config('export', ('export',), '--threads=2', str(folder))
            target = folder/name
            if target.resolve() != target or target.read_bytes() != expected:
                raise ValueError('Platform XML differs from the verified property edit')
            if folder.name == 'before':
                target.write_bytes(edited)
                config('import', ('import', 'files'), '--partial', '--base-dir='+str(folder), str(target))
        config('save', ('save',), str(result))
    after = cf_records.read_cf(result)
    if after.keys() != image.keys() or {k for k in image if after[k] != image[k]} - {'version','versions'} != {key}:
        raise ValueError('Platform changed unselected native records or omitted the requested change')
    if cf_versions.versions(after['versions']).keys() != cf_versions.versions(image['versions']).keys():
        raise ValueError('Platform changed CF version inventory')
    if after['version'] != image['version']:
        # A scoped 8.3.27 CF can carry a synthetic compatibility marker. Never
        # copy either temporary service record into the repository overlay.
        markers = [''.join(raw.decode('utf-8-sig').split()) for raw in
                   (image['version'], after['version'])]
        if markers[0] not in ('{{216,0,{1,0}}}', '{{216,0,{80327,0}}}') or markers[1] != '{{216,0,{80327,0}}}':
            raise ValueError('Platform changed CF compatibility mode')
    platform_export.converted('cf.import', 'unsupported_xml_property')
    return after[key]


def _compile(driver, data, definition, files, image, key, platform):
    work = driver.work
    inputs = dict(files)
    inputs['Configuration.xml'] = _root(inputs['Configuration.xml'], data['root_id'], definition)
    write_bootstrap_source(work/'input', inputs)
    stored = work/'stored'
    stored.mkdir()
    (stored/(key+'__part0.bin')).write_bytes(native.compress(image[key]))
    report = driver.execute('audit-empty-stage', work/'input', stored, '--platform', platform,
                            '--rows-out', work/'native', '--manifest', work/'rows.tsv',
                            '--output', work/'result.json', '--no-prompt')
    return _read_row(work, report, key)


def bind(current, state, data, image, folder, config, oid, key, files):
    """Prove the in-memory overlay against the addressed snapshot and original graph."""
    root, rows, objects = cache.inventory(current['context'])
    definition = data['objects'][oid]['definition']
    platform = state['platform']
    if (root != state['root_id'] or current['repository_version'] != state['repository_version']
            or current['repository_version_after'] != state['repository_version']
            or current['repository_id'] != state['repository_id'] or current['platform'] != platform
            or (config.get('repository') is not None and config['repository'] != current['repository'])):
        raise ValueError('Direct compilation source identity changed')
    if repository_metadata.revision(objects[oid][0]) != '5':
        return None
    if ibcmd_runtime.require(config['ibcmd']) != '0.0.14-alpha':
        return None
    partial_preparation.verify_source_owner(oid, rows[oid], data['objects'][oid])
    frames = {}
    for owner in (oid, root):
        if rows[owner] != state['objects'][owner]:
            raise ValueError('Direct compilation source version changed')
        frame = serialization_context.read(dict(snapshot=current['snapshots'][owner]), owner, context_objects=objects)
        compiled_metadata.validate_graph(frame, owner, objects, allow_bound_dependency=True)
        if native.inflate(frame.data) != image[owner]:
            raise ValueError('Current snapshot body differs from direct source')
        frames[owner] = frame
    frame = frames[oid]
    original = partial_baseline.metadata(folder/'xml'/definition['path'], oid,
                                         data['files'][definition['path']]['sha256'])
    owner = dict(id=oid, kind=definition['kind'], path=definition['path'], node=original)
    if (native.val(frame.metadata[9]) != definition['name'] or
            set(compiled_graph.features(owner)) != {native.val(v) for v in frame.metadata[13][1:]}):
        raise ValueError('Direct owner differs from frozen declaration')
    if native.val(frame.metadata[4]) != native.ZERO:
        compiled_metadata.verify_update_owner(frame, oid, objects, root, platform, image.__getitem__)
    for owner_key in data['objects'][oid]['entries']:
        if cache.digest(image[owner_key]) != state['entries'][owner_key]:
            raise ValueError('Direct source record changed: '+owner_key)
    request = dict(compiler=dict(backend='ibcmd', executable=config['ibcmd']),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    with Driver(request, base_free=True) as driver:
        try:
            record = _compile(driver, data, definition, files, image, key, platform)
        except CompilationRejected as error:
            if (not platform_export.fallback_tool() or error.codes
                    or not _unsupported_property(error.report, driver.work, definition['kind'])):
                raise
            path = definition['path'] if key == oid else definition['path'][:-4]+'/Ext/Form.xml'
            prior = frozen_bytes(folder/'xml', path, data['files'][path])
            record = _platform_record(driver, image, key, path, prior, files[path], root, platform)
        if record == image[key]:
            raise ValueError('Direct compilation omitted XML change')
        target = dict(image)
        target[key] = record
        partial_rows.verify_owner(driver, data, oid, target, files, image, platform)
    left, right = (native.Parser(values[oid].decode('utf-8-sig')).documents() for values in (image, target))
    for tree in (left, right):
        native_identity.common_identity(tree, oid, definition['name'])
    if compiled_metadata.guid_counts(left) != compiled_metadata.guid_counts(right):
        raise ValueError('Direct property edit changed object references')
    changed = {oid: {key}}
    if key != oid:
        path = definition['path'][:-4]+'/Ext/Form.xml'
        module = path[:-4]+'/Module.bsl'
        original_xml = frozen_bytes(folder/'xml', path, data['files'][path])
        partial_form_files.verify_layout_change(
            image[key], record, dict(kind=definition['kind'], path=path, module=module),
            original_xml, files[path], files.get(module, b''), direct_properties=True)
        review = dict(platform=platform, object_ids=[oid], submitted_files=partial_baseline.scan(folder/'submitted'))
        relations, _ = partial_dependencies.reconcile(
            dict(compilation_directory=str(folder)), review, data, state, objects, rows, frames, changed,
            None, folder, read_source=lambda names: {k:image[k] for k in names},
            read_target=lambda names: {k:target[k] for k in names},
            iter_source_bodies=lambda ids: ((i,image[i]) for i in ids))
        if set(relations) != {oid} or native.metadata_relations(relations[oid]) != native.metadata_relations(frame.metadata[14]):
            raise ValueError('Direct form edit changed reference graph')
    source = dict(id=oid, original=rows[oid]['original'], local=rows[oid]['local'],
                  snapshot_sha256=cache.digest(native.decode_storage(current['snapshots'][oid])),
                  body_sha256=cache.digest(image[oid]), target_body_sha256=cache.digest(target[oid]),
                  changed_records=[key])
    receipt = dict(schema=1, compiler='ibcmd-direct-xml', repository_id=state['repository_id'],
                   repository_version=state['repository_version'], platform=platform, sources=[source],
                   source_verified=True, reference_graph_verified=True, reference_graph_unchanged=True,
                   captured=False, committed=False)
    return partial_preparation.BoundOverlay({}, objects, frames, image, target, changed, receipt)
