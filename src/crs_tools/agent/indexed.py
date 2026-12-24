"""Project edits of existing objects into the normal partial compiler and verifier."""
from pathlib import Path
from tempfile import TemporaryDirectory

from crs_tools.agent import partial as agent_partial
from crs_tools.formats import cf_records
from crs_tools.exports import configuration_export as export
from crs_tools.storage import frozen_inputs
from crs_tools.workspace import git_baseline
from crs_tools.build import indexed_cf, direct_xml, partial_preparation
from crs_tools.agent import reports
from crs_tools.exports import partial_baseline as partial
from crs_tools.changes import partial_cf
from crs_tools.storage import partial_snapshot
from crs_tools.cache import repository_cache as cache
from crs_tools.storage import workspace_index


class NotApplicable(ValueError):
    """Only a different edit shape may use the existing structural or donor path."""


def available(params, config):
    import shutil
    if 'object_id' not in params or 'cache_directory' not in config or params.keys() & {'form_cf','resource_cf','base_cfe'}:
        return False
    directory = Path(config['cache_directory'])
    if not (directory/workspace_index.DATABASE).is_file() and not config.get('shared_native_directory'):
        return False
    basis = agent_partial.baseline(config)
    if not basis or (basis.get('git_xml') and not shutil.which('git')):
        return False
    return basis.get('workspace_layout') in ('sparse', 'git')


def _selection(data, scan):
    owners = set()
    for name in scan:
        row = data['files'].get(name)
        if row and row['sha256'] == scan[name]['sha256']:
            continue
        if not row or len(row['owner_ids']) != 1:
            raise NotApplicable('Indexed preparation requires existing single-owner files')
        owners.update(row['owner_ids'])
    if data['root_id'] in owners or any(not data['objects'][i]['definition'] for i in owners):
        raise NotApplicable('Indexed preparation requires existing declared objects')
    return owners


def _providers(data, working, scan, owners):
    definitions = {data['objects'][i]['definition']['path']:i for i in owners}
    def documents():
        for name,row in scan.items():
            if not name.endswith('.xml') or data['files'][name]['sha256'] == row['sha256']:
                continue
            raw = frozen_inputs.frozen_bytes(working, name, row)
            if name in definitions:
                oid = definitions[name]
                definition = data['objects'][oid]['definition']
                node = partial.metadata_xml(raw, oid)
                if (node.tag != export.Q+definition['kind'] or
                        node.findtext(export.Q+'Properties/'+export.Q+'Name') != definition['name']):
                    raise NotApplicable('Indexed preparation cannot change registration')
            yield raw
    return partial_cf.xml_providers(data, documents())


def _files(data, entries):
    names = {path for key in entries for path in data['entries'][key]['outputs']}
    if 'ConfigDumpInfo.xml' in data['files']:
        names.add('ConfigDumpInfo.xml')
    files = {path: data['files'][path] for path in names}
    links = data.get('shared_directories', {})
    partial_snapshot.bind(files, {p:links[p] for name in files for p in partial_snapshot.parents(name) if p in links})
    return files


def _write_file(destination, name, raw):
    path = destination/name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def _project_files(source, destination, files):
    def write(name, raw):
        _write_file(destination, name, raw)

    if isinstance(source, git_baseline.Tree):
        source.read_files(files, write)
    else:
        for name, row in files.items():
            write(name, frozen_inputs.frozen_bytes(source, name, row))


def _project(directory, basis, state, data, image, packed, edited, ids, working, scan):
    """Issue fresh identities for the temporary generation and its sparse XML."""
    objects = {i:state['objects'][i] for i in ids}
    identity = {key:state[key] for key in ('repository_id','repository_version','root_id','platform')}
    local = cache.Cache(directory/'cache')
    # Keep header versions even for root externals excluded from the compiler image.
    local.publish(image, dict(identity, objects=objects), packed_streams=packed)
    state = local.load_index()
    generation = state['generation']
    folder = local.directory/'baselines'/generation
    xml = folder/'xml'
    files = _files(data, image)
    source = git_baseline.source(Path(basis['manifest_file']).parent, basis)
    _project_files(source, xml, files)
    # The verified copies are regular files outside any source NTFS junction.
    files = {name: dict(row) for name, row in files.items()}
    target = directory/'working'
    # Omitted files of a selected owner are never implicit removals.
    for name in set(files)-scan.keys()-{'ConfigDumpInfo.xml'}:
        if edited.intersection(files[name]['owner_ids']):
            _write_file(target, name, frozen_inputs.frozen_bytes(xml, name, files[name]))
    if any(name not in files and row['sha256'] != data['files'][name]['sha256']
           for name,row in scan.items()):
        raise ValueError('Edited file is outside the projected record set')
    for name in files.keys() & scan.keys():
        _write_file(target, name, frozen_inputs.frozen_bytes(working, name, scan[name]))
    owners = {i:dict(data['objects'][i], entries=[k for k in data['objects'][i]['entries'] if k in image])
              for i in ids}
    projected = dict(data, files=files, shared_directories={}, objects=owners,
                     entries={k:data['entries'][k] for k in image}, vendor_support={},
                     cache_generation=generation, cache_index_sha256=local.index_checksum(generation),
                     cf_sha256=state['cf_sha256'])
    projected.pop('opaque_vendor_streams', None)
    checksum = cache.digest(workspace_index.store(folder/workspace_index.XML, projected))
    marker = dict(schema=1, baseline_id=generation, coverage_sha256=checksum)
    for path in (xml,target):
        partial.json_file(path/partial.MARKER, marker)
    manifest = dict(basis, baseline_id=generation, cache_generation=generation, cf_sha256=state['cf_sha256'],
                    coverage_sha256=checksum, working_directory=str(target), workspace_layout='sparse',
                    working_directory_created=True, file_count=len(files), object_count=len(owners))
    manifest.pop('git_xml', None)
    partial.json_file(folder/'manifest.json',manifest)
    partial.json_file(local.directory/'baseline.json',dict(baseline_id=generation,
                      manifest_sha256=cache.digest((folder/'manifest.json').read_bytes())))
    return local.directory, target


def _verify_context(data, keys, records, ids):
    def read(key):
        return None, records[key]
    if not partial_cf.context(data, keys, read, read) <= ids:
        raise ValueError('Compiled edit needs additional native context')


def _direct(directory, basis, state, data, image, current, owners, working, scan, params, config, check):
    if len(owners) != 1 or not state['platform'].startswith('8.3.27.'):
        return None
    oid, = owners
    root = data['root_id']
    owner = data['objects'][oid]
    definition = owner['definition']
    kind = definition['kind']
    if kind not in ('Constant', 'CommonForm') or owner['parent_id'] != root:
        return None
    changed = [p for p in scan if scan[p]['sha256'] != data['files'][p]['sha256']]
    if len(changed) != 1:
        return None
    name, = changed
    if name == definition['path']:
        key = oid
    elif kind == 'CommonForm' and name == definition['path'][:-4]+'/Ext/Form.xml':
        key, kind = oid+'.0', 'Form'
    else:
        return None
    if key not in owner['entries'] or name not in data['entries'][key]['outputs']:
        raise ValueError('Direct XML edit has no verified owner record')
    source = git_baseline.source(Path(basis['manifest_file']).parent, basis)
    edited = frozen_inputs.frozen_bytes(working, name, scan[name])
    original = frozen_inputs.frozen_bytes(source, name, data['files'][name])
    if not direct_xml.supports(kind, original, edited):
        return None
    files = _files(data, image)
    files.pop('ConfigDumpInfo.xml', None)
    if 'Configuration.xml' not in files:
        return None
    folder = directory/'direct'
    _write_file(folder/'xml', name, original)
    _project_files(source, folder/'xml', {p:row for p,row in files.items() if p != name})
    names = {p for k in owner['entries'] for p in data['entries'][k]['outputs']}
    submitted = {p:frozen_inputs.frozen_bytes(folder/'xml', p, files[p]) for p in names if p != name}
    submitted[name] = edited
    for p,raw in submitted.items():
        _write_file(folder/'submitted', p, raw)
    scoped = dict(data, files=files, objects={k:data['objects'][k] for k in current['snapshots']},
                  entries={k:data['entries'][k] for k in image})
    root_xml = frozen_inputs.frozen_bytes(folder/'xml', 'Configuration.xml', files['Configuration.xml'])
    bound = direct_xml.bind(current, state, scoped, image, folder, config, oid, key,
                            {**submitted, 'Configuration.xml':root_xml})
    if bound is None:
        return None
    _verify_context(data, set(owner['entries']), bound.after, set(current['snapshots']))
    output = Path(params['output_directory']).resolve()
    if not output.is_dir() or any(output.iterdir()):
        raise ValueError('Direct preparation output must be a new empty directory')
    diff = reports.complete_diff(output, {name:original}, {name:edited})
    bound.review['diff_sha256'] = diff['diff_sha256']
    bound.receipt['baseline_id'] = basis['baseline_id']
    def verify():
        if reports.diff_info(output/'plan.diff')['diff_sha256'] != diff['diff_sha256']:
            raise ValueError('Direct XML diff changed')
    with TemporaryDirectory(prefix='crs-packet-',dir=output) as stage:
        dto = partial_preparation.assemble(dict(current, packet_output=Path(stage)/'packet.bin'),
                                           bound, output/'plan.diff', verify)
        check()
        packet = reports.publish_packet(output, dto, current['repository_id'], dto['source_descriptions'], config)
    result = dict(diff, baseline_kind='partial', baseline_directory=basis['baseline_directory'],
                  baseline_id=basis['baseline_id'], has_changes=True, captured=False, committed=False,
                  packet_file=packet, baseline_updated=False, baseline_refresh_required=True,
                  baseline_update_planned=False, plan=dto['review'])
    reports.publish_review(output, result)
    return result


def prepare(repository, params, config):
    source = cache.Cache(config['cache_directory'])
    with source.locked(), TemporaryDirectory(prefix='crs-indexed-') as scratch:
        basis = agent_partial.baseline(config)
        if not basis or basis.get('workspace_layout') not in ('sparse','git'):
            raise ValueError('Indexed preparation workspace changed')
        working = Path(params['directory']).resolve()
        folder = Path(basis['manifest_file']).parent
        data = partial.lookup(folder,basis)
        if 'cache_index_sha256' not in data:
            raise NotApplicable('Legacy XML coverage does not bind the native index')
        state = source.load_index(keyed=True)
        checksum = source.index_checksum(state['generation'])
        if (state['generation'] != basis['cache_generation'] or config['platform'] != state['platform']
                or data.get('cache_index_sha256') != checksum
                or any(state[k] != basis[k] for k in ('platform','repository_id','root_id','repository_version','cf_sha256'))):
            raise ValueError('XML and native snapshots do not match')
        scan = partial.scan(working)
        owners = _selection(data, scan)
        if params['object_id'] not in owners:
            raise NotApplicable('Addressed edit requires a different anchor')
        providers = _providers(data, working, scan, owners)
        image, packed, current = indexed_cf.fetch(repository,source.directory,state,data,owners,providers,
            shared=config.get('shared_native_directory'), anchor=params['object_id'],
            expected_version=params['expected_version'])
        ids = set(current['snapshots'])
        def check():
            if (partial.scan(working) != scan
                    or agent_partial.baseline(config) != basis or source.index_checksum(state['generation']) != checksum):
                raise ValueError('Indexed source or working files changed during preparation')
            # Reopen the original coverage independently of any compiler projection.
            with partial.preparation_coverage():
                partial.lookup(folder,basis)
            repository.check_version(state['repository_version'])
            return basis


        result = _direct(Path(scratch), basis, state, data, image, current, owners, working, scan,
                         params, config, check)
        if result is not None:
            return result
        directory, target = _project(Path(scratch),basis,state,data,image,packed,owners,ids,working,scan)
        local = dict(config, cache_directory=str(directory))
        projected = dict(directory=str(target), output_directory=params['output_directory'])
        def reader(req):
            if (not set(req['snapshot_ids']) <= current['snapshots'].keys()
                    or any(row['name'] not in packed for row in req['streams'])):
                raise ValueError('Insufficient addressed records')
            return current

        def verify(compiled):
            if compiled['has_changes']:
                from crs_tools.changes import partial_role_rights
                records = set(compiled.get('fragment_records', ()))
                if compiled.get('compiler') == partial_role_rights.NATIVE_EDIT:
                    records, _ = cf_records.record_fingerprints(Path(params['output_directory'])/'compiled/compiled.cf')
                    records = set(records)
                if (set(compiled.get('object_ids',())) != owners or records != image.keys()
                        or compiled.get('deleted_files') or compiled.get('kind') != 'partial-compilation'):
                    raise ValueError('Unsupported indexed compilation scope')
                keys = {key for oid in owners for key in data['objects'][oid]['entries']}
                records = cf_records.read_records(Path(params['output_directory'])/'compiled/compiled.cf',keys)
                _verify_context(data, keys, records, ids)
            return check()
        return agent_partial.prepare(projected,local,agent_partial.baseline(local),reader,verify_source=verify)
