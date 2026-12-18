"""Bind and compile addressed module edits and explicit removals."""

from collections import defaultdict
import copy

from crs_tools.build import ibcmd_backend, addressed_content, addressed_selection
from crs_tools.cache import repository_cache
from crs_tools.changes import (
    compiled_metadata,
    native_content,
    object_changes,
    partial_form_files,
    xml_compare,
)
from crs_tools.exports import partial_baseline
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import native_streams
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits


def bind_module_paths(context, paths, platform, *, require_selected=True):
    """Prove each module's ownership through the pinned native registrations."""
    from crs_tools.changes import module_commit
    from crs_tools.metadata import native_commands
    from crs_tools.metadata import native_object_profiles
    from crs_tools.changes import native_owner_paths
    from crs_tools.changes import object_resources

    requested = {path: native_streams.module_source_path(path) for path in paths}
    declarations = {declaration for declaration, _, _ in requested.values()}
    owners = object_resources.declaration_owners(context,declarations)
    if require_selected and context.oid not in owners.values():
        raise ValueError('Module path does not match the selected managed form or standalone module owner')
    if owners.keys()!=declarations:
        raise ValueError('Unknown module owner path: '+min(declarations-owners.keys()))
    chains = [native_owner_paths.owner_chain(context.data, oid) for oid in owners.values() if oid!=context.root]
    context.load_bodies({context.root, *(oid for chain in chains for oid, _, _ in chain)})
    proven = {path: (oid, kind) for oid, kind, _, path in native_owner_paths.declarations(
        context.data, lambda oid: (None, context.image[oid]), platform, chains, declarations, label='Module')}
    if 'Configuration.xml' in declarations:
        proven['Configuration.xml'] = context.root, 'Configuration'
    if {path: oid for path, (oid, _) in proven.items()} != owners:
        raise ValueError('Module paths differ from native ownership')
    for oid in owners.values():
        compiled_metadata.verify_update_owner(context.frames[oid], oid, context.objects, context.root,
            platform, context.image.get)
    root_feature = addressed_selection.native_root_feature(context) if context.root in owners.values() else None
    bindings = {}
    command_streams = {}
    for path, (declaration, relative, command) in requested.items():
        oid, kind = proven[declaration]
        embedded = relative == native_streams.FORM_MODULE_SUFFIX.lstrip('/')
        if embedded:
            if kind not in ('Form', 'CommonForm'):
                raise ValueError('Module path does not match a managed form: '+path)
            (key,) = (oid+suffix for suffix, route in native_streams.routes(kind).items() if route['codec']=='ManagedForm')
        elif command is not None:
            if oid not in command_streams:
                layout = native_object_profiles.layout(kind, platform)
                body = native.Parser(context.image[oid].decode('utf-8-sig')).documents()[0]
                command_streams[oid] = native_commands.named_module_streams(body, layout, context.objects[oid][0])
            key = command_streams[oid].get(command)
            if key is None:
                raise ValueError('Unknown native inline command: '+path)
        else:
            identity = root_feature if oid==context.root else oid
            key = identity + module_commit.route(kind, relative)['suffix']
        if key not in context.rows[oid]['externals'] and (embedded or key in context.owners):
            raise ValueError('The selected module slot cannot be bound to this owner: '+path)
        bindings[path] = (oid, key, embedded)
    if len({key for _,key,_ in bindings.values()})!=len(bindings):
        raise ValueError('Multiple files identify the same native module stream')
    return bindings


def bind_module_removals(context, bindings, paths, removals):
    if conflict := paths & removals.keys():
        raise ValueError('Module removal has a competing BSL file: '+min(conflict))
    result = {}
    for path, version in sorted(removals.items()):
        oid, key, embedded = bindings[path]
        if embedded:
            raise ValueError('Embedded form module shares its layout stream: '+path)
        current=context.rows[oid]['externals'].get(key)
        if not repository_metadata.matches_cached_version(current,version):
            raise ValueError('Module stream version changed since removal was requested: '+path)
        result[key] = dict(owner_id=oid, path=path, version=current)
    return result


def describe_module_removal(key, proof, raw):
    from crs_tools.changes.module_commit import source_text

    note = f'Delete {proof["path"]} ({key}, {proof["version"]})\n'
    try:
        return source_text(raw).encode('utf-8'), note
    except ValueError:
        return None, note+'Native module SHA-256: '+repository_cache.digest(raw)+'\n'


def prepare_module_group(request, context, directory, snapshot, paths, work, removals):
    """Prepare whole BSL edits and explicit standalone stream removals."""
    from crs_tools.changes import module_commit
    from crs_tools.metadata.forms import native_form_reader

    bindings = bind_module_paths(context, paths | removals.keys(), request['platform'])
    removed_streams = bind_module_removals(context, bindings, paths, removals)
    before = context.read({key for _, key, _ in bindings.values() if key in context.owners})
    embedded_only = all(embedded for _, _, embedded in bindings.values())
    originals, targets, changed, diffs = {}, {}, [], []
    for path in sorted(paths):
        _, key, embedded = bindings[path]
        if embedded:
            original = native.val(native_form_reader.bundle(before[key])[2])
        else:
            original = module_commit.source_text(before[key]) if key in before else ''
        originals[path] = original.encode('utf-8')
        if snapshot[path]['bytes']>limits.get('module_bytes'):
            raise ValueError('Addressed BSL exceeds module_bytes')
        target = (directory/path).read_bytes()
        if repository_cache.digest(target)!=snapshot[path]['sha256']:
            raise ValueError('Addressed module inputs changed')
        replacement = module_commit.addressed_text(target)
        targets[path] = target
        if not xml_compare.file_equal(path, originals[path], target):
            changed.append(path)
            diffs.append(object_changes.text_diff(original, replacement, path))
    for key, proof in removed_streams.items():
        path = proof['path']
        original, note = describe_module_removal(key, proof, before[key])
        diffs.append(note)
        if original is not None:
            originals[path] = original
            diffs.append(object_changes.text_diff(original.decode('utf-8'), '', path))
    source_files = {path: raw for path, raw in originals.items()
                    if raw or (bindings[path][1] in before and not bindings[path][2])}
    compiler_name = 'ibcmd-load-addressed-form-module' if embedded_only else 'ibcmd-load-addressed-modules'
    review=dict(addressed=True,has_changes=bool(changed or removals),
        complete_cf_required=False,captured=False,committed=False,changed_files=changed,deleted_files=sorted(removals),
        diff=''.join(diffs),compilation_context=dict(object_ids=[],body_ids=sorted(context.frames),stream_names=sorted(before)))
    if changed or not removals:review['compiler']=compiler_name
    if removals:review['module_removals']=removals
    if not review['has_changes']:
        if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed module inputs changed')
        return dict(has_changes=False,review=review,source_files=source_files,target_files=targets)

    selected_ids = {bindings[path][0] for path in set(changed)|removals.keys()}
    selected = {oid: context.objects[oid] for oid in selected_ids}
    changed_streams = {bindings[path][1] for path in changed}
    records = {**{oid: context.image[oid] for oid in selected},
               **{key: before[key] for key in changed_streams & before.keys()}}
    descriptors = {oid: context.snapshot_descriptors[oid] for oid in selected if oid in context.snapshot_descriptors}
    if selected.keys() - (descriptors.keys() | {context.oid}):
        raise ValueError('Missing source descriptor for another module owner')
    after = compile_module_edits(request, selected, records, bindings, originals, targets, changed, work) if changed else records
    updates = defaultdict(dict)
    for path in removals:
        oid, key, _ = bindings[path]
        updates[oid][key] = None
    for path in changed:
        oid, key, embedded = bindings[path]
        if embedded:
            partial_form_files.verify_module_only(records[key], after[key], path, targets[path])
        elif not xml_compare.file_equal(path, module_commit.source_text(after[key]).encode('utf-8'), targets[path]):
            raise ValueError('Compiled standalone module differs from whole target file: '+path)
        updates[oid][key] = after[key]
    contents = {oid: native_content.compiled_stream_updates(copy.deepcopy(saved), saved, records[oid], oid, updates[oid],
                    packed_versions=repository_metadata.revision(saved[0])=='6',platform=request['platform'])
                for oid, saved in selected.items()}
    if partial_baseline.scan(directory)!=snapshot:raise ValueError('Addressed module inputs changed')
    return addressed_content.finalize(dict(request,_source_descriptors=descriptors),contents,context.objects,after,
        source_files,targets,review,context=context)


def compile_module_edits(request, selected, records, bindings, originals, targets, changed, work):
    from crs_tools.changes.module_commit import pack_default_module, recover_modules

    platform = request['platform']
    fragment=addressed_content.fragment_records(selected,records)
    base,output,indexed=work/'form-source.cf',work/'form-target.cf',work/'form-module'
    cf_records.write_fragment(base,fragment)
    packed_paths = {}
    for path in changed:
        _, key, embedded = bindings[path]
        if not embedded and (key not in records or records[key].startswith(b'\xef\xbb\xbf')):
            packed_paths[path] = key
    indexed_paths = [path for path in changed if path not in packed_paths]
    if indexed_paths:
        partial_form_files.module_index(indexed,base,{path:originals[path] for path in indexed_paths},
            {path:bindings[path][1] for path in indexed_paths},platform)
        for path in indexed_paths:
            (indexed/path).write_bytes(targets[path])
    config=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(base)),
                compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
    with ibcmd_backend.Compiler(config) as compiler:
        after = dict(fragment)
        if indexed_paths:
            compiler.execute('cf','load',indexed,output,'--base',base,'--platform',platform)
            after=cf_records.read_fragment(output)
        untouched = records.keys() - {bindings[path][1] for path in indexed_paths}
        if set(after)!=set(fragment) or any(after[key]!=records[key] for key in untouched):
            raise ValueError('Module compiler changed native fragment content')
        ordinary_paths = {bindings[path][1]: (path, path) for path in indexed_paths if not bindings[path][2]}
        recovered = recover_modules(compiler, compiler.work, records, after.get,
            ordinary_paths, originals, targets)
        after.update((key, native.inflate(blob.read_bytes())) for key, blob in recovered.items())
        for path, key in packed_paths.items():
            blob = pack_default_module(compiler, compiler.work/key, targets[path].decode('utf-8-sig'))
            after[key] = native.inflate(blob.read_bytes())
    return after
