"""Compile one existing BSL module from a verified addressed snapshot.

ibcmd owns the BSL representation. A temporary CF fragment contains just that
stream and a versions table; it is never treated as a complete configuration.
No repository calls, source edits, captures or commit transport live here.
"""
import copy
import hashlib
import io
from pathlib import PurePosixPath
import re
import uuid

import cf_container
import configuration_commit
import external_data
import export_coverage
import cf_records, ibcmd_backend
import metadata_context
import metadata_identifiers
import native_content
import native_metadata as s
from native_storage_file import FileStorage
import native_streams
import object_changes
import packet_builder
import platform_profiles
import repository_cache
import repository_metadata
import serialization_context
import resource_limits as limits
import xml_compare

MAX_MODULE_BYTES = 8 * 1024 * 1024
FORM_MODULE_PATH = native_streams.FORM_MODULE_SUFFIX.lstrip('/')


def text(value):
    if not isinstance(value, str) or '\0' in value or len(value.encode('utf-8')) > limits.get('module_bytes',MAX_MODULE_BYTES):
        raise ValueError('Expected BSL text within module byte limit without NUL')
    return value


def addressed_text(raw):
    """Apply the file limit including any BOM, then validate the decoded BSL."""
    if len(raw)>limits.get('module_bytes'):
        raise ValueError('Addressed BSL exceeds module_bytes')
    return text(raw.decode('utf-8-sig'))


def source_text(raw):
    value = export_coverage._module(raw)
    if value is None:
        raise ValueError('Protected or unsupported source module representation')
    return text(value)


def snapshot_module_text(raw, path):
    if path == FORM_MODULE_PATH:
        return text(export_coverage._form_module(raw))
    return source_text(raw)


def route(kind, path):
    if (not isinstance(path, str) or '\\' in path or PurePosixPath(path).is_absolute()
            or str(PurePosixPath(path)) != path or '..' in PurePosixPath(path).parts):
        raise ValueError('Expected an exact relative module route')
    rows = [row for row in native_streams.routes(kind).values()
            if row['path'] == path and row['codec'] == 'Module']
    if len(rows) != 1:
        raise ValueError('Unsupported standalone Module route: ' + path)
    return rows[0]


def module_stream(oid, class_id, path):
    kind = metadata_identifiers.class_labels().get(class_id)
    if kind is None:
        raise ValueError('Unknown object class for Module route')
    if path == FORM_MODULE_PATH:
        forms = [suffix for suffix, row in native_streams.routes(kind).items()
                 if row['codec'] == 'ManagedForm']
        if len(forms) != 1:
            raise ValueError('Module path does not match a managed form: ' + path)
        return kind, oid + forms[0]
    return kind, oid + route(kind, path)['suffix']


def request_for_descriptor(source, module_path, *, repository, platform, version):
    descriptor = {key: value for key, value in source.items() if key not in ('version', 'own_version', 'deleted')}
    descriptor.update(version_number=source['version'], self_version_number=source['own_version'])
    return dict(object_id=source['id'], source=descriptor, module_path=module_path, repository=repository,
                platform=platform, repository_version=version)


def read_source(request, *, snapshot_index=None):
    oid = metadata_context.guid(request['object_id'])
    platform_profiles.version_parts(request['platform'])
    if not platform_profiles.legacy(request['platform']):
        raise ValueError('Module preparation requires legacy profile')
    metadata_context.guid(request['repository_version'])
    if not isinstance(request['repository'], str) or not request['repository']:
        raise ValueError('Missing repository identity')
    complete = snapshot_index is None
    if complete:
        raw = s.decode_storage(request['snapshot'])
        s.validate_storage(raw)
        index = external_data.VersionIndex(raw)
        snapshot_sha256 = hashlib.sha256(raw).hexdigest()
    else:
        if ('snapshot' in request or not isinstance(snapshot_index, external_data.VersionIndex)
                or not isinstance(snapshot_index.payloads, FileStorage)):
            raise ValueError('Module preparation requires one file-backed snapshot index')
        index = snapshot_index
        snapshot_sha256 = limits.file_digest(index.payloads.path)
    if index.entries.keys() != {oid}:
        raise ValueError('Module preparation requires exactly one snapshot object')
    _, saved, body_packed, _ = next(external_data.iter_native(
        index, {oid}, partial_externals=not complete, stream_filter=lambda *_: False))
    if len(saved) != 3 or len(saved[0]) != 17:
        raise ValueError('Invalid snapshot metadata documents')
    m = saved[0]
    source = request['source']
    original = serialization_context.original_version(source['original'], m)
    local = source['local']
    if not repository_metadata.matches_version(m,8,local) or local!=local.lower():
        raise ValueError('Source local version mismatch')
    expected = packet_builder.description(m, bytes.fromhex(original), bytes.fromhex(local))
    expected.update(version_number=int(s.val(m[5])), self_version_number=int(s.val(m[6])))
    if source != expected:
        raise ValueError('Snapshot does not match source descriptor')
    kind, name = module_stream(oid, s.val(m[2]), request['module_path'])
    versions=(repository_metadata.stream_versions(m) if repository_metadata.revision(m)=='6'
              else serialization_context.external_versions(m[11]))
    if native_streams.select(m, versions) != set(versions) or name not in versions:
        raise ValueError('Module route is absent or snapshot streams have invalid owners')
    metadata_context.children(m)
    s.metadata_relations(m[14])
    _, (_, _, _, manifest_streams) = index.entries[oid]
    if not complete and manifest_streams.keys() != {name}:
        raise ValueError('Snapshot does not contain exactly the selected module stream')
    selected = s.inflate(index.payloads[manifest_streams[name]])
    if complete:
        for sibling, key in manifest_streams.items():
            if sibling != name:
                s.inflate(index.payloads[key])
    return oid, kind, saved, body_packed, selected, name, versions, snapshot_sha256


def module_companions(raw):
    """Read-only proof: protected/compound module companions cannot change."""
    if raw.startswith(b'\xef\xbb\xbf'):
        return {}
    stream = io.BytesIO(raw)
    container = cf_container.detect_format(stream)
    container.read(stream)
    if 'text' not in container.files:
        raise ValueError('Protected module has no editable text')
    return {name: b''.join(entry.data) for name, entry in container.files.items() if name != 'text'}


def default_module_companions(companions):
    """The stock compiler may add its default info block to a text-only module."""
    return not companions or (companions.keys()=={'info'} and
        companions['info'].removeprefix(b'\xef\xbb\xbf')==b'{3,1,0,"",0}')


class ModuleCompanionMismatch(ValueError):
    """A compiled module lost or changed source container data."""


def verify_companions(before, after):
    old,new=module_companions(before),module_companions(after)
    if old!=new and not (default_module_companions(old) and default_module_companions(new)):
        raise ModuleCompanionMismatch('Compiler changed non-text module companions')


def pack_with_source_info(compiler, work, original, target):
    """Use ibcmd's native packer and prove both output text and source info."""
    companions = module_companions(original)
    if companions.keys() != {'info'} or default_module_companions(companions):
        raise ModuleCompanionMismatch('Compiler changed non-text module companions')
    packed, actual = pack_module_blob(compiler, work, target, original=original)
    if actual != companions:
        raise ModuleCompanionMismatch('Compiled module blob changed non-text module companions')
    return packed


def pack_default_module(compiler, work, target):
    """Pack BSL with the stock default header when no source container exists."""
    packed, companions = pack_module_blob(compiler, work, target)
    if not default_module_companions(companions):
        raise ModuleCompanionMismatch('Module without a source container acquired unexpected companions')
    return packed


def pack_module_blob(compiler, work, target, *, original=None):
    work.mkdir()
    source, output = work/'module.bsl', work/'packed.blob'
    encoded = text(target).encode('utf-8-sig')
    source.write_bytes(encoded)
    options = []
    if original is not None:
        base = work/'source.blob'
        base.write_bytes(s.compress(original))
        options.extend(['--base-blob', base])
    report = compiler.execute('module-blob-pack', *options, '--text', source, '--output', output)
    if (output.is_symlink() or not output.is_file()
            or output.stat().st_size > limits.get('record_bytes',s.MAX_BYTES)):
        raise ValueError('Missing or oversized compiled module blob')
    packed = output.read_bytes()
    digest = report.get('output_sha256')
    if (report.get('output_bytes') != len(packed) or report.get('text_bytes') != len(encoded)
            or not isinstance(digest, str) or digest.lower() != hashlib.sha256(packed).hexdigest()):
        raise ValueError('Compiler module blob differs from its report')
    raw = s.inflate(packed)
    if report.get('inner_bytes') != len(raw) or export_coverage._module(raw) != target:
        raise ValueError('Compiled module blob readback differs from requested BSL')
    companions = module_companions(raw)
    if report.get('info_bytes') != len(companions.get('info', b'')):
        raise ValueError('Compiled module info differs from its report')
    return output, companions


def recover_source_info(compiler, work, original, candidate, baseline, target, *, allow_default_wrapper=False):
    """Return a checked packed replacement only when a compiler lost companions."""
    if original == candidate:
        return None
    before, after = module_companions(original), module_companions(candidate)
    if before == after or (allow_default_wrapper and default_module_companions(before)
                           and default_module_companions(after)):
        return None
    source_text, compiled_text = export_coverage._module(original), export_coverage._module(candidate)
    if source_text is None or not xml_compare.file_equal('Module.bsl', source_text.encode(), baseline):
        raise ModuleCompanionMismatch('Module baseline differs from its native text')
    if compiled_text is None or not xml_compare.file_equal('Module.bsl', compiled_text.encode(), target):
        raise ModuleCompanionMismatch('Compiled module blob readback differs from requested BSL')
    return pack_with_source_info(compiler, work, original, compiled_text)


def recover_modules(compiler, work, before, read_compiled, paths, baseline, target, *, allow_default_wrapper=False):
    packed = {}
    for key, (old_name, name) in paths.items():
        if name not in target:
            continue
        compiled = read_compiled(key)
        if compiled is None:
            continue
        try:
            blob = recover_source_info(compiler, work/key, before[key], compiled, baseline[old_name],
                                       target[name], allow_default_wrapper=allow_default_wrapper)
        except ModuleCompanionMismatch as error:
            raise ModuleCompanionMismatch(str(error)+': '+name) from error
        if blob is not None:
            packed[key] = blob
    return packed


def fragment(name, raw, version):
    values = {'': str(uuid.uuid4()), name: version or str(uuid.uuid4()), 'versions': str(uuid.uuid4())}
    atoms = [s.atom(1), s.atom(len(values))]
    for key, value in sorted(values.items()):
        atoms.extend([s.atom(key, True), s.atom(value)])
    return {name: raw, 'versions': s.text_bytes([atoms])}


def verify_fragment_inventory(before, after, name):
    if set(after) != set(before):
        raise ValueError('Compiler changed fragment member set')
    version_names = set(repository_cache.versions(after['versions']))
    if version_names != {name, 'versions', ''}:
        raise ValueError('Compiler changed fragment versions member set')


def verify_fragment(before, after, name, target):
    verify_fragment_inventory(before, after, name)
    if export_coverage._module(after[name]) != target:
        raise ValueError('Compiled module readback differs from requested BSL')
    verify_companions(before[name],after[name])


def compile_embedded_module(compiler, base, output, image, name, original, target, platform):
    from partial_form_files import module_index, verify_module_only

    tree = output.parent / 'indexed'
    tree.mkdir()
    path = 'CommonForms/CompilerForm/' + FORM_MODULE_PATH
    module_index(tree, base, {path: original.encode('utf-8-sig')}, {path: name}, platform)
    desired = target.encode('utf-8-sig')
    (tree / path).write_bytes(desired)
    compiler.execute('cf', 'load', tree, output, '--base', base, '--platform', platform)
    after = cf_records.read_fragment(output)
    verify_fragment_inventory(image, after, name)
    verify_module_only(image[name], after[name], FORM_MODULE_PATH, desired)
    return after


def edit_embedded_form(compiler,name,path,raw,updated,original,target,platform):
    """Compile the submitted BSL into a form whose other fields are already verified."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import xml_compare

    before = snapshot_module_text(raw,FORM_MODULE_PATH)
    if not xml_compare.file_equal(path,original,before.encode('utf-8')):
        raise ValueError('Source BSL differs from the native form module: '+path)
    desired = text(target.decode('utf-8-sig'))
    records = fragment(name,updated,None)
    with TemporaryDirectory(prefix='form-module-',dir=compiler.work) as temporary:
        folder = Path(temporary)
        base = folder/'base.cf'
        cf_records.write_fragment(base,records)
        compiled = compile_embedded_module(compiler,base,folder/'compiled.cf',records,name,before,desired,platform)
    return compiled[name]


def prepare(request, *, snapshot_index=None):
    target = text(request['module_text'])
    oid, kind, saved, body_packed, selected, name, versions, snapshot_sha256 = read_source(
        request, snapshot_index=snapshot_index)
    before_text = snapshot_module_text(selected, request['module_path'])
    expected_hash = request.get('expected_source_sha256')
    if expected_hash is not None and (not isinstance(expected_hash, str)
            or not re.fullmatch('[0-9a-f]{64}', expected_hash)
            or hashlib.sha256(before_text.encode('utf-8')).hexdigest() != expected_hash):
        raise ValueError('Source module hash differs from expected baseline')
    options = request.get('compiler')
    if (not isinstance(options, dict) or set(options) != {'backend', 'executable'}
            or options['backend'] != 'ibcmd'):
        raise ValueError('Module compiler requires backend=ibcmd and executable; no base CF')
    digest = lambda value: hashlib.sha256(value).hexdigest()
    compiler_platform = platform_profiles.compiler_version(request['platform'])
    embedded = request['module_path'] == FORM_MODULE_PATH
    revision6=repository_metadata.revision(saved[0])=='6'
    body = s.inflate(body_packed)
    review = dict(object_id=oid, kind=kind, module_path=request['module_path'], stream=name,
                  repository=request['repository'], platform=request['platform'], repository_version=request['repository_version'],
                  source=request['source'], source_snapshot_sha256=snapshot_sha256,
                  body_sha256=digest(body),
                  before_sha256=digest(before_text.encode('utf-8')), after_sha256=digest(target.encode('utf-8')),
                  diff=object_changes.text_diff(before_text, target, request['module_path']),
                  captured=False, committed=False, compiler='ibcmd-indexed-form-module' if embedded else 'ibcmd',
                  compiler_platform=compiler_platform, has_changes=before_text != target)
    if before_text == target:
        return dict(has_changes=False, review=review)
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix='crs-module-') as temporary:
        work = Path(temporary)
        base, output, source = work/'fragment.cf', work/'changed.cf', work/'module.bsl'
        image = fragment(name, selected, None if revision6 else versions[name])
        cf_records.write_fragment(base, image)
        with ibcmd_backend.Compiler(dict(compiler=dict(options, base_cf=str(base)),
                                         compiler_timeout_seconds=request.get('compiler_timeout_seconds'))) as compiler:
            if embedded:
                # The index needs the full platform version to choose its XML dialect.
                after = compile_embedded_module(compiler, base, output, image, name, before_text, target, request['platform'])
            else:
                source.write_bytes(target.encode('utf-8-sig'))
                compiler.execute('cf', 'overlay', base, output, '--platform', compiler_platform, '--module', name+'='+str(source))
                after = cf_records.read_fragment(output)
                try:
                    verify_fragment(image, after, name, target)
                except ModuleCompanionMismatch:
                    packed = pack_with_source_info(compiler, work/'source-info', selected, target)
                    recovered = work/'with-source-info.cf'
                    compiler.execute('cf', 'overlay', base, recovered, '--platform', compiler_platform,
                                     '--compiled-asset', name+'='+str(packed))
                    after = cf_records.read_fragment(recovered)
                    verify_fragment(image, after, name, target)
    docs = copy.deepcopy(saved)
    content = native_content.compiled_stream_updates(
        docs,saved,body,oid,{name:after[name]},packed_versions=revision6,platform=request['platform'])
    for index in (9, 10, 12, 13, 14, 15, 16):
        if s.render(content.docs[0][index]) != s.render(saved[0][index]):
            raise ValueError('Module compilation changed object metadata or graph')
    original = bytes.fromhex(request['source']['original'])
    local = packet_builder.content_version(body)
    packet_builder.commit_metadata(docs[0], original, local)
    desc = packet_builder.description(docs[0], original, local)
    graph = configuration_commit.final_graph({oid: saved}, {oid: docs}, [oid], set())
    records = [content.packet_record(packed_body=body_packed)]
    fields, packet = packet_builder.preparation_payload(graph, records, request.get('packet_output'), enforce_limit=False)
    review.update(changed_streams=[name], preserved_streams=[key for key in sorted(versions) if key != name],
                  packet_sha256=packet_builder.payload_digest(packet))
    if revision6:
        fields['source_metadata_revision']=6
        review['source_metadata_revision']=6
    return dict(has_changes=True, review=review, **fields,
                descriptions=[desc], requested=[desc], changed_ids=[oid], new_ids=[], removed_ids=[],
                version_code='', version_code_resolved=False,
                verification=[content.verification()],
                externals=[dict(object_id=oid, **entry) for entry in content.externals],
                repository=request['repository'], platform=request['platform'], repository_version=request['repository_version'])


if __name__ == '__main__':
    from serializer_cli import run
    run(prepare)
