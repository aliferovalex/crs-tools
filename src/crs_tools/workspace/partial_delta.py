"""Advance an XML snapshot using verified native records from SQLite or CF."""
import errno
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import time
import uuid
from crs_tools.workspace.timing import stage as timed

from crs_tools.formats import cf_records
from crs_tools.workspace import complete_delta, git_baseline
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.build import ibcmd_backend
from crs_tools.changes import module_commit
from crs_tools.formats import module_stream
from crs_tools.metadata import native_streams
from crs_tools.exports import partial_baseline as partial
from crs_tools.exports import export_checkpoint, partial_delta_export, structural_delta
from crs_tools.changes import partial_delta_inventory as inventory
from crs_tools.changes import partial_form_files
from crs_tools.changes import partial_refresh
from crs_tools.storage import partial_snapshot
from crs_tools.exports import partial_vendor_support as vendor
from crs_tools.workspace import baseline_publication, baseline_reader
from crs_tools.cache import repository_cache as native, shared_native
from crs_tools.runtime import resource_limits as limits
from crs_tools.storage import workspace_index


class UnsupportedDelta(ValueError):
    """The existing XML cannot be refreshed with the available proof."""


def module_file(data, key, before, after, source):
    entry = data['entries'][key]
    owner = entry['owner_id']
    names = [name for name in entry['outputs'] if name.endswith('.bsl')]
    if (entry['status'] != 'supported' or len(names) != 1
            or data['files'][names[0]]['owner_ids'] != [owner]):
        raise UnsupportedDelta('No unique module output for changed stream: ' + key)
    name = names[0]
    original = frozen_bytes(source, name, data['files'][name])
    updated = project_module(owner, data['objects'][owner]['class_id'], key, name, original, before, after)
    if name.endswith(native_streams.FORM_MODULE_SUFFIX) and not updated.decode('utf-8-sig'):
        # The exporter may omit an empty slot. Only paired coverage can distinguish
        # removal from an explicit empty file.
        raise UnsupportedDelta('Empty form module requires scoped export: ' + key)
    return name, updated


def project_module(owner, class_id, key, name, original, before, after):
    """Project a whole module from a verified pair, or a plain replacement in a mixed CF export."""
    route = native_streams.module_source_path(name)
    if not route or route[2] is not None:
        raise UnsupportedDelta('Unknown module path: ' + name)
    _, path, _ = route
    _, expected = module_commit.module_stream(owner, class_id, path)
    if expected != key:
        raise UnsupportedDelta('Module stream does not match the XML owner: ' + name)
    if before is None:
        # A mixed export may have only the target snapshot after cache migration.
        # Only a self-contained plain module can be replaced without an old container.
        if (path == module_commit.FORM_MODULE_PATH or (original is not None and not module_commit.addressed_text(original))
                or not module_stream.default_module_companions(module_stream.module_companions(after))):
            return None
    elif module_commit.addressed_text(original) != module_commit.snapshot_module_text(before, path):
        raise ValueError('Frozen module differs from its source CF: ' + name)
    text = module_commit.snapshot_module_text(after, path)
    updated = text.encode('utf-8-sig' if original is None or original.startswith(b'\xef\xbb\xbf') else 'utf-8')
    if path == module_commit.FORM_MODULE_PATH:
        partial_form_files.verify_module_only(before, after, name, updated)
    elif before is not None:
        module_stream.verify_companions(before, after)
    return updated


def _support_list(data, source, state, key, before, after, project):
    """Prove a byte-for-byte list projection without scanning support settings for references."""
    name = vendor.LIST_PATH
    bindings = data.get('vendor_support', {})
    files = data['files']
    oid = data['root_id']
    if bindings.get(name) != key or data.get('opaque_vendor_streams'):
        raise UnsupportedDelta('Unverified vendor support list: ' + name)
    vendor.verify_output_owners(oid, data['entries'], bindings)
    if any(files.get(path, {}).get('owner_ids') != [oid] for path in bindings):
        raise UnsupportedDelta('Ambiguous vendor support output: ' + name)
    if frozen_bytes(source, name, files[name]) != before:
        raise ValueError('Frozen vendor support list differs from its native record: ' + name)
    root = partial.metadata_xml(frozen_bytes(source, 'Configuration.xml', files['Configuration.xml']), oid)
    streams = state['objects'][oid]['externals']
    try:
        vendor.verified_list(root, bindings, before, after, streams)
    except ValueError as exc:
        raise UnsupportedDelta(str(exc)) from exc
    # A changed attachment digest is a candidate even if its version was reused.
    # Any unequal native bytes are now in project, including for unindexed CFs.
    for member in bindings.values():
        if member != key and (member in project or streams.get(member) != data['entries'][member]['version']):
            raise UnsupportedDelta('Changed vendor support attachment: ' + member)
    return after


def _records(path, names, index, shared, *, previous=False):
    if path.is_file() or not shared:
        return cf_records.open_cf_records(path, expected_names=names, file_backed=True)
    if path.is_symlink() or not index or index['entries'].keys() != names:
        raise ValueError('Missing verified shared inventory')
    return shared.reader(index, previous=previous)


def replacements(data, source, old_cf, state, cf, config, *, store=None):
    """Read both native indexes once. Decode only service records and selected members."""
    previous = inventory.prior_records(data)
    with timed('xml.dependencies'):
        links = inventory.dependencies(previous, state['objects'], data['root_id'], data['entries'])
    left, right = data['entries'].keys(), state['entries'].keys()
    added, removed = right-left, left-right
    if store and not old_cf.is_file() and not data.get('cache_index_sha256'):
        raise ValueError('Missing frozen native index checksum')
    prior = inventory.prior_index(data, old_cf, previous)
    changed = inventory.candidates(data,old_cf,state,previous,prior)
    files = {}
    project = set()
    list_name = vendor.LIST_PATH
    list_key = data.get('vendor_support', {}).get(list_name)
    support = None
    with _records(old_cf, left, prior, store, previous=True) as old, _records(cf, right, state, store) as new:
        for reader, names, records in ((old,left,previous),(new,right,state['objects'])):
            native.validate_inventory(names,{k:reader(k)[1] for k in ('root','versions')},data['root_id'],records)
        structure = structural_delta.plan(data, previous, state, old, new, links, changed, source,
            compact_root=data['root_id'] in links.parents and partial_delta_export.compact_collections(
                data['root_id'], previous, state['objects']))
        for key in sorted(changed):
            before, after = old(key)[1], new(key)[1]
            if native.digest(after) != state['entries'][key]:
                raise ValueError('Native record checksum mismatch: ' + key)
            if before == after:
                continue
            if key in native.SERVICE:
                raise UnsupportedDelta('Native service record changed: ' + key)
            if key == list_key or list_name in data['entries'][key]['outputs']:
                support = (key, before, after)
                continue
            if (structure and (key in structure.moving or
                               structure.dependents and key in structure.dependents.edited)
                    or key in state['objects']) or not any(
                    name.endswith('.bsl') for name in data['entries'][key]['outputs']):
                project.add(key)
                continue
            try:
                name, raw = module_file(data, key, before, after, source)
            except ValueError as exc:
                if not config.get('ibcmd'):
                    raise UnsupportedDelta('Cannot prove a module-only change: ' + key) from exc
                project.add(key)
                continue
            if name in files:
                raise UnsupportedDelta('Ambiguous changed output: ' + name)
            files[name] = raw
        if support:
            files[list_name] = _support_list(data, source, state, *support, project)
        if project or added or removed:
            if not config.get('ibcmd'):
                raise UnsupportedDelta('Scoped XML export requires ibcmd-rs')
            with timed('xml.project'):
                projected = partial_delta_export.project(data,state,previous,old,new,project,config,
                                                          source,added,removed,links.parents, links=links, compiler_factory=ibcmd_backend.Compiler,
                                                          prior=prior if data.get('cache_index_sha256') else None,
                                                          structure=structure)
                if support and any(vendor.vendor_path(path) for path in projected):
                    raise UnsupportedDelta('Ambiguous vendor support output: ' + list_name)
                files.update(projected)
    dump = 'ConfigDumpInfo.xml'
    if structure and structure.replacement:
        if dump in data['files']:
            files[dump] = structure.dump(frozen_bytes(source, dump, data['files'][dump]))
        data.update(structure.target)
        inventory.recount(data)
    if dump in data['files']:
        original = files.get(dump) or frozen_bytes(source, dump, data['files'][dump])
        files[dump] = partial.dump_info(original, state,
            permitted=vendor.partial_version_gaps(data))
    return files


def freeze(source, target, old_files, changes, files, *, shared=None):
    """Link only verified frozen inputs. A replacement must never open an old inode for writing."""
    target.mkdir()

    def retain(name, path, checksum):
        if name not in old_files or checksum != old_files[name]['sha256']:
            raise ValueError('Frozen partial baseline XML changed: ' + name)
        if name not in files:
            return
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if name in changes:
            with dest.open('xb') as output:
                output.write(changes[name])
            if limits.file_digest(dest) != native.digest(changes[name]):
                raise ValueError('Changed XML snapshot file failed verification: ' + name)
        else:
            try:
                os.link(path, dest)
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    raise
                raise UnsupportedDelta('Cannot create a hard link in the snapshot directory') from exc

    seen = partial.scan(source, file_backed=True, verified_file=retain, shared=shared)
    for name in files.keys()-old_files.keys():
        retain_new = target / name
        retain_new.parent.mkdir(parents=True,exist_ok=True)
        with retain_new.open('xb') as f:
            f.write(changes[name])
        if limits.file_digest(retain_new) != files[name]['sha256']:
            raise ValueError('New XML file failed verification: ' + name)
    if seen.keys() != old_files.keys():
        raise ValueError('Frozen XML inventory changed')


def _check_base(cache, basis, manifest):
    if (baseline_reader.header(cache.directory) != basis
            or cache.load_index(keyed=True)['generation'] != manifest['cache_generation']):
        raise ValueError('Cache changed while building XML delta')


def _publish_git(cache, basis, folder, manifest, verify):
    _check_base(cache, basis, manifest)
    verify()
    return baseline_publication.publish(cache, folder, manifest)


def publish(cache, basis, folder, data, old_files, updates, verify, *, retention=None, staged=None, ref=None):
    checksum = native.digest(ref) if ref else limits.file_digest(folder / 'coverage.json')
    marker = dict(schema=1, baseline_id=folder.name, coverage_sha256=checksum)
    manifest = {k: v for k, v in basis.items() if k not in ('receipt_id', 'workspace_updates_sha256')}
    if staged:
        manifest['git_xml'] = staged
    else:
        partial.json_file(folder / 'xml' / partial.MARKER, marker)
    manifest.pop('xml_retention', None)
    if retention is not None:
        manifest['xml_retention'] = retention
    manifest.update(file_count=len(data['files']), object_count=len(data['objects']), export_counts=data['counts'])
    manifest.update(marker, coverage_file=str(folder / 'coverage.json'), working_directory_created=False,
                    **{k: data[k] for k in ('cache_generation', 'cf_sha256', 'repository_version')})
    if staged:
        manifest['coverage_ref'] = ref.decode()
        manifest.pop('coverage_file')
    partial.verify(folder, manifest)
    if basis.get('workspace_layout') == 'git':
        return _publish_git(cache, basis, folder, manifest, verify)
    _check_base(cache, basis, manifest)
    prior = folder.parent / basis['baseline_id']
    working = baseline_reader.editable_directory(basis)
    partial.verify_working_directory(prior, working)
    path = working / partial.MARKER
    temporary = working / ('.crs-marker-' + folder.name + '.tmp')
    old = (prior / 'xml' / partial.MARKER).read_bytes()
    new = (folder / 'xml' / partial.MARKER).read_bytes()
    # Recheck just before writing. A file may have been edited or removed
    # during the slow part of building the snapshot.
    if updates != partial_refresh.plan(working, dict(files=old_files), data, {}, include_dump=True):
        raise ValueError('Working files changed during XML refresh')
    applied = []
    verify()
    try:
        with temporary.open('xb') as out:
            out.write(new)
        partial_refresh.apply(working, folder / 'xml', updates, applied=applied)
        partial.verify_working_directory(prior, working)
        os.replace(temporary, path)
        return baseline_publication.publish(cache, folder, manifest)
    except Exception:
        if path.read_bytes() == new:
            temporary.write_bytes(old)
            os.replace(temporary, path)
        # Reverse only writes still bearing our exact after-hash. A third
        # version belongs to a concurrent editor and must remain untouched.
        for row in reversed(applied):
            local = partial_refresh.working_file(working, row['path'])
            if (limits.file_digest(local) if local.is_file() else None) == row['after_sha256']:
                undo = dict(row, before_sha256=row['after_sha256'], after_sha256=row['before_sha256'],
                            bytes=old_files.get(row['path'],{}).get('bytes',0))
                partial_refresh.apply(working, prior / 'xml', [undo])
        raise
    finally:
        temporary.unlink(missing_ok=True)


def refresh(repository, cache, basis, binding, config):
    """An existing working directory must never fall back to a complete export."""
    with native.verified_generations() as check:
        return advance(repository,cache,basis,binding,config,check)


def _module_pair(source, data, prior, old_cf, state, cf, store, readers, links):
    """Use the same file proof for a pure module transition at the pinned end."""
    if links.before.keys() == links.after.keys() or prior['objects'].keys() != state['objects'].keys():
        return None
    changed = links.before.keys() ^ links.after.keys()
    for key in changed:
        oid = links.before.get(key) or links.after[key]
        definition = data['objects'][oid]['definition']
        if (oid == state['root_id'] or not definition or not key.startswith(oid+'.')
                or native_streams.routes(definition['kind']).get(key[len(oid):],{}).get('codec') != 'Module'):
            return None
    if any(prior['entries'][k] != state['entries'][k]
           for k in prior['entries'].keys() & state['entries'].keys() - {'versions'}):
        return None

    def side(index, path, previous):
        read = readers.enter_context(_records(path, index['entries'].keys(), index, store, previous=previous))
        return structural_delta.Snapshot(index, read)

    old = side(prior, old_cf, True)
    new = side(state, cf, False)
    proof = structural_delta.modules(data, source, old, new, links, project_module)
    return old, new, proof


def _complete_structure(source, data, prior, old_cf, state, cf, store, readers, links):
    previous, current = prior['objects'], state['objects']
    root = state['root_id']
    candidates = {oid for oid in previous.keys() & current.keys() - {root}
                  if prior['entries'][oid] != state['entries'][oid]}
    if not candidates and previous.keys() == current.keys():
        return None
    old = readers.enter_context(_records(old_cf, prior['entries'].keys(), prior, store, previous=True))
    with _records(cf, state['entries'].keys(), state, store) as new:
        return structural_delta.plan(data, previous, state, old, new, links, candidates, source)


def advance(repository, cache, basis, binding, config, check):
    working = None if basis.get('workspace_layout') == 'git' else baseline_reader.editable_directory(basis)
    prior = cache.directory / 'baselines' / basis['baseline_id']
    if (basis.get('workspace_layout') not in ('sparse', 'git')
            or any(binding[k] != basis[k] for k in ('repository_id', 'platform'))):
        raise ValueError('XML workspace belongs to another repository or layout')
    if working is not None:
        partial.verify_working_directory(prior, working)
    store = None
    if 'git_xml' in basis and config.get('shared_native_directory'):
        store = shared_native.SharedCache(cache.directory, config['shared_native_directory'])
    complete = basis.get('kind') == 'complete'
    current = cache.load_index(keyed=True)
    if complete:
        if 'git_xml' not in basis or working is not None:
            raise UnsupportedDelta('Complete delta requires a pinned Git baseline')
        if basis.get('version_evidence'):
            raise UnsupportedDelta('Complete Git delta requires a versioned hierarchical dump')
    if current['repository_version'] != binding['repository_version']:
        with timed('native.refresh'):
            if store:
                info = shared_native.refresh(repository, cache.directory, config['shared_native_directory'], binding=binding)
                store.publish_index_only(info['shared_generation'], lambda: repository.check_version(binding['repository_version']))
            else:
                shared_native.refresh_workspace(repository, cache.directory, binding, config)
    with cache.locked(), export_checkpoint.attempt() as batch:
        if baseline_reader.header(cache.directory) != basis:
            raise ValueError('Active XML baseline changed')
        state = cache.load_index(keyed=True)
        cf = cache.directory/'generations'/state['generation']/'base.cf'
        indexed = store is not None and not cf.exists() and not cf.is_symlink()
        if not indexed:
            state, cf = cache.load_state()
        else:
            state = cache.load_index()
        if state['root_id'] != basis['root_id'] or any(state[k] != v for k, v in binding.items()):
            raise ValueError('Native cache does not match the selected repository revision')
        old_cf = cache.directory / 'generations' / partial.key(basis['cache_generation']) / 'base.cf'
        if (not store or old_cf.exists() or old_cf.is_symlink()) and native.cf_digest(old_cf) != basis['cf_sha256']:
            raise ValueError('Frozen baseline CF was modified')
        with timed('coverage.read'):
            if complete:
                try:
                    previous_state = complete_delta.prior_state(basis, old_cf)
                except ValueError as exc:
                    raise UnsupportedDelta('Cannot verify previous native index: '+str(exc)) from exc
                prior_data = baseline_reader.complete_index(prior, basis, previous_state)
                from crs_tools.exports import xml_inventory
                data = dict(files=xml_inventory.identities(prior_data['files']))
            else:
                data = partial.verify(prior, basis)
        old_files = data['files'].copy()
        proofs = {}
        try:
            source = git_baseline.source(prior, basis)
            if isinstance(source, git_baseline.Source):
                batch.bind(cache.directory, state, [basis['git_xml'], basis['kind'], basis['cache_generation'],
                                                    config.get('shared_native_directory'), 'src/cf'])
            if not complete and data.get('type_scope') != partial.type_scope(data):
                data.pop('type_owners', None)
                data.pop('type_scope', None)
            with timed('native.compare'), ExitStack() as readers:
                if complete:
                    evidence = {}
                    with timed('xml.dependencies'):
                        links = inventory.dependencies(previous_state['objects'], state['objects'],
                                                       state['root_id'], prior_data['entries'])
                    pair = _module_pair(source, prior_data, previous_state, old_cf, state, cf,
                                        store, readers, links)
                    structure = _complete_structure(source, prior_data, previous_state, old_cf, state, cf,
                                                    store, readers, links)
                    changes, feature = complete_delta.replacements(
                        source, old_files, basis, old_cf, state, cf, config, store=store,
                        module_projector=project_module, type_owners=prior_data['type_owners'], previous_state=previous_state,
                        evidence=evidence, structure=structure, links=links, module_pair=pair)
                    if pair:
                        for key, path in pair[2].outgoing.items():
                            del prior_data['entries'][key]
                            del data['files'][path]
                    if structure and structure.replacement:
                        prior_data = structure.target
                        data['files'] = xml_inventory.identities(prior_data['files'])
                    if indexed:
                        unchanged = not cf.exists() and not cf.is_symlink() and cache.load_index() == state
                        with store.reader(state):
                            pass
                    else:
                        unchanged = cache.load_state() == (state, cf)
                    if not unchanged:
                        raise ValueError('Native cache changed during selective XML export')
                else:
                    changes = replacements(data, source, old_cf, state, cf,
                                           dict(config, role_projections=proofs), store=store)
        except (UnsupportedDelta, partial_delta_export.ProjectionError) as exc:
            # Keep the original module/layout proof failure as the direct cause.
            cause = exc.__cause__ if isinstance(exc, UnsupportedDelta) and exc.__cause__ else exc
            raise UnsupportedDelta(f"XML delta {basis['repository_version']} -> "
                                   f"{state['repository_version']}: {exc}") from cause
        except ValueError as exc:
            if 'Insufficient disk space' in str(exc):
                raise
            detail = ': '+str(exc) if complete else ''
            raise UnsupportedDelta(f"XML delta {basis['repository_version']} -> "
                                   f"{state['repository_version']}: Cannot verify native records or scoped XML export"
                                   + detail) from exc
        files = data['files']
        data['cache_index_sha256'] = cache.index_checksum(state['generation'])
        for name in list(changes):
            raw = changes[name]
            digest = proofs[name][1] if name in proofs else native.digest(raw)
            if name in old_files and digest == old_files[name]['sha256']:
                del changes[name]
            else:
                files[name] = dict(files.get(name, {}), bytes=len(raw), sha256=digest)
        data.update(files=files, repository_version=state['repository_version'],
                    cache_generation=state['generation'], cf_sha256=state['cf_sha256'])
        if 'type_owners' in data:
            partial_delta_export.update_types(data, changes)
        data.pop('refresh', None)
        if not complete:
            versions = native.record_versions(state['objects'])
            for key, entry in data['entries'].items():
                entry['version'] = versions.get(key)
            for oid, obj in data['objects'].items():
                obj['local_version'] = versions[oid]
        updates = [] if working is None else partial_refresh.plan(working, dict(files=old_files), data, {}, include_dump=True)
        folder = prior.parent / uuid.uuid4().hex
        if not isinstance(source, git_baseline.Source):
            folder.mkdir()
        staged = None
        try:
            check()
            started = time.monotonic()
            shared = 0
            previous = data.pop('shared_directories',{})
            interval = config.get('xml_compact_interval', 0)
            age = basis.get('xml_retention', {}).get('age', 0) + 1
            compact = bool(interval and age >= interval)
            if isinstance(source, git_baseline.Source):
                compact = False
                interval = 0
                with timed('git.stage'):
                    staged = git_baseline.stage(source, basis, old_files, changes, files, folder.name,
                                                state['repository_version'])
            elif not compact and (previous or len(old_files) > partial_snapshot.SCAN_BATCH):
                try:
                    links, shared = partial_snapshot.freeze(prior/'xml',folder/'xml',old_files,changes,files,previous,
                                                            physical=data.get('vendor_support',{}))
                except OSError as exc:
                    if exc.errno==errno.ENOSPC:
                        raise
                    raise UnsupportedDelta('Cannot share frozen XML directories or files') from exc
                data['shared_directories'] = links
            else:
                freeze(prior / 'xml', folder / 'xml', old_files, changes, files, shared=previous)
            elapsed = time.monotonic()-started
            def verify():
                repository.check_version(binding['repository_version'])
                check()
            retention = dict(age=0 if compact else age,
                             origins=sorted(set(data.get('shared_directories', {}).values()))) if interval else None
            with timed('baseline.publish'):
                if complete:
                    from crs_tools.exports import configuration_export as export
                    index = export.ExportFiles(None, {k:(v['bytes'],v['sha256']) for k,v in files.items()})
                    manifest = dict(basis, baseline_id=folder.name, git_xml=staged, file_count=len(files),
                                    cache_index_sha256=data['cache_index_sha256'],
                                    xml_fingerprint=export.fingerprint(index), cache_generation=state['generation'],
                                    cf_sha256=state['cf_sha256'], repository_version=state['repository_version'])
                    if evidence and staged.get('origin_commit'):
                        prior_pin = basis['git_xml']
                        if prior_pin.get('origin_commit') == staged['origin_commit']:
                            # The native head advanced again before the Git publication.
                            evidence = prior_pin.get('history_source')
                        if evidence:
                            staged['history_source'] = evidence
                    if feature:
                        manifest['root_feature'] = feature
                    from crs_tools.exports import complete_types
                    with timed('coverage.write'):
                        types, inventory_data = complete_types.advance(source, prior_data, state, changes, files)
                        complete_types.save(folder, manifest, types, inventory=inventory_data)
                    result = _publish_git(cache, basis, folder, manifest, verify)
                else:
                    with timed('coverage.write'):
                        ref = workspace_index.write_coverage(folder, data, inline=bool(staged))
                    result = publish(cache, basis, folder, data, old_files, updates, verify, retention=retention, staged=staged, ref=ref)
        except Exception:
            if staged:
                git_baseline.discard(folder.name, staged)
            if not isinstance(source, git_baseline.Source):
                shutil.rmtree(folder)
            workspace_index.release_xml(cache.directory, folder.name)
            raise
        # The new pointer is durable. Never release its tree in the rollback
        # handler if retiring a superseded staging ref fails.
        if staged:
            batch.finish()
        if staged and basis['git_xml']['commit'] is None:
            git_baseline.discard(basis['baseline_id'], basis['git_xml'])
        if proofs and 'role_projections' in config:
            config['role_projections'].update(proofs)
        return dict(result, incremental=True, xml_compacted=compact, changed_files=sorted(changes.keys() | (old_files.keys()-files.keys())),
                    linked_files=0 if staged else len(files) - len(changes) - shared, shared_files=shared,
                    shared_directories=len(data.get('shared_directories',{})), freeze_seconds=round(elapsed,3),
                    updated_files=[r['path'] for r in updates])
