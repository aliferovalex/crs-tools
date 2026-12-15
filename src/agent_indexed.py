"""Project edits of existing objects into the normal partial compiler and verifier."""
from pathlib import Path
from tempfile import TemporaryDirectory

import agent_partial
import cf_records
import configuration_export as export
import frozen_inputs
import git_baseline
import indexed_cf
import partial_baseline as partial
import partial_cf
import partial_snapshot
import repository_baseline
import repository_cache as cache
import workspace_index


class NotApplicable(ValueError):
    """Only a different edit shape may use the existing structural or donor path."""


def available(params, config):
    if 'cache_directory' not in config or params.keys() & {'form_cf','resource_cf','base_cfe'}:
        return False
    directory = Path(config['cache_directory'])
    if not (directory/workspace_index.DATABASE).is_file() and not config.get('shared_native_directory'):
        return False
    basis = agent_partial.baseline(config)
    if not basis:
        return False
    return basis.get('workspace_layout') == 'sparse' or (
        'object_id' in params and basis.get('workspace_layout') == 'git')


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


def _copy_file(source, destination, name, row):
    raw = frozen_inputs.frozen_bytes(source, name, row)
    path = destination/name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return raw


def _project(directory, basis, state, data, image, packed, edited, ids, working, scan, addressed):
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
    for name, row in files.items():
        _copy_file(source, xml, name, row)
        # The verified copy is a regular file, outside the source NTFS junction.
        files[name] = dict(row)
    target = directory/'working'
    if addressed:
        # An addressed selection contains only edited files, never implicit removals.
        for name in set(files)-scan.keys()-{'ConfigDumpInfo.xml'}:
            if edited.intersection(files[name]['owner_ids']):
                _copy_file(xml, target, name, files[name])
    if any(name not in files and row['sha256'] != data['files'][name]['sha256']
           for name,row in scan.items()):
        raise ValueError('Edited file is outside the projected record set')
    for name in files.keys() & scan.keys():
        _copy_file(working, target, name, scan[name])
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


def prepare(repository, params, config):
    source = cache.Cache(config['cache_directory'])
    with source.locked(), TemporaryDirectory(prefix='crs-indexed-') as scratch:
        basis = agent_partial.baseline(config)
        addressed = 'object_id' in params
        if not basis or (basis.get('workspace_layout') != 'sparse'
                         and not (addressed and basis.get('workspace_layout') == 'git')):
            raise ValueError('Indexed preparation workspace changed')
        working = Path(params['directory']).resolve() if addressed else repository_baseline.editable_directory(basis).resolve()
        folder = Path(basis['manifest_file']).parent
        if working != Path(params['directory']).resolve() or (
                'baseline_directory' in params and Path(params['baseline_directory']).resolve() != folder/'xml'):
            raise ValueError('Indexed preparation belongs to another workspace')
        data = partial.lookup(folder,basis)
        if 'cache_index_sha256' not in data:
            raise NotApplicable('Legacy XML coverage does not bind the native index')
        state = source.load_index(keyed=True)
        checksum = source.index_checksum(state['generation'])
        if (state['generation'] != basis['cache_generation'] or config['platform'] != state['platform']
                or data.get('cache_index_sha256') != checksum
                or any(state[k] != basis[k] for k in ('platform','repository_id','root_id','repository_version','cf_sha256'))):
            raise ValueError('XML and native snapshots do not match')
        if not addressed:
            marker = (folder/'xml'/partial.MARKER).read_bytes()
            if (working/partial.MARKER).read_bytes() != marker:
                raise ValueError('Working marker differs from indexed basis')
        scan = partial.scan(working)
        owners = _selection(data, scan)
        if addressed and params['object_id'] not in owners:
            raise NotApplicable('Addressed edit requires a different anchor')
        if not owners:
            return dict(baseline_kind='partial',baseline_id=basis['baseline_id'],
                        has_changes=False,captured=False,committed=False,packet_file=None,
                        baseline_updated=False,baseline_refresh_required=False,baseline_update_planned=False)
        providers = _providers(data, working, scan, owners)
        image, packed, current = indexed_cf.fetch(repository,source.directory,state,data,owners,providers,
            shared=config.get('shared_native_directory'), anchor=params.get('object_id'),
            expected_version=params.get('expected_version'))
        ids = set(current['snapshots'])
        directory, target = _project(Path(scratch),basis,state,data,image,packed,owners,ids,working,scan,addressed)
        local = dict(config, cache_directory=str(directory))
        projected = dict(directory=str(target), output_directory=params['output_directory'])
        def reader(req):
            if (not set(req['snapshot_ids']) <= current['snapshots'].keys()
                    or any(row['name'] not in packed for row in req['streams'])):
                raise ValueError('Insufficient addressed records')
            return current

        def verify(compiled):
            if compiled['has_changes']:
                if (set(compiled.get('object_ids',())) != owners or set(compiled.get('fragment_records',())) != image.keys()
                        or compiled.get('deleted_files') or compiled.get('kind') != 'partial-compilation'):
                    raise ValueError('Unsupported indexed compilation scope')
                keys = {key for oid in owners for key in data['objects'][oid]['entries']}
                records = cf_records.read_records(Path(params['output_directory'])/'compiled/compiled.cf',keys)
                def read(key):
                    return None,records[key]
                if not partial_cf.context(data,keys,read,read) <= ids:
                    raise ValueError('Compiled edit needs additional native context')
            if (partial.scan(working) != scan or (not addressed and (working/partial.MARKER).read_bytes() != marker)
                    or agent_partial.baseline(config) != basis or source.index_checksum(state['generation']) != checksum):
                raise ValueError('Indexed source or working files changed during preparation')
            # The compiler's verified coverage belongs to the temporary generation.
            with partial.preparation_coverage():
                partial.lookup(folder,basis)
            repository.check_version(state['repository_version'])
            return basis

        return agent_partial.prepare(projected,local,agent_partial.baseline(local),reader,verify_source=verify)
