"""Build the XML inputs of a local environment snapshot from pinned CRS reads."""
import base64
import json
from hashlib import sha256
from crs_tools.compiler import platform_export
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import git_baseline
from crs_tools.workspace import extension_xml_delta
from crs_tools.exports.platform_extension import extension_identity as _extension_identity, verify_extension
from crs_tools.build import extension_refresh
from crs_tools.exports.platform_extension import verify_properties
from crs_tools.exports import partial_baseline
from crs_tools.workspace.timing import entering, stage as timed


def check_extensions(main, extensions, executable, timeout):
    images = {}
    for source, platform in extensions:
        image, name = _extension_identity(source, platform)
        if name.casefold() in images:
            raise ValueError('Duplicate extension name')
        images[name.casefold()] = (source, image, name)
    with TemporaryDirectory(prefix='verify-', dir=main.parent) as temp, \
            entering('platform.load', platform_export.loaded(main, Path(temp), executable, timeout)) as session:
        session.check_extensions(images.values())
        for i, (source, image, name) in enumerate(images.values()):
            saved = Path(temp) / (str(i) + '.cfe')
            session.save(saved, extension=name, step='verify')
            verify_extension(source, image, saved)


def export_extension(source, xml, platform, executable, timeout, basis):
    image, name = _extension_identity(source, platform)
    # Only a new file database, without a repository connection or an existing session.
    with TemporaryDirectory(prefix='conversion-', dir=source.parent) as temp:
        work = Path(temp)
        saved = work / 'result.cfe'

        with entering('platform.load', platform_export.loaded(source, work, executable, timeout, extension=name)) as session:
            return _project_extension(session, source, xml, image, name, basis, work, saved)


def _project_extension(session, source, xml, image, name, basis, work, saved):
    projection = None
    if basis is not None:
        fallback_stage = 'inventory'

        def incremental(directory):
            nonlocal fallback_stage
            fallback_stage = session.tool
            session.dump(directory, update=True)
            fallback_stage = 'verification'

        try:
            projection = extension_xml_delta.project(basis, source, image, work/'delta', incremental, tool=session.tool)
        except (ValueError, KeyError, ET.ParseError):
            # Never overlay a full export on rejected or incomplete platform output.
            projection = None
    if projection is None:
        xml.mkdir()
        session.dump(xml)
        root = ET.parse(xml / 'Configuration.xml')
    else:
        root = ET.fromstring(projection[0].blob('Configuration.xml'))
    props = root.find('{*}Configuration/{*}Properties')
    verify_properties(props, name, image)
    session.save(saved, step='verify')
    proof = verify_extension(source, image, saved)
    if projection is not None:
        proof.update(projection[2])
    elif basis is not None:
        proof.update(mode='full_fallback', fallback_stage=fallback_stage)
    return proof, projection


def module_replacements(coverage, state, oid, streams, read):
    """Prove that the scoped export changes only BSL in existing stream slots."""
    owner = coverage['objects'][oid]
    if owner['representation'] != 'exported' or not streams:
        return None
    outputs = {}
    for key in owner['entries']:
        for name in coverage['entries'][key]['outputs']:
            if name in outputs or coverage['files'][name]['owner_ids'] != [oid]:
                return None
            outputs[name] = key
    actual = {row['name']: row['after']['sha256'] for row in read['native']['streams']}
    body = actual.pop('$body', None)
    if body != state['entries'][oid] or actual.keys() != state['objects'][oid]['externals'].keys():
        return None
    if any(actual[key] != state['entries'][key] for key in actual.keys() - streams):
        return None
    files = read['representation'].get('files', [])
    if len(files) != len(outputs) or {row['path'] for row in files} != outputs.keys():
        return None
    replacements = {}
    for row in files:
        name = row['path']
        if row['sha256'] == coverage['files'][name]['sha256']:
            continue
        if not name.endswith('.bsl') or outputs[name] not in streams:
            return None
        raw = base64.b64decode(row['data'], validate=True)
        if len(raw) != row['size'] or sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('Scoped module proof differs from its bytes')
        replacements[name] = raw
    if {outputs[name] for name in replacements} != streams:
        return None
    return replacements


def module_delta(repository, row, config, folder, cache, header):
    """Use only the cache metadata. Never advance the native generation here."""
    from crs_tools.cache import repository_cache
    from crs_tools.repository.repository_objects import RepositoryObjects
    from crs_tools.build.repository_xml_view import RepositoryXMLView

    old = row.get('prior')
    if (not old or old['coverage'] != 'partial' or header.get('kind') != 'partial'
            or header['repository_version'] != old['repository_version']):
        return None
    state = cache.load_index()
    if any(header[k] != state[k] for k in ('repository_id','repository_version','root_id','platform','cf_sha256')) or (
            header['cache_generation'] != state['generation'] or header['root_id'] != old['root_id']):
        return None
    binding = dict(repository_id=row['repository_id'], platform=config['platform'],
                   repository_version=row['repository_version'], base_version=header['repository_version'])
    changed, removed, size = repository.context_delta(binding['base_version'], binding['repository_version'], row['number'])
    if removed or not changed or not changed.keys() <= state['objects'].keys():
        return None
    plan, _, records, _ = cache.plan_delta(binding, state, None, changed, removed)
    if plan['removed_entries'] or {r['object_id'] for r in plan['fetch']} != changed.keys():
        return None
    base = cache.directory / 'baselines' / header['baseline_id']
    coverage = partial_baseline.verify(base, header)
    files = coverage['files']
    if 'ConfigDumpInfo.xml' in files or snapshot.index_hash(files) != old['index_sha256']:
        return None
    replacements = {}
    for request in plan['fetch']:
        oid = request['object_id']
        streams = {s['name'] for s in request['streams']}
        if (not streams or records[oid]['externals'].keys() != state['objects'][oid]['externals'].keys()
                or not all(any(name.endswith('.bsl') for name in coverage['entries'][key]['outputs'])
                           for key in streams)):
            return None
        with TemporaryDirectory(dir=folder) as work:
            view = RepositoryXMLView(RepositoryObjects(repository.session, work),
                                     dict(object_id=oid, format='xml', scoped=True))
            read = view.read(config['ibcmd'])
        if read['repository_version'] != binding['repository_version']:
            raise ValueError('Repository advanced during module export')
        updates = module_replacements(coverage, state, oid, streams, read)
        if not updates or updates.keys() & replacements.keys():
            return None
        replacements.update(updates)
    return module_tree(old, row, files, replacements, size)


def module_tree(old, row, files, replacements, size):
    for name, raw in replacements.items():
        files[name] = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
    meta = dict(old, number=row['number'], repository_version=row['repository_version'],
                index_sha256=snapshot.index_hash(files))
    tree = meta.pop('tree')
    return (meta, snapshot.TreeDelta(tree, replacements), files), dict(
        mode='module_delta', changed_files=len(replacements), delta_metadata_bytes=size)


def partial_component(folder, *, profile, endpoint, number, binding=None):
    """Use the verified immutable coverage map, never the sparse working copy."""
    folder = Path(folder)
    if binding is None:
        if (folder/'manifest.json').is_file():
            binding = json.loads((folder / 'manifest.json').read_bytes())
        else:
            from crs_tools.workspace import repository_baseline
            binding = repository_baseline.header(folder.parent.parent)
            if binding['baseline_id'] != folder.name or 'git_xml' not in binding:
                raise ValueError('Missing requested Git baseline')
    if binding.get('kind') != 'partial':
        raise ValueError('Expected a partial baseline')
    data = partial_baseline.verify(folder, binding)
    return git_baseline.component(profile=profile, endpoint=endpoint, number=number, binding=binding,
                                  directory=git_baseline.source(folder, binding), files=data['files'], coverage='partial')


def _direct_extension(repository, row, config, args, binding, previous, *, indexed=None):
    from crs_tools.workspace import extension_sqlite_delta
    with timed('sqlite_xml.' + row['path']):
        projection = extension_sqlite_delta.project(row, config, binding, previous, indexed=indexed)
    if isinstance(projection, extension_xml_delta.PendingForms):
        return None, projection
    if projection is None:
        return None, None
    repository.check_version(row.get('head_version', binding['repository_version']))
    return _extension_component(row, args, binding, *projection), None


def _historical(repository, row, config, folder, args):
    """Project this revision without publishing an intermediate native generation."""
    from crs_tools.workspace import revision_delta
    history = revision_delta.check(repository, row, config)
    if row['kind'] == 'cf':
        result = revision_delta.configuration(repository, history, row, config, folder, args)
    else:
        binding = dict(repository_id=row['repository_id'], repository_version=row['repository_version'],
                       platform=config['platform'])
        with revision_delta.extension(repository, history, row, config, folder, binding) as (old, new, delta):
            result = _historical_extension(repository, row, config, folder, args, binding, old, new, delta)
            repository.check_version(row['head_version'])
            return result
    repository.check_version(row['head_version'])
    return result


def _historical_extension(repository, row, config, folder, args, binding, old, new, delta):
    from crs_tools.workspace import extension_module_delta
    root = row['prior']['root_id']
    if delta and delta['base_version'] == row['preceding']['repository_version']:
        row = dict(row, prior=row['preceding'])
    pending = None
    if delta and delta['base_version'] == row['prior']['repository_version']:
        target = dict(binding, root_id=root, **delta)
        projected = extension_module_delta.refresh(repository, row, config, folder, native_delta=target,
                                                  indexes=(old, new))
        if projected is not None:
            return module_tree(row['prior'], row, *projected)
        if not delta['removed_ids']:
            indexed = extension_refresh.projection_records(new, root, binding['platform'])
            result, pending = _direct_extension(repository, row, config, args, target,
                                                (delta['base_version'], old), indexed=indexed)
            if result is not None:
                return result
    source = folder / 'source.cfe'
    result = extension_refresh.from_archive(repository, source, binding, new, expected_root=root,
                                            history_number=row['number'], delta=delta)
    return _extension_xml(row, config, folder, args, source, result, pending, previous_index=old)


def frozen_component(config, row, pin):
    """Export a verified, locally staged version even when the depot has moved on."""
    from crs_tools.workspace import repository_baseline
    directory = Path(config['cache_directory'])
    header = repository_baseline.header(directory)
    if (header['baseline_id'] != pin['baseline_id'] or header['platform'] != config['platform']
            or any(header[k] != row[k] for k in ('repository_id', 'repository_version'))
            or header['root_id'] != pin['root_id']):
        raise ValueError('Active XML baseline changed')
    return _frozen(directory, header, dict(profile=row['profile'], endpoint=config['url'], number=row['number']))


def _frozen(directory, header, args):
    from crs_tools.workspace import repository_baseline
    base = directory / 'baselines' / header['baseline_id']
    if header.get('kind') == 'partial':
        return partial_component(base, binding=header, **args), {}
    files = repository_baseline.complete_inventory(base, header)
    return git_baseline.component(**args, binding=header, directory=git_baseline.source(base, header),
                                  files=files, coverage='complete'), {}


def export_component(repository, row, config, folder):
    args = dict(profile=row['profile'], endpoint=config['url'], number=row['number'])
    if row.get('historical'):
        return _historical(repository, row, config, folder, args)
    if row['kind'] == 'cf':
        from crs_tools.cache import repository_cache
        from crs_tools.workspace import repository_baseline
        cache = repository_cache.Cache(config['cache_directory'])
        if repository_cache.repository_binding(repository) != dict(
                repository_id=row['repository_id'], repository_version=row['repository_version'],
                platform=config['platform']):
            raise ValueError('Main configuration changed before export')
        working = None if config.get('environment_sync') else cache.directory / 'workspaces' / ('sync-' + row['repository_version'])
        if (cache.directory / 'baseline.json').is_file():
            header = repository_baseline.header(cache.directory)
            if header['repository_id'] != row['repository_id'] or header['platform'] != config['platform']:
                raise ValueError('Another repository owns the configured CF cache')
            if header['repository_version'] == row['repository_version']:
                return _frozen(cache.directory, header, args)
            if header.get('kind') != 'partial':
                raise ValueError('Refresh the active full CF baseline before synchronizing')
            if header.get('workspace_layout') == 'git':
                working = None
            elif config.get('shared_sources') or Path(header['working_directory']).resolve() != (
                    cache.directory / 'workspaces' / ('sync-' + header['repository_version'])).resolve():
                raise ValueError('Migrate the editable workspace with workspace.init or use a separate cache')
            else:
                delta = module_delta(repository, row, config, folder, cache, header)
                if delta is not None:
                    return delta
        params = dict(allow_partial=True)
        if working is not None:
            params['directory'] = str(working)
        result = repository_baseline.initialize_workspace(repository, params, config)
        return partial_component(cache.directory / 'baselines' / result['baseline_id'], **args), {}

    source = folder / 'source.cfe'
    binding = None
    previous = None
    if row.get('prior') and config.get('shared_native_directory'):
        def retain_previous(base, index):
            nonlocal previous
            previous = base, index

        # Advance a warm native cache even when only BSL must be projected to Git.
        with timed('native.' + row['path']):
            binding = extension_refresh.refresh(repository, None, None, expected=row, config=config, work=folder,
                                                cached_only=True, retain_previous=retain_previous)
    if row.get('prior'):
        from crs_tools.workspace import extension_module_delta
        with timed('delta.' + row['path']):
            result = extension_module_delta.refresh(repository, row, config, folder, native_delta=binding)
        if result is not None:
            return module_tree(row['prior'], row, *result)
    pending = None
    if previous:
        result, pending = _direct_extension(repository, row, config, args, binding, previous)
        if result is not None:
            return result
    if binding is None:
        with timed('native.' + row['path']):
            binding = extension_refresh.refresh(repository, None, source, expected=row, config=config)
    else:
        with timed('container.' + row['path']):
            binding = extension_refresh.materialize_cached(repository, source, binding)
    result = _extension_xml(row, config, folder, args, source, binding, pending)
    if pending is not None:
        repository.check_version(binding['repository_version'])
    return result


def _extension_xml(row, config, folder, args, source, binding, pending=None, *, previous_index=None):
    from crs_tools.workspace.repository_baseline import WorkspaceCompilerError
    tool = platform_export.extension_tool(config)
    if not tool or not Path(tool).is_file():
        raise WorkspaceCompilerError('CFE sync requires a configured platform_tool or runtime.designer')
    xml = folder / 'xml'
    if not pending and not row.get('historical') and row.get('preceding'):
        preceding = row['preceding']
        if (preceding['number'] + 1 != row['number']
                or any(preceding[k] != row['prior'][k] for k in snapshot.BINDING)):
            raise ValueError('Unverified previous extension tree')
        row = dict(row, prior=preceding)
    basis = pending or extension_xml_delta.baseline(row, config, binding)
    if basis is not None and previous_index is not None:
        basis = extension_xml_delta.HistoricalBasis(basis, previous_index)
    with timed(platform_export.tool_name(tool)+'.'+row['path']):
        proof, projection = export_extension(source, xml, binding['platform'], tool,
                                             config['compiler_timeout_seconds'], basis)
    directory, files = projection[:2] if projection else (xml, partial_baseline.scan(xml, file_backed=True))
    return _extension_component(row, args, binding, directory, files, proof)


def _extension_component(row, args, binding, directory, files, proof):
    return git_baseline.component(**args, extension=row['path'].split('/')[-1], binding=binding,
                              directory=directory, files=files, coverage='complete'), proof
