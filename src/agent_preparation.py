"""Подготовка CLI/MCP на Python. Все операции с хранилищем выполняют чтение."""
import hashlib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import commit_artifacts
import configuration_commit
import configuration_export
import module_commit
from native_storage_file import publish_new
import repository_baseline
import repository_cache


PACKET_FIELDS = ('repository_version', 'repository', 'platform', 'version_code', 'version_code_resolved',
                 'changed_ids', 'new_ids', 'removed_ids', 'descriptions', 'requested', 'externals', 'verification')


class WorkspaceCompilerError(ValueError):
    """A fresh XML export needs a configured compiler."""


def repository_binding(repository):
    return repository_cache.repository_binding(repository)


def refresh_cache(repository, config, *, binding=None):
    if binding is None:
        binding = repository_binding(repository)
    return repository_cache.refresh(repository, config['cache_directory'], binding=binding)


def initialize(repository, params, config):
    cache = repository_cache.Cache(config['cache_directory'])
    binding = repository_binding(repository)
    allow_partial = params.get('allow_partial', False)
    executable = config.get('ibcmd')
    result = repository_baseline.reuse_current(cache, params['directory'], allow_partial=allow_partial, **binding)
    if result is None:
        import ibcmd_runtime

        try:
            ibcmd_runtime.require(executable or '')
        except ValueError as error:
            raise WorkspaceCompilerError(str(error)) from error
        _, state, _ = refresh_cache(repository, config, binding=binding)
        options = dict(cache_directory=config['cache_directory'], generation=state['generation'],
                       executable=executable, working_directory=params['directory'], allow_partial=allow_partial,
                       compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
        repository.check_version(binding['repository_version'])
        result = dict(repository_baseline.initialize(options), reused=False)
    else:
        repository.check_version(binding['repository_version'])
    result['compiler_settings'] = dict(backend='ibcmd', executable=executable,
                                       cache_directory=config['cache_directory'], use_git=False)
    return result


def publish_packet(output, dto, repository_id, sources, config):
    output = Path(output)
    packet = {key: dto[key] for key in PACKET_FIELDS}
    if 'source_metadata_revision' in dto:
        packet['source_metadata_revision']=dto['source_metadata_revision']
    for key in ('retained_form_verification', 'retained_language_verification'):
        if key in dto:
            packet[key] = dto[key]
    path = output / 'packet.bin'
    publish_new(Path(dto['packet_file']), path)
    try:
        commit_artifacts.save(dict(directory=str(output), binding=dict(url=config['url'], repository=dto['repository'],
            platform=dto['platform'], repository_id=repository_id),
            packet=packet, sources=sources,
            baseline_update=dto.get('baseline_update'), packet_sha256=dto['packet_sha256']))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return str(path)


def module_request(repository, source, version, path):
    return module_commit.request_for_descriptor(source, path, repository=repository.session.alias,
                                                platform=repository.session.platform, version=version)


def current_module_snapshot(repository, oid, path, *, expected_class=None, version=None):
    if version is None:
        version = repository.session.version()
    source = repository.descriptions({oid}).get(oid)
    if source is None or source['deleted']:
        raise ValueError('Current object is missing')
    if expected_class is not None and source['class_id'] != expected_class:
        raise ValueError('Current object class differs from the historical class')
    request = module_request(repository, source, version, path)
    _, stream = module_commit.module_stream(oid, source['class_id'], path)
    snapshot = repository.read_snapshot(source, version, with_streams=False, stream_names={stream})
    repository.check_version(version)
    return request, source, snapshot


def read_module(repository, params):
    oid, path = params['object_id'], params['module_path']
    target = None
    if 'output_file' in params:
        supplied = Path(params['output_file'])
        target = supplied.parent.resolve() / supplied.name
        if target.exists() or target.is_symlink() or not target.parent.is_dir():
            raise ValueError('Module output must be a new file in an existing directory')
    request, source, snapshot = current_module_snapshot(repository, oid, path)
    try:
        _, kind, _, _, raw, stream, versions, _ = module_commit.read_source(request, snapshot_index=snapshot)
        bsl = module_commit.snapshot_module_text(raw, path)
    finally:
        snapshot.payloads.path.unlink(missing_ok=True)
    if repository.descriptions({oid}).get(oid) != source:
        raise ValueError('Module descriptor changed during reading')
    version = request['repository_version']
    repository.check_version(version)
    data = bsl.encode('utf-8')
    result = dict(object_id=oid, kind=kind, object_version=source['version'], repository_version=version,
                  module_path=path, stream=stream, stream_version=versions[stream],
                  source_sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    if target is None:
        return dict(result, module_text=bsl)
    with TemporaryDirectory(prefix='crs-module-source-', dir=target.parent) as stage:
        candidate = Path(stage) / 'source.bsl'
        candidate.write_bytes(data)
        publish_new(candidate, target)
    return dict(result, source_file=str(target))


def prepare_module(repository, params, config, *, expected_class=None, version=None):
    oid = params['object_id']
    request, source, snapshot = current_module_snapshot(repository, oid, params['module_path'],
                                                        expected_class=expected_class, version=version)
    version = request['repository_version']
    output = params['output_directory']
    with TemporaryDirectory(prefix='crs-packet-', dir=output) as stage:
        dto = module_commit.prepare(dict(request, module_text=params['module_text'],
            expected_source_sha256=params.get('expected_source_sha256'),
            compiler=dict(backend='ibcmd', executable=config['ibcmd']),
            compiler_timeout_seconds=config.get('compiler_timeout_seconds'), packet_output=Path(stage) / 'packet.bin'),
            snapshot_index=snapshot)
        if repository.descriptions({oid})[oid] != source:
            raise ValueError('Module descriptor changed during preparation')
        repository_id = repository.repository_id() if dto['has_changes'] else None
        repository.check_version(version)
        path = publish_packet(output, dto, repository_id, [source], config) if dto['has_changes'] else None
    return dict(plan=dto['review'], packet_file=path, has_changes=dto['has_changes'], captured=False, committed=False)


def restore_module(repository, params, config):
    from direct_packet_graph import guid
    from repository_history import History

    history = History(repository.session, repository.work)
    oid, path, number = (params[key] for key in ('object_id', 'module_path', 'version'))
    head = repository.session.version()
    versions = history.versions(include_file=False)
    requested = [row for row in versions if row['number'] == number]
    if len(requested) != 1:
        raise ValueError('Historical repository version was not found or is ambiguous')
    version = guid(requested[0]['id'])
    numbers = sorted({row['number'] for row in versions if row['number'] <= number}, reverse=True)
    source = history.description_at(oid, number, numbers, required=False, cache=False)
    if source is None:
        raise ValueError('Object is missing in the selected historical version')
    _, stream = module_commit.module_stream(oid, source['class_id'], path)
    # clientVerID describes the current client context. The historical object
    # version and hashes travel in the snapshot descriptor.
    snapshot = repository.read_snapshot(source, head, with_streams=False, stream_names={stream})
    try:
        request = module_request(repository, source, version, path)
        details = module_commit.read_source(request, snapshot_index=snapshot)
        historical_text = module_commit.snapshot_module_text(details[4], path)
    finally:
        snapshot.payloads.path.unlink(missing_ok=True)
    observed = history.versions(number, include_file=False)
    if len(observed) != 1 or guid(observed[0]['id']) != version:
        raise ValueError('Historical version changed during preparation')
    repository.check_version(head)
    result = prepare_module(repository, dict(params, module_text=historical_text), config,
                            expected_class=source['class_id'], version=head)
    result['restored_from'] = dict(version=number, repository_version=version, object_version=source['version'],
                                   sha256=hashlib.sha256(historical_text.encode('utf-8')).hexdigest())
    return result


class HistoricalRestoreError(ValueError):
    """The selected historical files cannot safely restore this object."""


class HistoricalPreparation:
    def __init__(self, repository, number, config):
        from direct_packet_graph import guid
        from repository_history import History

        self.repository = repository
        self.config = config
        self.history = History(repository.session, repository.work)
        self.number = number
        self.repository_id = repository.repository_id()
        self.head = repository.session.version()
        versions = self.history.versions(include_file=False)
        selected = [row for row in versions if row['number'] == number]
        current = [row for row in versions if guid(row['id']) == self.head]
        if len(selected) != 1 or len(current) != 1 or number > current[0]['number']:
            raise HistoricalRestoreError('Historical restore requires an existing version at or before the current head')
        self.version_id = guid(selected[0]['id'])
        self.current_number = current[0]['number']
        self.numbers = sorted({row['number'] for row in versions if row['number'] <= self.current_number}, reverse=True)

    def context_at(self, row, boundary):
        return self.history.view_context(row, boundary, self.numbers, client_version=self.head)

    def files_at(self, row, boundary, side, *, declaration_only=False, context=None,
                 owned_assets_only=False, exclude_owned_assets=(), verify_inverse=False):
        import native_metadata
        import object_xml_changes

        oid = row['id']
        try:
            if context is None:
                context = self.context_at(row, boundary)
            executable = Path(self.config['ibcmd'])
            work = self.repository.work / side / oid

            def verify(files, names):
                import object_resources

                try:
                    inverse_context=self.history.view_context(row,boundary,self.numbers,client_version=self.head,
                                                              declaration_children=True)
                    object_resources.verify_snapshot_source(executable, self.history.platform, inverse_context, oid,
                        work/'inverse-proof', files, names, timeout=self.config.get('compiler_timeout_seconds'))
                except ValueError as error:
                    raise object_xml_changes.ExportUnavailable('Historical resource inverse did not verify: '+str(error)) from error

            files = object_xml_changes.export(executable, self.history.platform, context, oid, work,
                declaration_only=declaration_only, verify_form_owner=not declaration_only,
                owned_assets_only=owned_assets_only, exclude_owned_assets=exclude_owned_assets,
                current_read=owned_assets_only and row['parent_id']==native_metadata.ZERO,
                diagnostic_verifier=verify if verify_inverse else None)
            return object_xml_changes.owned_files(files, oid)
        except object_xml_changes.ExportUnavailable as error:
            raise HistoricalRestoreError(f'Verified XML export is unavailable for the {side} object {oid}') from error

    def restore_files(self, historical, current, *, current_context=None):
        import object_xml_changes

        historical_context = self.context_at(historical,self.number)
        if current_context is None:
            current_context = self.context_at(current,self.current_number)
        endpoints = ((historical, self.number, 'historical', historical_context),
                     (current, self.current_number, 'current', current_context))
        files, blocked = {}, set()
        for row, number, side, context in endpoints:
            try:
                files[side] = self.files_at(row, number, side, context=context, owned_assets_only=True)
            except HistoricalRestoreError as error:
                if not isinstance(error.__cause__, object_xml_changes.UnexportableAssets):
                    raise
                try:
                    files[side] = self.files_at(row, number, side+'-inverse', context=context,
                                                owned_assets_only=True, verify_inverse=True)
                except HistoricalRestoreError:
                    blocked.update(error.__cause__.names)
        retained = {}
        if blocked:
            retained = self.retained_stream_proofs(historical, current, blocked)
            files = {side: self.files_at(row, number, side+'-retained', context=context, owned_assets_only=True,
                                        exclude_owned_assets=retained)
                     for row, number, side, context in endpoints}
        return files['historical'], files['current'], retained

    def retained_stream_proofs(self, historical, current, keys):
        import metadata_identifiers
        import native_metadata
        import native_streams
        import serialization_context

        oid = current['id']
        kind = metadata_identifiers.class_labels().get(current['class_id'])
        identity = ('id', 'class_id', 'parent_id', 'owner_id', 'name')
        if any(historical[key] != current[key] for key in identity):
            raise HistoricalRestoreError('An unexportable historical resource requires the same owner identity')
        routes = native_streams.routes(kind) if kind is not None else {}
        for key in keys:
            prefix, sep, suffix = key.partition('.')
            route = routes.get('.'+suffix)
            if (not sep or prefix != oid or route is None
                    or native_streams.route_role(route) in native_streams.STRUCTURED_ROLES | {'opaque'}):
                raise HistoricalRestoreError('Cannot preserve an unexportable stream with an unverified route: '+key)
        old_meta, old_body, old_streams = self.native_snapshot(historical, keys)
        new_meta, new_body, new_streams = self.native_snapshot(current, keys)
        old_versions = serialization_context.external_versions(old_meta[11])
        new_versions = serialization_context.external_versions(new_meta[11])
        body_sha256 = hashlib.sha256(native_metadata.inflate(new_body)).hexdigest()
        if body_sha256 != hashlib.sha256(native_metadata.inflate(old_body)).hexdigest():
            raise HistoricalRestoreError('An unexportable historical stream requires an unchanged owner body: '+oid)
        retained = {}
        for key in sorted(keys):
            if key not in old_streams or key not in new_streams or old_versions[key] != new_versions[key]:
                raise HistoricalRestoreError('An unexportable historical stream has a different native version: '+key)
            digest = hashlib.sha256(native_metadata.inflate(new_streams[key])).hexdigest()
            if digest != hashlib.sha256(native_metadata.inflate(old_streams[key])).hexdigest():
                raise HistoricalRestoreError('An unexportable historical stream has different native contents: '+key)
            retained[key] = dict(owner_id=oid, version=new_versions[key], sha256=digest, owner_body_sha256=body_sha256)
        return retained

    def collections(self, row):
        return self.history.plans[self.history.key(row)]['collections']

    def native_root_collections(self, row):
        import external_data
        import native_configuration_reader
        import native_metadata

        payload = self.history.snapshot(row, self.head, with_streams=False)['snapshot']
        (_, _, packed, _), = external_data.iter_native(native_metadata.decode_storage(payload),
                                                       {row['id']}, partial_externals=True)
        body = native_metadata.Parser(native_metadata.inflate(packed).decode('utf-8-sig')).documents()
        return native_configuration_reader.stored_collections(body, row['id'], self.history.platform)

    def native_snapshot(self, row, keys=()):
        import external_data
        import native_metadata

        oid = row['id']
        raw = self.history.cached(row, self.head)
        (_, docs, body, streams), = external_data.iter_native(native_metadata.decode_storage(raw), {oid},
            stream_filter=lambda _, key: key in keys)
        return docs[0], body, streams

    def external_versions(self, row):
        import serialization_context

        metadata, _, _ = self.native_snapshot(row)
        return serialization_context.external_versions(metadata[11])

    def source(self):
        return dict(version=self.number, repository_version=self.version_id)

    def current(self, ids):
        rows = self.repository.descriptions(ids, allow_missing=True)
        if self.repository.session.version() != self.head:
            raise HistoricalRestoreError('Current repository version changed during historical preparation')
        return rows

    def prepare(self, params, anchor, current, expected_current_ids, files, source, restored_ids):
        import agent_history_values
        import agent_object
        import export_snapshot
        import object_bootstrap
        from direct_packet_graph import guid
        from repository_objects import SnapshotBatchTooLarge, public_description

        repository = self.repository

        def reader(selection):
            try:
                return repository.sources(dict(selection, expected_repository_version=self.head))
            except SnapshotBatchTooLarge as error:
                if len(selection.get('snapshot_ids', ())) > 1 and not selection.get('streams'):
                    raise object_bootstrap.SnapshotBatchLimit(str(error)) from error
                raise

        def checker(object_id):
            fresh = self.current(expected_current_ids)
            observed = self.history.versions(self.number, include_file=False)
            if len(observed) != 1 or guid(observed[0]['id']) != self.version_id:
                raise HistoricalRestoreError('Historical version changed during preparation')
            if (fresh != current or repository.repository_id() != self.repository_id
                    or repository.session.version() != self.head):
                raise HistoricalRestoreError('Current repository or object selection changed during restore preparation')
            return dict(repository_version=self.head, repository_id=self.repository_id,
                        description=public_description(fresh[object_id]))

        directory = repository.work / 'historical-files'
        try:
            references = agent_history_values.verify(self,files,restored_ids)
            if references:
                source=dict(source,predefined_references=references)
            export_snapshot.write_files(directory, files, exclusive=True)
            return agent_object.prepare(dict(params, object_id=anchor, directory=str(directory),
                                             expected_version=current[anchor]['version']),
                                        self.config, reader, checker, restored_from=source, restore_ids=restored_ids)
        except HistoricalRestoreError:
            raise
        except ValueError as error:
            raise HistoricalRestoreError(str(error)) from error


def historical_entry(oid, row, files):
    return dict(object_id=oid, object_version=row['version'],
                files={name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(files.items())})


def restore_entry(boundary, row, current, files, original, target_path, original_path, retained):
    oid = row['id']
    def relative_files(bundle, declaration):
        if declaration=='Configuration.xml':
            paths = {name:name for name in bundle if name==declaration or name.startswith('Ext/')}
        else:
            prefix = declaration.removesuffix('.xml')
            paths = {name[len(prefix):]: name for name in bundle
                     if name == declaration or name.startswith(prefix+'/')}
        if len(paths) != len(bundle):
            raise HistoricalRestoreError('Historical restore found a file outside the selected owner: '+oid)
        return paths

    before = relative_files(original, original_path)
    after = relative_files(files, target_path)
    entry = historical_entry(oid, row, files)
    if retained:
        if original_path != target_path:
            raise HistoricalRestoreError('An unexportable historical stream requires an unchanged owner path: '+oid)
        entry['retained_streams'] = retained
    if before.keys() != after.keys():
        entry['file_inventory'] = dict(
            added=sorted(after[key] for key in after.keys()-before.keys()),
            removed=sorted(before[key] for key in before.keys()-after.keys()))
    removed = entry.get('file_inventory', {}).get('removed')
    if removed:
        removals = absent_resources(boundary, row, current, files, original, removed)
        if removals:
            entry['resource_removals'] = removals
    return entry


def absent_resources(boundary, historical, current, files, original, removed):
    import object_resources
    import object_xml_changes

    before = boundary.external_versions(current)
    absent = before.keys()-boundary.external_versions(historical).keys()
    if not absent:
        return {}
    oid = current['id']

    def routes(bundle):
        path, node = object_xml_changes.metadata_declaration(bundle, oid)
        return object_resources.routes({oid: dict(id=oid, kind=node.tag.split('}')[-1], path=path, node=node)})

    source, target = routes(original), routes(files)
    removals = {}
    removed = set(removed)
    for key in sorted(absent & source.keys() & target.keys()):
        previous, wanted = source[key], target[key]
        if (previous != dict(wanted, path=previous['path'])
                or not object_resources.clears_as_removal(previous)):
            continue
        paths = sorted(path for path in original if object_resources.matches(previous, path))
        if (previous['path'] in paths and set(paths) <= removed
                and not any(object_resources.matches(wanted, path) for path in files)):
            removals[key] = dict(owner_id=oid, version=before[key], files=paths)
    return removals


def restore_object(repository, params, config):
    import metadata_identifiers
    import object_xml_changes

    multiple = 'object_ids' in params
    object_ids = params['object_ids'] if multiple else [params['object_id']]
    boundary = HistoricalPreparation(repository, params['version'], config)
    historical = boundary.history.descriptions_at(object_ids, boundary.number, boundary.numbers, cache=False)
    selected_ids = set(object_ids)
    current = boundary.current(selected_ids)
    if params.get('restore_children'):
        import agent_history_subtree
        return agent_history_subtree.prepare(boundary, params, historical, current, selected_ids)
    if params.get('restore_names'):
        import agent_history_rename
        return agent_history_rename.prepare(boundary, params, historical, current, selected_ids)
    historical_files = {}
    restored_objects = []
    identity = ('class_id', 'parent_id', 'owner_id', 'name', 'pos')
    root_class = metadata_identifiers.class_id('Configuration')
    for oid in object_ids:
        old, now = historical.get(oid), current.get(oid)
        if old is None or now is None or now['deleted']:
            raise HistoricalRestoreError(f'Historical restore requires object {oid} to be present in both versions')
        if any(old[key] != now[key] for key in identity):
            raise HistoricalRestoreError(f'Class, name or location of object {oid} has changed since the selected version')
        if now['class_id'] == root_class:
            raise HistoricalRestoreError('Historical restore requires objects below the configuration root')
        files, original, retained = boundary.restore_files(old, now)
        target_path,_ = object_xml_changes.metadata_declaration(files, oid)
        original_path,_ = object_xml_changes.metadata_declaration(original, oid)
        if target_path != original_path:
            raise HistoricalRestoreError('Historical declaration path differs for '+oid)
        if boundary.collections(old) != boundary.collections(now):
            raise HistoricalRestoreError(f'Historical and current stored child collections differ for {oid}')
        if files.keys() & historical_files.keys():
            raise HistoricalRestoreError('Selected objects claim the same historical file')
        historical_files.update(files)
        restored_objects.append(restore_entry(boundary, old, now, files, original, target_path, original_path, retained))
    restored_from = boundary.source()
    if multiple:
        restored_from['objects'] = restored_objects
    else:
        restored_from.update({key: value for key, value in restored_objects[0].items() if key != 'object_id'})
    return boundary.prepare(params, object_ids[0], current, selected_ids, historical_files, restored_from, selected_ids)


def prepare_extension(repository, params, config):
    import agent_reports
    import extension_body_relations
    import extension_commit
    import extension_form_relations
    import extension_identity_projection
    import extension_image
    import extension_lifecycle
    import extension_preparation
    import extension_resource_relations

    version=repository.session.version()
    platform=repository.session.platform
    repository_id=repository.repository_id()
    archive=repository.version_storage(version)
    output=Path(params['output_directory'])
    source=Path(params['base_cfe'])
    working=configuration_export.complete_directory(params['directory'])
    request=dict(platform=platform,executable=config['ibcmd'],base_version_storage=archive,
                 compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    if 'resource_cf' in params:
        request['resource_cf']=params['resource_cf']
    with TemporaryDirectory(prefix='crs-extension-',dir=output) as stage:
        work=Path(stage)
        candidate,original_xml=work/'candidate.cfe',work/'original'
        rename_projection=work/'projected-names.cfe'
        plan,image,binding=extension_preparation.compile_verified(
            request,source,working,candidate,original_xml=original_xml,rename_projection=rename_projection)
        plan['compiled_cfe_sha256']=plan.pop('output_sha256')
        before=extension_preparation.extension_files(original_xml)
        after=extension_preparation.extension_files(working)
        if configuration_export.fingerprint(after)!=plan['target_fingerprint']:
            raise ValueError('Extension XML changed before generating the review')
        name_projections=('projected_picture_files','projected_type_name_files','projected_value_name_files')
        comparison_key='projected_value_comparison_files'
        value_comparison={}
        if comparison_key in plan or any(key in plan for key in name_projections):
            from partial_compilation import projection_proofs

            *projections,value_comparison=extension_identity_projection.project_names(
                source,binding.image,before,after,plan.get('renamed_declarations',{}),platform)
            if projection_proofs(value_comparison)!=plan.get(comparison_key,{}):
                raise ValueError('Extension value comparison changed before generating the review')
            after=after.select(after.keys())
            for key,files in zip(name_projections,projections):
                if projection_proofs(files)!=plan.get(key,{}):
                    raise ValueError('Extension name projection changed before generating the review: '+key)
                after.update(files)
        changes=plan['native_records']
        verified_predefined=plan.get('verified_predefined_streams',())
        verified_flowcharts=set(plan.get('verified_flowchart_streams',()))
        verified_resources=dict.fromkeys(plan.get('verified_help_streams',()),'Help')
        verified_resources.update(dict.fromkeys(verified_predefined,'Predefined'))
        verified_resources.update(dict.fromkeys(verified_flowcharts,'Flowchart'))
        lifecycle=extension_lifecycle.prepare(binding,before,after,changes,plan['record_outputs'],verified_resources=verified_resources)
        object_records=lifecycle.records if lifecycle is not None else ()
        rebound=set(plan.get('rebound_form_records',()))
        rebound_flowcharts=set(plan.get('rebound_flowchart_records',()))
        rebound_bodies=set(plan.get('rebound_data_records',()))
        renames={**plan.get('renamed_declarations',{}),**plan.get('renamed_forms',{})}
        replacements={**plan.get('replaced_declarations',{}),**plan.get('replaced_forms',{})}
        outputs=plan['record_outputs']
        ordered_types=set(plan.get('projected_type_order_files',()))
        reference_bodies=extension_body_relations.replacement_dependents(binding,changes['changed']) if replacements else set()
        reference_bodies.update(key for key in changes['changed'] if '.' not in key and ordered_types.intersection(outputs[key]))
        original_objects=lifecycle.objects if lifecycle is not None else None
        verification_source,verification_binding,verification_before=source,binding,before
        graph_objects=original_objects
        if renames:
            projected_image=extension_image.read(rename_projection)
            projection_delta=extension_image.delta(binding.image,projected_image)
            if projection_delta!=dict(added=[],removed=[],changed=sorted(renames)):
                raise ValueError('Projected rename changed unrelated native records')
            verification_before=extension_preparation.extension_files(rename_projection.with_suffix(''))
            paths=extension_identity_projection.relocated_paths(before,verification_before)
            original_objects=original_objects if original_objects is not None else binding.documents()
            graph_objects=extension_identity_projection.project_descriptors(original_objects,renames)
            verification_source=rename_projection
            verification_binding=replace(binding,image=projected_image)
            outputs={**outputs,**{key:sorted(paths.get(path,path) for path in outputs[key]) for key in changes['removed']}}
        form_relations,retargeted_forms,graph_objects=extension_form_relations.prepare(
            verification_binding,verification_source,candidate,image,verification_before,after,
            changes['changed'],outputs,platform,objects=graph_objects,rebound=rebound,replacements=replacements)
        if retargeted_forms:
            plan['retargeted_form_types']=retargeted_forms
        resource_relations,interface_streams,retargeted_streams,graph_objects=extension_resource_relations.prepare(
            verification_binding,verification_source,candidate,image,verification_before,after,
            changes['changed'],outputs,platform,
            objects=graph_objects,object_records=object_records,replacements=replacements,
            verified_predefined=verified_predefined,verified_flowcharts=verified_flowcharts-rebound_flowcharts)
        if retargeted_streams:
            plan['retargeted_resource_streams']=retargeted_streams
        projected_selectors=extension_resource_relations.projected_selector_paths(
            verification_binding,verification_source,image,verification_before,after,changes['changed'],platform)
        implicit_values={path for path in value_comparison
            if path in verification_before and not configuration_export.file_equal(path,verification_before,after)
            and configuration_export.file_equal(path,value_comparison,after)}
        if projected_selectors:
            plan['projected_reference_files']=projected_selectors
        derived_streams=extension_resource_relations.verify_predefined_changes(
            verification_binding,verification_source,candidate,image,verification_before,after,verified_predefined,
            platform=platform,replacements=replacements,flowcharts=rebound_flowcharts)
        resource_streams={**dict.fromkeys(interface_streams,'CommandInterface'),**verified_resources}
        unchanged_source_streams=rebound|retargeted_streams.keys()|retargeted_forms.keys()|derived_streams
        body_files,module_inventory=extension_commit.changed_files(verification_before,after,changes,outputs,
            object_records=object_records,resource_streams=resource_streams,rebound_bodies=rebound_bodies,
            renamed_command_modules=plan.get('renamed_command_modules'),
            lifecycle_owners=lifecycle.collections if lifecycle is not None else (),
            projected_reference_files=set(projected_selectors)|implicit_values,renames=renames,reference_bodies=reference_bodies,
            unchanged_source_streams=unchanged_source_streams)
        body_edits,graph_objects=extension_body_relations.prepare(
            verification_binding,verification_source,candidate,image,verification_before,after,
            body_files,platform,objects=graph_objects,rebound=rebound_bodies,reference_bodies=reference_bodies,
            replacements=replacements,ordered_type_paths=ordered_types)
        retargeted={oid:list(edit.retargeted_fields) for oid,edit in body_edits.items() if edit.retargeted_fields}
        if retargeted:
            plan['retargeted_body_fields']=retargeted
        diff=agent_reports.complete_diff(output,before,after)
        if configuration_export.fingerprint(extension_preparation.extension_files(working))!=plan['target_fingerprint']:
            raise ValueError('Extension XML changed while generating the review')
        path=None
        changed=changes['changed']+changes['added']+changes['removed']
        if changed:
            dto,sources=extension_commit.prepare(binding,candidate,image,changed,
                repository=repository.session.alias,version=version,platform=platform,
                configuration_version=plan['configuration_version'],output=work/'packet.bin',
                body_files=body_files,module_inventory=module_inventory,lifecycle=lifecycle,
                stream_relations={**form_relations,**resource_relations},body_edits=body_edits,
                graph_objects=original_objects if renames else graph_objects,resource_streams=resource_streams,renames=renames)
            current=repository.descriptions(set(dto['changed_ids']+dto['removed_ids']))
            if any(current.get(row['id'])!=row for row in sources):
                raise ValueError('Extension source descriptor differs from the current repository')
            repository.check_version(version)
            path=publish_packet(output,dto,repository_id,sources,config)
            plan.update((key,dto[key]) for key in ('changed_ids','new_ids','removed_ids'))
        else:
            repository.check_version(version)
            plan['changed_ids']=[]
        plan['repository_version']=version
    result=dict(baseline_kind='extension',plan=plan,packet_file=path,has_changes=bool(path),
                captured=False,committed=False,**diff)
    agent_reports.publish_review(output,result)
    return result


def prepare_complete(repository, params, config):
    cache, state, request = refresh_cache(repository, config)
    version = request['repository_version']
    basis = repository_baseline.read(cache.directory) if (cache.directory / 'baseline.json').exists() else None
    baseline_directory = params.get('baseline_directory')
    if basis is not None and (basis['repository_id'], basis['platform'], basis['root_id']) != (
            state['repository_id'], request['platform'], state['root_id']):
        raise ValueError('XML baseline belongs to another repository, platform or root')
    if baseline_directory is None:
        if basis is None or basis['repository_version'] != version:
            raise ValueError('A current XML baseline or explicit baseline_directory is required')
        if Path(basis['working_directory']).resolve() != Path(params['directory']).resolve():
            raise ValueError('Working directory differs from the active baseline')
        baseline_directory = basis['baseline_directory']
    request.update(directory=params['directory'], baseline_directory=baseline_directory)
    request.update({name:params[name] for name in ('form_cf','resource_cf') if name in params})
    if basis is not None:
        request['baseline_update'] = dict(cache_directory=config['cache_directory'], baseline_id=basis['baseline_id'],
                                          generation=state['generation'], use_git=False)
    plan = configuration_export.plan(request)
    plan['repository_version'] = version
    result = dict(plan=plan, baseline_directory=baseline_directory, packet_file=None, has_changes=False,
                  captured=False, committed=False)
    if not plan['operations'] and not plan.get('vendor_support_delta'):
        if 'resource_cf' in request:
            raise ValueError('resource_cf needs changed calculation data, indexes, external functions or table declarations')
        repository.check_version(version)
        return result
    request.update(repository=repository.session.alias,
                   target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'],
                   compiler=dict(backend='ibcmd', executable=config['ibcmd'], base_cf=state['base_cf']),
                   compiler_timeout_seconds=config.get('compiler_timeout_seconds'))
    output = params['output_directory']
    with TemporaryDirectory(prefix='crs-packet-', dir=output) as stage:
        dto = configuration_commit.serialize(dict(request, packet_output=Path(stage) / 'packet.bin'),
                                             cache_source=(cache,state['generation']))
        sources = []
        for row in dto['source_descriptions']:
            source = dict(row)
            source.update(version=source.pop('version_number'), own_version=source.pop('self_version_number'), deleted=False)
            sources.append(source)
        if dto.get('baseline_update'):
            dto['baseline_update']['python'] = config['python']
        repository.check_version(version)
        path = publish_packet(output, dto, request['repository_id'], sources, config)
    result.update(packet_file=path, has_changes=True)
    for field in ('supplied_form_records','supplied_resource_records','supplied_external_bodies','supplied_external_tables','created_external_branches','compiled_information_index_records',
                  'supplied_external_functions','compiled_external_functions','projected_reference_files'):
        if dto.get(field):plan[field]=dto[field]
    if dto.get('native_file_changes'):result['native_file_changes']=dto['native_file_changes']
    return result
