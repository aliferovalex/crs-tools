"""Explicit immutable repository baselines, independent of Git."""
import base64
import copy
import json
import os
from pathlib import Path
import uuid
from xml.etree import ElementTree as ET

from crs_tools.exports import configuration_export as export
from crs_tools.exports import export_coverage
from crs_tools.exports.export_snapshot import verify_complete_versions,version_map,write_files
from crs_tools.build import ibcmd_backend
from crs_tools.compiler import platform_export
from crs_tools.ibcmd import require_complete_export
from crs_tools.metadata.metadata_structure import bound_class_id
from crs_tools.formats import native_metadata as s
from crs_tools.changes.packet_builder import payload_digest
from crs_tools.cache import repository_cache, shared_native
from crs_tools.workspace import baseline_publication, initial_export
from crs_tools.workspace.baseline_publication import WorkspaceBindingError
from crs_tools.workspace.baseline_reader import (
    _file_rows, complete_inventory, editable_directory, locate, read, read_with_coverage, verify_xml,
)
from crs_tools.cache.baseline_state import (
    NATIVE_VERSION_EVIDENCE, activate, git_layout, header, object_versions,
)
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import standalone_exchange
from crs_tools.workspace.timing import stage as timed


def export_version_evidence(state, image, records, root, files, bindings, *, error, require_dump_info=False,
                            root_feature=None):
    """Use native versions for a complete, freshly compiled export without dump info."""
    if root['id'] != state['root_id']:
        raise ValueError(error)
    if require_dump_info or 'ConfigDumpInfo.xml' in files:
        verify_complete_versions(files,state,bindings,error=error,root_feature=root_feature)
        return None

    repository_cache.validate_image(image,state['root_id'],state['objects'])
    if set(records) != set(state['objects']):
        raise ValueError(error+': incomplete native metadata inventory')
    declarations = set()
    for oid, record in records.items():
        cached = state['objects'][oid]
        if (record['parent_id'] != cached['parent_id']
                or bound_class_id(record,records,cached['class_id']) != cached['class_id']):
            raise ValueError(error+': native metadata identity differs: '+oid)
        declarations.add(record['path'])
    if declarations & bindings.keys() or set(files) != declarations | bindings.keys():
        raise ValueError(error+': files without unique native ownership')
    return NATIVE_VERSION_EVIDENCE


def _detach_clean_workspace(cache, result):
    """Detach only the active binding. Preserve both the immutable manifest and the user's files."""
    with cache.locked():
        basis = header(cache.directory)
        if basis['baseline_id'] != result['baseline_id'] or basis['working_directory'] != result['working_directory']:
            raise ValueError('Active workspace changed before switching to Git')
        for path in (cache.directory / 'pending').glob('*/receipt.json'):
            receipt = json.loads(path.read_bytes())
            if receipt['baseline_id'] == basis['baseline_id']:
                raise WorkspaceBindingError('Existing commit receipt references this workspace. Finish recovery or use a separate cache')
        working = editable_directory(basis)
        if not working.is_dir() or working.resolve() != working:
            raise WorkspaceBindingError('Unsafe or missing working directory')
        if basis.get('kind') == 'partial':
            from crs_tools.workspace import partial_workspace
            partial_workspace.verify_clean_workspace(cache.directory / 'baselines' / basis['baseline_id'], basis, working)
        elif export.fingerprint(export.index_files(working, file_backed=True)) != basis['xml_fingerprint']:
            raise WorkspaceBindingError('Working XML has local changes')
        pointer = json.loads((cache.directory / 'baseline.json').read_bytes())
        activate(cache, dict(pointer, workspace_layout='git'))
        result.update(git_layout())


def compiled_version(atom, *, packed=False):
    raw=base64.b64decode(s.val(atom),validate=True)
    if len(raw)!=20:raise ValueError('Invalid compiled version')
    return repository_metadata.cached_version(raw.hex(),packed=packed)


def register(request,changed,payload,removed=(),*,standalone=None,obsolete_template_files=None,
             obsolete_resource_files=None,projected_reference_files=None):
    """Save exactly the compiled input and expected server contents before sending."""
    cache=repository_cache.Cache(request['baseline_update']['cache_directory'])
    with cache.locked():
        basis=read(cache.directory)
        if basis.get('kind')=='partial':raise ValueError('Whole-configuration receipts are unavailable for partial XML baselines')
        state,cf=cache.load_state()
        settings=request['baseline_update']
        if not isinstance(settings.get('use_git',False),bool):raise ValueError('use_git must be boolean')
        git=None
        if settings.get('use_git'):
            from crs_tools.workspace.git_repository import Git, DEFAULT_SOURCE_BRANCH
            git=Git(settings.get('xml_repository',cache.directory/'xml.git'),settings.get('source_branch',DEFAULT_SOURCE_BRANCH))
        if basis['baseline_id']!=settings['baseline_id'] or state['generation']!=settings['generation']:
            raise ValueError('Baseline or cache changed during packet preparation')
        if state['repository_version']!=request['repository_version']:raise ValueError('Receipt source version differs from cache')
        _,files,inventory,root=export.inventory(request['directory'],file_backed=True)
        if export.fingerprint(files)!=request['target_fingerprint'] or root['id']!=state['root_id']:raise ValueError('XML changed before saving commit receipt')
        if obsolete_template_files:
            if any(name not in files or files.identity(name)[1]!=checksum for name,checksum in obsolete_template_files.items()):
                raise ValueError('Obsolete template files changed before saving commit receipt')
        if obsolete_resource_files:
            if any(name not in files or files.identity(name)[1]!=checksum for name,checksum in obsolete_resource_files.items()):
                raise ValueError('Resource removal files changed before saving commit receipt')
        files,inventory=export.without_obsolete_files(
            files,inventory,{**(obsolete_template_files or {}),**(obsolete_resource_files or {})})
        projected_updates=[]
        for name,value in sorted((projected_reference_files or {}).items()):
            if name not in files:raise ValueError('Projected reference file is outside the submitted XML: '+name)
            original=files.identity(name)[1]
            files[name]=value
            projected_updates.append(dict(path=name,before_sha256=original,
                                          after_sha256=repository_cache.digest(value),bytes=len(value)))
        objects=copy.deepcopy(state['objects']);hashes=dict(state['entries'])
        standalone_key=standalone['key'] if standalone is not None else None
        standalone_bytes=None
        for oid in removed:objects.pop(oid)
        for oid,entry in changed.items():
            m=entry.docs[0]
            source=state['objects'].get(oid,state['objects'][state['root_id']])
            packed=bool(repository_metadata.PACKED_VERSION.fullmatch(source['local']))
            if oid not in objects:
                objects[oid]=dict(original=compiled_version(m[7],packed=packed),class_id=s.val(m[2]),parent_id=s.val(m[3]))
            objects[oid]['local']=compiled_version(m[8],packed=packed)
            refs=m[11];objects[oid]['externals']={name:compiled_version(value,packed=packed)
                                               for name,value in repository_metadata.stream_values(refs)}
            hashes[oid]=repository_cache.digest(entry.body)
            hashes.update(entry.stream_hashes)
            for name,packed in entry.streams:
                if name==standalone_key:standalone_bytes=s.inflate(packed)
        wanted=set(objects)|{name for row in objects.values() for name in row['externals']}
        if set(inventory)!=set(objects):raise ValueError('Submitted XML inventory differs from expected repository objects')
        with cache.open_image(state,cf) as image:
            if standalone is not None:
                present=not standalone.get('removed')
                if (standalone_key in wanted)!=present or (standalone_exchange.PATH in files)!=present:
                    raise ValueError('Standalone receipt differs from the submitted file or stream inventory')
                if present:standalone_exchange.verify(image[standalone_key] if standalone_bytes is None else standalone_bytes,standalone)
        entries={name:hashes[name] for name in wanted}
        key=uuid.uuid4().hex;folder=cache.directory/'pending'/key;folder.mkdir(parents=True)
        write_files(folder/'xml',files,exclusive=True,file_backed=True)
        receipt=dict(schema=1,receipt_id=key,baseline_id=basis['baseline_id'],repository_id=state['repository_id'],
                     root_id=state['root_id'],platform=state['platform'],source_version=state['repository_version'],
                     working_directory=str(Path(request['directory']).resolve()),xml_fingerprint=export.fingerprint(files),
                     packet_sha256=payload_digest(payload),expected_entries=entries,expected_objects=object_versions(objects))
        if standalone is not None:receipt['standalone_exchange']=standalone
        if obsolete_template_files:receipt['obsolete_template_files']=obsolete_template_files
        if obsolete_resource_files:receipt['obsolete_resource_files']=obsolete_resource_files
        if projected_updates:receipt['projected_reference_files']=projected_updates
        if git is not None:
            receipt.update(git_directory=str(git.directory),source_branch=git.source_branch)
        raw=(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n').encode('utf-8');(folder/'receipt.json').write_bytes(raw)
        return dict(cache_directory=str(cache.directory),receipt_id=key,receipt_sha256=repository_cache.digest(raw),executable=request['compiler']['executable'])


def advance(request, *, packet_sha256=None, require_dump_info=False):
    """Promote the submitted XML only when the received native version matches it."""
    cache=repository_cache.Cache(request['cache_directory'])
    with cache.locked():
        key=request['receipt_id']
        if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):raise ValueError('Invalid receipt identity')
        pending=cache.directory/'pending'/key;raw=(pending/'receipt.json').read_bytes()
        if repository_cache.digest(raw)!=request['receipt_sha256']:raise ValueError('Commit receipt checksum mismatch')
        receipt=json.loads(raw)
        if receipt['schema']!=1 or receipt['receipt_id']!=key:raise ValueError('Invalid commit receipt')
        if packet_sha256 is None:
            packet_sha256=repository_cache.digest(base64.b64decode(request['packet'],validate=True))
        if packet_sha256!=receipt['packet_sha256']:raise ValueError('Packet differs from commit receipt')
        basis=read(cache.directory)
        if receipt.get('kind')=='partial-baseline-update':
            from crs_tools.workspace import partial_receipts
            return partial_receipts.advance(request,cache,pending,receipt,basis)
        if basis.get('receipt_id')==key:return dict(basis,updated=True,committed=True)
        if basis['baseline_id']!=receipt['baseline_id']:raise ValueError('Active baseline changed; refusing to replace it')
        state,cf=cache.load_state()
        if request['generation']!=state['generation']:raise ValueError('Cache changed before baseline promotion')
        if any(state[k]!=receipt[k] for k in ('repository_id','root_id','platform')):raise ValueError('Receipt belongs to another repository')
        if state['repository_version']==receipt['source_version']:raise ValueError('Repository has not confirmed a new version')
        entries={name:value for name,value in state['entries'].items() if name not in repository_cache.SERVICE}
        if entries!=receipt['expected_entries'] or object_versions(state['objects'])!=receipt['expected_objects']:
            raise ValueError('Received repository contents differ from the submitted packet; baseline retained')
        files=export.index_files(pending/'xml')
        if export.fingerprint(files)!=receipt['xml_fingerprint']:raise ValueError('Submitted XML snapshot was modified')
        new=uuid.uuid4().hex;folder=cache.directory/'baselines'/new;folder.mkdir(parents=True)
        standalone=receipt.get('standalone_exchange')
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)))) as compiler:
            compiler.export_configuration(cf,folder/'received',state['platform'],
                recover_standalone=not (standalone and standalone.get('without_export')))
        _,received,received_records,root=export.inventory(folder/'received',file_backed=True)
        with cache.open_image(state,cf) as image:
            standalone_exchange.restore_configuration_export(image,files,received,standalone)
            bindings=require_complete_export(image,received_records,received)
            evidence=export_version_evidence(state,image,received_records,root,received,bindings,
                error='Received XML versions differ from cache',
                require_dump_info=require_dump_info or bool(receipt.get('git_directory')))
            if standalone is not None:standalone_exchange.verify_configuration(image,files,received,standalone)
            from crs_tools.changes.object_resources import restore_complete_empty_resources
            empty_resources=restore_complete_empty_resources(received_records,files,received,image)
            projected_updates=receipt.get('projected_reference_files',receipt.get('projected_subprocess_files',[]))
            for row in projected_updates:
                name=row['path']
                if standalone is not None and name==standalone_exchange.PATH:
                    # The verified standalone export may encode the selector as a priority entry.
                    continue
                if not export.file_equal(name,files,received):
                    raise ValueError('Confirmed export differs from the projected reference XML: '+name)
            # Keep the submitted representation, including stable form helper IDs.
            if evidence:files.pop('ConfigDumpInfo.xml',None)
            else:files['ConfigDumpInfo.xml']=received['ConfigDumpInfo.xml']
            write_files(folder/'xml',files,exclusive=True,file_backed=True)
            manifest=dict(schema=1,baseline_id=new,repository_id=state['repository_id'],root_id=state['root_id'],platform=state['platform'],
                          repository_version=state['repository_version'],cache_generation=state['generation'],cf_sha256=limits.file_digest(cf),
                          xml_fingerprint=export.fingerprint(files),working_directory=receipt['working_directory'],working_directory_created=False,receipt_id=key)
            if evidence:manifest['version_evidence']=evidence
            retired_templates=receipt.get('obsolete_template_files',{})
            retired_resources=receipt.get('obsolete_resource_files',{})
            obsolete={**retired_templates,**retired_resources}
            if obsolete or projected_updates:
                from crs_tools.changes.partial_refresh import apply
                remaining=files.keys()|received.keys()
                if retired_templates.keys()&remaining:
                    raise ValueError('Confirmed template export still contains an obsolete file')
                if retired_resources.keys()&remaining:
                    raise ValueError('Confirmed export still contains a retired resource file')
                updates=[dict(path=name,before_sha256=checksum,after_sha256=None,bytes=0)
                         for name,checksum in sorted(obsolete.items())]
                apply(Path(receipt['working_directory']),folder/'xml',updates+projected_updates)
            if receipt.get('git_directory'):
                from crs_tools.workspace.git_repository import Git, DEFAULT_SOURCE_BRANCH
                from crs_tools.workspace.xml_git import record_source, retain_unchanged
                if empty_resources:
                    received.update(empty_resources)
                    write_files(folder/'received',empty_resources)
                if standalone is not None and not standalone.get('removed'):
                    name=standalone_exchange.PATH
                    received[name]=files[name]
                    write_files(folder/'received',{name:received[name]})
                git=Git(receipt['git_directory'],receipt.get('source_branch',DEFAULT_SOURCE_BRANCH));git.initialize();head,_=git.history(state)
                if head:
                    write_files(folder/'previous',git.files(head))
                    confirmed_paths={standalone_exchange.PATH} if standalone else ()
                    received=retain_unchanged(folder/'previous',folder/'received',prefer_incoming=confirmed_paths)
                commit=record_source(git,state,received,image)
                manifest.update(git_directory=str(git.directory),repository_commit=commit,source_branch=git.source_branch)
        return dict(baseline_publication.publish(cache,folder,manifest),updated=True,committed=True)


def reuse_current(cache, working_directory, *, repository_version, repository_id, platform, allow_partial, shared=None):
    """Return the active workspace only when the live version and frozen basis agree."""
    working = Path(working_directory).resolve() if working_directory is not None else None
    if (working is not None and not working.is_dir()) or not (cache.directory/'baseline.json').is_file():
        return None
    with cache.locked():
        manifest = header(cache.directory)
        if ((manifest.get('workspace_layout') == 'git') != (working is None)
                or (working is not None and editable_directory(manifest) != working)
                or (manifest.get('kind') == 'partial') != allow_partial
                or (manifest['repository_version'], manifest['repository_id'], manifest['platform'])
                != (repository_version, repository_id, platform)
                or not (cache.directory/'current.json').is_file()):
            return None
        cf = cache.directory/'generations'/manifest['cache_generation']/'base.cf'
        if shared and 'git_xml' in manifest and not cf.exists() and not cf.is_symlink():
            state = cache.load_index()
            if state['generation'] != manifest['cache_generation']:
                return None
            if not manifest.get('root_feature'):
                with shared_native.SharedCache(cache.directory, shared).reader(state):
                    pass
        else:
            state, cf = cache.load_state()
        if manifest.get('root_feature'):
            store = shared_native.SharedCache(cache.directory, shared) if shared else None
            if shared_native.root_feature(state, store) != manifest['root_feature']:
                raise ValueError('Frozen XML root feature differs from shared snapshot')
        if (state['generation'] != manifest['cache_generation']
                or any(state[key] != manifest[key] for key in
                       ('repository_id', 'platform', 'root_id', 'repository_version', 'cf_sha256'))):
            return None
        folder = cache.directory/'baselines'/manifest['baseline_id']
        if manifest.get('kind') == 'complete' and 'git_xml' in manifest and 'inventory_schema' not in manifest:
            manifest = baseline_publication.upgrade_inventory(cache, folder, manifest, state)
        else:
            verify_xml(folder, manifest)
        if working is not None and allow_partial:
            from crs_tools.exports import partial_baseline

            partial_baseline.verify_working_directory(folder, working)
        elif working is not None:
            definition = working/'Configuration.xml'
            if definition.is_symlink() or not definition.is_file() or definition.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Working directory lacks a valid Configuration.xml')
            raw = definition.read_bytes()
            if b'<!DOCTYPE' in raw.upper():
                raise ValueError('Export DOCTYPE is unsupported')
            export_coverage.declaration_node(ET.fromstring(raw), manifest['root_id'], 'Configuration')
        return dict(manifest, baseline_directory=str(folder/'xml'), base_cf=str(cf),
                    manifest_file=str(folder/'manifest.json'), working_directory_created=False, reused=True)


class WorkspaceCompilerError(ValueError):
    """A fresh XML export needs a configured compiler."""


def initialize_workspace(repository, params, config):
    """Reuse, advance in place, or initialize a new workspace from a pinned CF."""
    cache = repository_cache.Cache(config['cache_directory'],
                                   auto_remove_previous_cf=config.get('auto_remove_previous_cf', False),
                                   track_xml=bool(config.get('xml_compact_interval')))
    git_only = 'directory' not in params
    if git_only and not config.get('environment_sync'):
        raise ValueError('directory is required without a configured Git environment')
    directory = params.get('directory')
    prior = header(cache.directory) if (cache.directory/'baseline.json').is_file() else None
    if git_only and prior:
        directory = prior['working_directory']
    binding = repository_cache.repository_binding(repository)
    if git_only and directory is not None and prior['repository_version'] != binding['repository_version']:
        raise WorkspaceBindingError('Preserve the previous working directory and initialize Git in a separate cache')
    expected = config.get('expected_workspace_head')
    from crs_tools.exports.export_checkpoint import pending_partial
    resume_partial = git_only and not prior and params.get('allow_partial') and pending_partial(cache.directory)
    resume = git_only and initial_export.pending(cache.directory)
    staged = (git_only and prior and expected and expected.get('action') == 'initialize'
              and prior.get('git_xml') and prior['repository_version'] == expected['repository_version'])
    if staged:
        if any(prior[k] != binding[k] for k in ('repository_id', 'platform')):
            raise initial_export.InitialExportError()
        binding['repository_version'] = prior['repository_version']
    if resume or resume_partial:
        saved = cache.load_index()
        if ((prior and not staged) or (resume and params.get('allow_partial')) or not expected or
                any(saved[k] != binding[k] for k in ('repository_id', 'platform')) or
                saved['repository_version'] != expected['repository_version']):
            raise initial_export.InitialExportError()
        binding['repository_version'] = saved['repository_version']
    if expected and any(binding[key] != expected[key] for key in ('repository_id', 'repository_version')):
        from crs_tools.repository.repository_objects import RepositoryAdvanced
        raise WorkspaceBindingError('Main configuration changed since preview') from RepositoryAdvanced()
    allow_partial = params.get('allow_partial', bool(git_only and prior and prior.get('kind') == 'partial'))
    completing = git_only and prior and prior.get('kind') == 'partial' and allow_partial is False
    if completing and (directory is not None or not expected or prior['repository_version'] != binding['repository_version']):
        raise WorkspaceBindingError('Synchronize the partial Git baseline before requesting full coverage')
    if git_only and prior and prior.get('kind') != 'partial' and allow_partial:
        raise WorkspaceBindingError('Use the active Git baseline mode or initialize a separate cache')
    if git_only and prior and any(prior[k] != binding[k] for k in ('repository_id', 'platform')):
        raise WorkspaceBindingError('Git baseline belongs to another repository or platform')
    executable = config.get('ibcmd')
    shared = config.get('shared_native_directory') if git_only else None
    if completing:
        from crs_tools.workspace import baseline_completion
        try:
            result = baseline_completion.promote(cache, prior, config, repository)
        except (ValueError, KeyError, ET.ParseError, OSError) as exc:
            raise WorkspaceBindingError('Cannot complete partial Git baseline: '+str(exc)) from exc
    else:
        with timed('baseline.reuse'):
            result = reuse_current(cache, directory, allow_partial=allow_partial, shared=shared, **binding)
    if result is not None and staged and resume:
        # A forced exit can split activation of the durable Git tree and disposal of its XML.
        with cache.locked():
            sync = config['environment_sync']
            settings = dict(git_export={k:sync[k] for k in ('git_directory','environment')},
                            cf_exporter=config.get('cf_exporter'), executable=executable,
                            workspace_layout='git', shared_native_directory=shared)
            checkpoint = initial_export.Checkpoint(cache, saved, settings, False)
            files, _ = checkpoint.obtain(None)
            if export.fingerprint(files) != result['xml_fingerprint']:
                raise initial_export.InitialExportError()
            checkpoint.finish()
    if result is not None and not staged:
        repository.check_version(binding['repository_version'])
    elif result is None and staged:
        raise initial_export.InitialExportError()
    elif result is None and prior and not (git_only and directory is not None):
        from crs_tools.workspace import partial_delta
        complete_git = git_only and 'git_xml' in prior and prior.get('kind') == 'complete'
        if complete_git or (allow_partial and prior.get('kind') == 'partial'
                            and (git_only or (prior.get('working_directory') and
                                 editable_directory(prior) == Path(directory).resolve()))):
            result = partial_delta.refresh(repository, cache, prior, binding, config)
            result['reused'] = False
    if result is not None and git_only and result.get('working_directory'):
        _detach_clean_workspace(cache, result)
    if result is None:
        if git_only and directory is not None:
            raise ValueError('Refresh and verify the existing editable baseline before switching to Git')
        from crs_tools.compiler import ibcmd_runtime

        if not resume:
            try:
                if config.get('cf_exporter') and not allow_partial:
                    platform_export.executable_path(config['cf_exporter'])
                else:
                    ibcmd_runtime.require(executable or '')
            except ValueError as error:
                raise WorkspaceCompilerError(str(error)) from error
        sync = config.get('environment_sync') or {}
        git_export = git_only and sync.get('source_directory') and sync.get('git_directory')
        with timed('native.refresh'):
            state = saved if resume or resume_partial else shared_native.refresh_workspace(
                repository, cache.directory, binding, config, temporary_cf=bool(git_export))
        options = dict(cache_directory=config['cache_directory'], generation=state['generation'],
                       expected_binding=binding,
                       executable=executable, working_directory=directory, allow_partial=allow_partial,
                       compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
        if config.get('cf_exporter') and not allow_partial:
            options['cf_exporter'] = config['cf_exporter']
        if git_only:
            options['workspace_layout'] = 'git'
            if shared and not allow_partial:
                options['shared_native_directory'] = shared
            if git_export:
                options['git_export'] = {k:sync[k] for k in ('git_directory','environment')}
        if cache.auto_remove_previous_cf:
            options['auto_remove_previous_cf'] = True
        if not resume and not (expected and git_export and expected.get('action') == 'initialize'):
            repository.check_version(binding['repository_version'])
        with timed('xml.initialize'):
            result = dict(initialize(options), reused=False)
    if 'git_xml' in result and shared:
        shared_native.SharedCache(cache.directory, shared).release_previous(result['repository_version'])
    return workspace_result(cache, result, config, shared, executable)


def workspace_result(cache, result, config, shared, executable):
    """Keep local recovery and a live initialization on the same public contract."""
    if 'git_xml' in result:
        for key in ('baseline_directory', 'coverage_file', 'manifest_file', 'coverage_ref', 'type_index_ref', 'inventory_schema'):
            result.pop(key, None)
        cf = cache.directory/'generations'/result['cache_generation']/'base.cf'
        if shared and not cf.is_file():
            result.pop('base_cf', None)
            result['cf_storage'] = 'shared'
    result['compiler_settings'] = dict(backend='ibcmd', executable=executable,
                                       cache_directory=config['cache_directory'], use_git=False)
    return result


def initialize(request, *, require_dump_info=False):
    if not isinstance(request.get('allow_partial',False),bool):raise ValueError('allow_partial must be boolean')
    if request.get('allow_partial'):
        from crs_tools.workspace import partial_workspace
        return partial_workspace.initialize(request)
    cache=repository_cache.Cache(request['cache_directory'],
                                 auto_remove_previous_cf=request.get('auto_remove_previous_cf',False))
    with cache.locked():
        state,cf=cache.load_state(expected_binding=request.get('expected_binding'))
        if request['generation']!=state['generation']:raise ValueError('Cache changed before baseline initialization')
        key=uuid.uuid4().hex
        folder=cache.directory/'baselines'/key
        working=Path(request['working_directory']).resolve() if request.get('working_directory') else cache.directory/'workspaces'/key/'xml'
        if working==cache.directory or working in cache.directory.parents:raise ValueError('Working XML cannot contain the repository cache')
        for protected in (cache.directory/'baselines',cache.directory/'generations'):
            if working==protected or protected in working.parents:raise ValueError('Working XML cannot be inside immutable snapshots')
        original=None
        git_only = request.get('workspace_layout') == 'git'
        if not git_only and working.exists():
            from crs_tools.exports.partial_vendor_support import embedded_bindings
            _,original,original_records,root=export.inventory(working,file_backed=True)
            if root['id']!=state['root_id']:
                raise ValueError('Existing XML has a different base version; initialize before edits or supply a known historical baseline')
            verify_complete_versions(original,state,embedded_bindings(original,original_records),
                error='Existing XML has a different base version; initialize before edits or supply a known historical baseline')
        xml=folder/'xml'
        checkpoint = None
        if git_only and request.get('git_export'):
            checkpoint = initial_export.Checkpoint(cache, state, request, require_dump_info)
            xml = checkpoint.xml
        else:
            folder.mkdir(parents=True)
        options=dict(compiler=dict(backend='ibcmd',executable=request['executable'],base_cf=str(cf)),
                     compiler_timeout_seconds=request.get('compiler_timeout_seconds'))
        def produce(target):
            if request.get('cf_exporter'):
                platform_export.export(cf, target, request['cf_exporter'], request.get('compiler_timeout_seconds') or 240)
                return True
            with ibcmd_backend.Compiler(options) as compiler:
                from crs_tools.exports import platform_fallback
                if platform_fallback.configuration(compiler, cf, target, state) is None and platform_export.fallback_tool():
                    return True
            return require_dump_info

        files = None
        if checkpoint:
            files, require_dump_info = checkpoint.obtain(produce)
        else:
            with timed('xml.export'):
                require_dump_info = produce(xml)
        verified,verified_cf=cache.load_state()
        if verified!=state or verified_cf!=cf:raise ValueError('Cache changed during baseline export')
        with timed('xml.inventory'):
            _,files,records,root=export.inventory(xml,file_backed=True,files=files)
        feature=None
        if git_only and request.get('shared_native_directory') and 'ConfigDumpInfo.xml' in files:
            store=shared_native.SharedCache(cache.directory,request['shared_native_directory'])
            feature=shared_native.root_feature(state,store)
        with cache.open_image(verified,verified_cf) as image:
            with timed('xml.streams'):
                bindings=require_complete_export(image,records,files,root_feature=feature)
            with timed('xml.versions'):
                evidence=export_version_evidence(state,image,records,root,files,bindings,
                    error='Baseline export differs from repository versions',require_dump_info=require_dump_info,
                    root_feature=feature)
            name=standalone_exchange.PATH;stream=bindings.get(name)
            needs_restore=stream is not None and standalone_exchange.settings_need_restore(files[name],image[stream])
        if needs_restore:
            from crs_tools.changes.partial_incoming import restore_complete_source
            restore_complete_source(options,cf,xml,state,files,records,stream)
            if checkpoint:
                checkpoint.restored_settings(files)
        created=not git_only and original is None
        if created:
            working.parent.mkdir(parents=True,exist_ok=True)
            working.mkdir()
            write_files(working,files,exclusive=True,file_backed=True)
        elif not git_only and export.fingerprint(export.index_files(working))!=export.fingerprint(original):
            raise ValueError('Working XML changed during baseline initialization')
        manifest=dict(schema=1,baseline_id=key,repository_id=state['repository_id'],root_id=state['root_id'],
                      platform=state['platform'],repository_version=state['repository_version'],cache_generation=state['generation'],
                      cf_sha256=limits.file_digest(cf),xml_fingerprint=export.fingerprint(files),
                      working_directory=str(working),working_directory_created=created)
        if git_only:manifest.update(git_layout())
        if feature:manifest['root_feature']=feature
        if evidence:manifest['version_evidence']=evidence
        if xml != folder/'xml':
            rows = _file_rows(files)
            manifest.update(kind='complete',file_count=len(rows))
            from crs_tools.exports import complete_types, xml_inventory
            definitions = {oid:{k:r[k] for k in ('path','name','kind')} for oid,r in records.items()}
            with timed('xml.bindings'):
                inventory = xml_inventory.complete(state, rows, definitions, bindings)
                types = complete_types.from_records(records)
            with timed('xml.publish'):
                result = baseline_publication.publish_initial_git(cache,folder,manifest,request['git_export'],xml,rows,
                                                                  types=types, inventory=inventory)
            checkpoint.finish()
            return result
        return baseline_publication.publish(cache,folder,manifest)


def run(request):
    if request['mode']=='plan_partial':
        from crs_tools.build import partial_compilation
        return partial_compilation.plan_xml(request)
    if request['mode']=='prepare_partial':
        from crs_tools.build import partial_preparation
        return partial_preparation.prepare(request)
    if request['mode']=='bind_partial':
        from crs_tools.build import partial_preparation
        return partial_preparation.validate(request)
    if request['mode']=='compile_partial':
        from crs_tools.build import partial_compilation
        return partial_compilation.compile_xml(request)
    if request['mode']=='adopt_partial':
        from crs_tools.workspace import partial_workspace
        return partial_workspace.initialize(request,adopt=True)
    if request['mode']=='materialize':
        from crs_tools.workspace import partial_workspace
        return partial_workspace.materialize(request)
    if request['mode']=='initialize':return initialize(request,require_dump_info=True)
    if request['mode']=='read':
        if not isinstance(request.get('verify_all_files',False),bool):raise ValueError('verify_all_files must be boolean')
        result=read(request['cache_directory'],verify_all_files=request.get('verify_all_files',False))
        if request.get('working_directory') and Path(request['working_directory']).resolve()!=editable_directory(result).resolve():
            raise ValueError('Use the active baseline working_directory or supply an explicit XML baseline')
        return result
    if request['mode']=='advance':return advance(request,require_dump_info=True)
    raise ValueError('Unknown baseline mode')
