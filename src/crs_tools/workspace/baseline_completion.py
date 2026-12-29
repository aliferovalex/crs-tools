"""Complete an existing pinned Git projection using only a platform inventory and selected assets."""
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree as ET

from crs_tools.cache import baseline_state, repository_cache, shared_native
from crs_tools.compiler import platform_export
from crs_tools.exports import complete_types, configuration_inventory, export_coverage, export_snapshot
from crs_tools.exports import partial_baseline, partial_vendor_support as vendor, xml_inventory
from crs_tools.formats.xml_qnames import XR
from crs_tools.metadata import metadata_structure, native_asset_owners
from crs_tools.repository import cf_versions
from crs_tools.storage import workspace_index
from crs_tools.workspace import baseline_publication, complete_delta, git_baseline
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace.timing import entering, stage as timed


DUMP = complete_delta.DUMP


def _check_map(data, state):
    objects = state['objects']
    if data['objects'].keys() != objects.keys() or data['entries'].keys() != state['entries'].keys():
        raise ValueError('Partial and native inventories have different membership')
    owners = xml_inventory.owners(objects)
    versions = cf_versions.record_versions(objects)
    for oid, obj in objects.items():
        row = data['objects'][oid]
        if (not row['definition'] or row['class_id'] != obj['class_id']
                or row['parent_id'] != obj['parent_id'] or row['local_version'] != obj['local']):
            raise ValueError('Unconfirmed partial declaration: '+oid)
    for key, entry in data['entries'].items():
        if (entry['status'] == 'failed' or entry['owner_id'] != owners.get(key)
                or key in owners and entry['version'] != versions[key]):
            raise ValueError('Partial stream identity differs from SQLite: '+key)


def _pictures(path, raw):
    if b'Abs' not in raw:
        return set()
    tree = ET.fromstring(raw)
    parents = {child:parent for parent in tree.iter() for child in parent}
    paths = set()
    for node in tree.iter(XR+'Abs'):
        group = parents.get(node)
        element = parents.get(group)
        fields = {'Picture', 'ValuesPicture', 'HeaderPicture', 'RowsPicture'}
        if element is None or group.tag.rsplit('}', 1)[-1] not in fields or len(node):
            raise ValueError('Unconfirmed form attachment: '+path)
        item = native_asset_owners.asset_component(element.get('name'))
        filename = native_asset_owners.asset_component(node.text)
        paths.add(path[:-4]+'/Items/'+item+'/'+filename)
    return paths


def _audit(source, data, state):
    _check_map(data, state)
    definitions = {oid:r['definition'] for oid,r in data['objects'].items()}
    paths = {d['path']:oid for oid,d in definitions.items()}
    files = xml_inventory.identities(data['files'])
    if len(paths) != len(definitions) or not paths.keys() <= files.keys():
        raise ValueError('Missing or ambiguous XML declaration')
    records, types, forms, pictures = {}, {}, set(), {}

    def wanted(path):
        return path in paths or path.endswith('/Ext/Form.xml')

    def observe(path, value):
        raw = bytes(value)
        if b'<!DOCTYPE' in raw.upper():
            raise ValueError('Unsafe XML in '+path)
        if path not in paths:
            assets = _pictures(path, raw)
            if assets:
                pictures[path] = assets
                if not assets <= files.keys():
                    forms.add(path[:-len('/Ext/Form.xml')]+'.xml')
            return
        oid = paths[path]
        definition = definitions[oid]
        kind = definition['kind']
        node = export_coverage.declaration_node(ET.fromstring(raw), oid, kind, definition['name'])
        partial_baseline.register_types(types, oid, partial_baseline.type_ids(node))
        obj = state['objects'][oid]
        record = dict(definition, id=oid, parent_id=obj['parent_id'])
        # Only these declarations are needed to resolve extra stream owners and template formats.
        if kind in ('Configuration','Template','CommonTemplate') or any(not k.startswith(oid+'.') for k in obj['externals']):
            record['node'] = node
        if kind in ('Form','CommonForm') and obj['externals']:
            prefix = path[:-4]+'/Ext/Form.'
            if prefix+'xml' not in files and prefix+'bin' not in files:
                forms.add(path)
        records[oid] = record

    if source.inventory(observe=(wanted, observe)) != files or records.keys() != definitions.keys():
        raise ValueError('Partial XML bytes differ from Git')
    if not forms <= paths.keys():
        raise ValueError('Unowned form resources')
    classes = set()
    for oid, row in records.items():
        native = state['objects'][oid]
        parent = None if oid == state['root_id'] else records[row['parent_id']]['kind']
        signature = parent, row['kind'], native['class_id']
        if signature not in classes:
            if metadata_structure.bound_class_id(row, records, native['class_id']) != native['class_id']:
                raise ValueError('Declaration class differs from native owner: '+oid)
            classes.add(signature)
    return files, records, definitions, types, {paths[p] for p in forms}, pictures


def _registrations(raw, state, records, support, feature):
    fmt, labels, versions = complete_delta.designer_inventory(raw)
    permitted = vendor.permitted_version_gap(support)
    if feature:
        permitted.add(feature['key'])
    complete_delta.check_inventory(versions, state, permitted)
    if not fmt or len(set(labels.values())) != len(labels):
        raise ValueError('Missing format or ambiguous platform registration')
    for oid, row in records.items():
        expected = row['kind']+'.'+row['name']
        if oid != state['root_id'] and row['parent_id'] != state['root_id']:
            expected = labels[row['parent_id']]+'.'+expected
        if labels.get(oid) != expected:
            raise ValueError('Platform declaration differs from Git: '+oid)
        for key in state['objects'][oid]['externals']:
            if key in labels and not labels[key].startswith(expected+'.'):
                raise ValueError('Platform stream owner differs from SQLite: '+key)
    return labels


def _supplement(session, work, state, records, files, forms, support, feature):
    info, selected = work/'info', work/'selection'
    info.mkdir()
    with timed('xml.inventory'):
        session.inventory(info)
        report = configuration_inventory.index_files(info)
        if set(report) != {DUMP}:
            raise ValueError('Expected only the platform version inventory')
        names = _registrations(report[DUMP], state, records, support, feature)
        files[DUMP] = report[DUMP]
    if not forms:
        return
    selected.mkdir()
    paths = {records[oid]['path']:oid for oid in forms}
    allowed = {p[:-4]+'/Ext/Form.xml' for p in paths}
    roots = {p[:-4] for p in allowed}
    streams = {key for oid in forms for key in state['objects'][oid]['externals']
               if names.get(key) == names[oid]+'.Form'}
    keys = forms | streams
    if len(streams) != len(forms) or keys == names.keys():
        raise ValueError('Expected a bounded selection of registered form streams')
    with timed('xml.project'):
        session.objects(selected, sorted(names[k] for k in keys))
        extra = configuration_inventory.index_files(selected)
    for path, body in extra.items():
        if path in paths:
            oid = paths[path]
            export_coverage.declaration_node(ET.fromstring(body), oid, records[oid]['kind'], records[oid]['name'])
            continue
        if path in allowed or ('/Items/' in path and path.partition('/Items/')[0] in roots):
            if path not in files or files.identity(path) != (len(body), cf_versions.digest(body)):
                files[path] = body
        elif path not in files or files.identity(path) != (len(body), cf_versions.digest(body)):
            raise ValueError('Unexpected platform output during completion: '+path)
    if not allowed <= extra.keys():
        raise ValueError('Incomplete selected form output: '+min(allowed-extra.keys()))


def _candidate(cache, basis, state, source, store, config):
    from crs_tools.workspace.baseline_reader import _file_rows
    with timed('xml.audit'):
        folder = cache.directory/'baselines'/basis['baseline_id']
        data = partial_baseline.verify(folder, basis)
        if data.get('cache_index_sha256') != cache.index_checksum(state['generation']):
            raise ValueError('Partial coverage does not match the native index checksum')
        before, records, definitions, types, forms, pictures = _audit(source, data, state)
        support = vendor.frozen_bindings(source, before)
        if support != data.get('vendor_support', {}):
            raise ValueError('Partial support bindings differ from Git')
        del data
    feature = shared_native.root_feature(state, store)
    # Managed files are only a read cache. Every read checks its pinned Git digest.
    files = configuration_inventory.ExportFiles(Path(config['environment_sync']['source_directory'])/'cf',
                                              {k:(v['bytes'],v['sha256']) for k,v in before.items()})
    with TemporaryDirectory(prefix='crs-complete-') as temp:
        work = Path(temp)
        tool = complete_delta.exporter(config)
        with timed('native.context'):
            image = store.restore_context(state, work/'input.cf')
        with entering('platform.load', platform_export.loaded(image, work, tool, config.get('compiler_timeout_seconds') or 1200)) as session:
            _supplement(session, work, state, records, files, forms, support, feature)
    with timed('xml.verify'):
        with store.reader(state) as read:
            native = repository_cache.VerifiedImage(state['entries'], read)
            bindings = export_coverage.require_complete_export(
                native, records, files, root_feature=feature, vendor_chunks=partial(store.decoded_chunks, state))
        export_snapshot.verify_complete_versions(files, state, bindings,
                                                 error='Unconfirmed XML inventory', root_feature=feature)
        for oid in forms:
            path = records[oid]['path'][:-4]+'/Ext/Form.xml'
            raw = files[path]
            if b'<!DOCTYPE' in raw.upper() or ET.fromstring(raw).tag.rsplit('}',1)[-1] != 'Form':
                raise ValueError('Unexpected managed form XML: '+path)
            pictures[path] = _pictures(path, raw)
        for path, resources in pictures.items():
            for asset in resources:
                if asset not in files or path not in bindings or asset in bindings:
                    raise ValueError('Missing or ambiguous form attachment: '+asset)
                bindings[asset] = bindings[path]
        rows = _file_rows(files)
        inventory = xml_inventory.complete(state, rows, definitions, bindings)
        fingerprint = configuration_inventory.fingerprint(files)
    return before, files.overrides, rows, inventory, types, feature, fingerprint


def promote(cache, basis, config, repository):
    sync = config.get('environment_sync') or {}
    pin = basis.get('git_xml', {})
    if (not sync.get('source_directory') or not config.get('shared_native_directory')
            or not pin.get('commit') or pin['environment'] != sync['environment']
            or Path(pin['directory']) != Path(sync['git_directory'])):
        raise ValueError('Completion requires a pinned managed Git baseline and shared native cache')
    source = git_baseline.Source(basis)

    branch = git_baseline.Git(source.git.directory, 'storage/'+pin['environment'])

    def verify():
        if (baseline_state.header(cache.directory) != basis
                or cache.index_checksum(basis['cache_generation']) != checksum
                or branch.head() != pin['commit']):
            raise ValueError('Active XML or Git changed during completion')

    store = shared_native.SharedCache(cache.directory, config['shared_native_directory'])
    with cache.locked():
        state = cache.load_index()
        checksum = cache.index_checksum(basis['cache_generation'])
        verify()
        if (basis['cache_generation'] != state['generation'] or not state.get('shared_generation')
                or any(state[k] != basis[k] for k in ('platform','repository_version','repository_id','root_id','cf_sha256'))):
            raise ValueError('Partial XML and SQLite are not pinned to the same version')
    before, changes, rows, inventory, types, feature, fingerprint = _candidate(cache, basis, state, source, store, config)
    identity = uuid4().hex
    target = cache.directory/'baselines'/identity
    candidate = dict(schema=1, kind='complete', baseline_id=identity, cache_generation=state['generation'],
                     cache_index_sha256=checksum, file_count=len(rows), xml_fingerprint=fingerprint,
                     **baseline_state.git_layout(), **{k:state[k] for k in
                        ('repository_id','repository_version','platform','root_id','cf_sha256')})
    if feature:
        candidate['root_feature'] = feature
    with cache.locked():
        verify()
        with store.reader(state):
            pass
        repository.check_version(state['repository_version'])
        link = git_baseline.stage(source, basis, before, changes, rows, identity, state['repository_version'])
        candidate['git_xml'] = link
        try:
            complete_types.save(target, candidate, types, inventory=inventory)
            verify()
            return dict(baseline_publication.publish(cache, target, candidate), reused=False)
        except Exception:
            git_baseline.discard(identity, link)
            if 'type_index_ref' in candidate:
                workspace_index.release_xml(cache.directory, identity)
            raise
