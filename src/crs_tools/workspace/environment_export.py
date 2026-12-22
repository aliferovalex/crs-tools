"""Build the XML inputs of a local environment snapshot from pinned CRS reads."""
import base64
import json
from hashlib import sha256
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import git_baseline
from crs_tools.changes import extension_image
from crs_tools.build import extension_refresh
from crs_tools.changes import extension_properties
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata
from crs_tools.exports import partial_baseline
from crs_tools.workspace.timing import stage as timed


def verify_extension(source, image, saved):
    """Designer may recompress members. It must preserve every decoded record."""
    after = extension_image.read(saved)
    if (after.manifest.root_id != image.manifest.root_id
            or after.manifest.storage_format != image.manifest.storage_format
            or after.records.keys() != image.records.keys()):
        raise ValueError('Designer changed extension identity or record set')
    changed = [key for key, digest in image.records.items() if after.records[key] != digest]
    if changed:
        with extension_image.open_records(source, image) as left, extension_image.open_records(saved, after) as right:
            if any(left[key] != right[key] for key in changed):
                raise ValueError('Designer changed native record contents')
    return dict(records=len(image.records), recompressed=len(changed))


def _extension_identity(source, platform):
    image = extension_image.read(source)
    root = image.manifest.root_id
    with extension_image.open_records(source, image) as records:
        docs = extension_image.validate_root(records[root], root)
        common = native_configuration_reader.structural_common_properties(
            docs, root, platform, include_extension=True)
        name = native_metadata.val(common[2])
    if not re.fullmatch(r'[^\W\d]\w*', name):
        raise ValueError('Invalid native extension name')
    return image, name


def _designer(work, executable, timeout):
    db = work / 'db'
    def run(step, *args):
        log = work / (step + '.log')
        result = subprocess.run([executable, *args, '/DisableStartupDialogs', '/DisableStartupMessages',
                                 '/Out', str(log)], cwd=work, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError('Local Designer failed at ' + step + ' (exit ' + str(result.returncode) + ')')

    run('create', 'CREATEINFOBASE', 'File=db;Locale=ru_RU;')
    args = ('DESIGNER', '/F', str(db))
    return run, args


def check_extensions(main, extensions, executable, timeout):
    with TemporaryDirectory(prefix='designer-', dir=main.parent) as temp:
        work = Path(temp)
        run, args = _designer(work, executable, timeout)
        run('load-main', *args, '/LoadCfg', str(main))
        run('update-main', *args, '/UpdateDBCfg')
        images = {}
        for source, platform in extensions:
            image, name = _extension_identity(source, platform)
            if name.casefold() in images:
                raise ValueError('Duplicate extension name')
            images[name.casefold()] = (source, image, name)
            run('load', *args, '/LoadCfg', str(source), '-Extension', name)
        run('apply', *args, '/CheckCanApplyConfigurationExtensions')
        for i, (source, image, name) in enumerate(images.values()):
            saved = work / (str(i) + '.cfe')
            run('verify', *args, '/DumpCfg', str(saved), '-Extension', name)
            verify_extension(source, image, saved)


def designer_export(source, xml, platform, executable, timeout):
    image, name = _extension_identity(source, platform)
    # Only a new file database, without a repository connection or an existing session.
    with TemporaryDirectory(prefix='designer-', dir=source.parent) as temp:
        work = Path(temp)
        saved = work / 'result.cfe'

        run, args = _designer(work, executable, timeout)
        xml.mkdir()
        run('load', *args, '/LoadCfg', str(source), '-Extension', name)
        run('export', *args, '/DumpConfigToFiles', str(xml), '-Extension', name, '-Format', 'Hierarchical')
        props = ET.parse(xml / 'Configuration.xml').find('{*}Configuration/{*}Properties')
        if props is None or props.findtext('{*}Name') != name:
            raise ValueError('Designer returned another extension')
        mode = props.findtext('{*}ConfigurationExtensionCompatibilityMode', '')
        if extension_properties.compatibility_number(mode) != image.manifest.storage_format:
            raise ValueError('Designer XML disagrees with the extension compatibility mode')
        run('verify', *args, '/DumpCfg', str(saved), '-Extension', name)
        return verify_extension(source, image, saved)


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


def _historical(repository, row, config, folder, args):
    """Rebuild only this revision in isolated storage. Never switch the active cache."""
    from crs_tools.changes.native_history import History
    from crs_tools.build import historical_cf
    from crs_tools.cache import repository_cache
    from crs_tools.workspace import repository_baseline

    number, version = row['number'], row['repository_version']
    history = History(repository.session, repository.work)
    if repository.repository_id() != row['repository_id']:
        raise ValueError('Historical repository identity changed')
    archive = folder / 'version.bin'
    root = historical_cf.download(history, number, version, archive)
    if root != row['prior']['root_id']:
        raise ValueError('Historical archive has another root')
    binding = dict(repository_id=row['repository_id'], repository_version=version, platform=config['platform'])
    if row['kind'] == 'cfe':
        source = folder / 'source.cfe'
        result = extension_refresh.from_archive(repository, source, binding, archive,
                                                expected_root=root, history_number=number)
        return _extension_xml(row, config, folder, args, source, result)

    cache = repository_cache.Cache(folder / 'history')
    records, headers, image, streams = historical_cf.decode(archive, root, config['platform'])
    state = dict(binding, root_id=root, objects=records)
    receipt = cache.publish(image, state, file_backed=True, packed_streams=streams, headers=headers,
                            verify=lambda: history.check_version_identities({number: version}, first=number, last=number))
    basis = repository_baseline.initialize(dict(cache_directory=str(cache.directory), workspace_layout='git',
        generation=receipt['generation'], executable=config['ibcmd'], allow_partial=row['prior']['coverage']=='partial'))
    base = cache.directory / 'baselines' / basis['baseline_id']
    if basis.get('kind') == 'partial':
        return partial_component(base, binding=basis, **args), {}
    files = repository_baseline.complete_inventory(base, basis)
    return git_baseline.component(**args, binding=basis, directory=base/'xml', files=files, coverage='complete'), {}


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
                base = cache.directory / 'baselines' / header['baseline_id']
                if header.get('kind') == 'partial':
                    return partial_component(base, binding=header, **args), {}
                files = repository_baseline.complete_inventory(base, header)
                return git_baseline.component(**args, binding=header, directory=git_baseline.source(base, header),
                                          files=files, coverage='complete'), {}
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

    if row.get('prior'):
        from crs_tools.workspace import extension_module_delta
        with timed('delta.' + row['path']):
            result = extension_module_delta.refresh(repository, row, config, folder)
        if result is not None:
            return module_tree(row['prior'], row, *result)
    source = folder / 'source.cfe'
    with timed('native.' + row['path']):
        binding = extension_refresh.refresh(repository, None, source, expected=row)
    return _extension_xml(row, config, folder, args, source, binding)


def _extension_xml(row, config, folder, args, source, binding):
    xml = folder / 'xml'
    with timed('designer.' + row['path']):
        proof = designer_export(source, xml, binding['platform'], config['designer'], config['compiler_timeout_seconds'])
    return git_baseline.component(**args, extension=row['path'].split('/')[-1], binding=binding,
                              directory=xml, files=partial_baseline.scan(xml, file_backed=True), coverage='complete'), proof
